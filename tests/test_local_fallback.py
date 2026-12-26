import hashlib
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import clipper
import public_media
from test_worker import w


def media(name='first', **changes):
    return {'provider': 'Internet Archive', 'source_url': f'https://archive.org/download/{name}/video.mp4',
            'attribution_url': f'https://archive.org/details/{name}',
            'title': 'A remarkable discovery', 'description': 'Science interview with a researcher',
            'license_url': 'https://creativecommons.org/licenses/by/4.0/', **changes}


def state():
    return {'jobs': {}, 'last_run': {'attempted_ids': [], 'completed_ids': [], 'completed': 0}}


class LocalFallbackTests(unittest.TestCase):
    def test_metadata_and_rights(self):
        self.assertTrue(w.local_fallback_eligible(media(), 'science interview'))
        self.assertFalse(w.local_fallback_eligible(media(license_url='https://creativecommons.org/licenses/by-nc/4.0/'), 'science interview'))
        self.assertFalse(w.local_fallback_eligible(media(provider='Pixabay'), 'science interview'))
        self.assertFalse(w.local_fallback_eligible(media(description='unrelated'), 'science interview'))
        self.assertTrue(w.local_fallback_eligible(media(provider='NASA',
            source_url='https://images-assets.nasa.gov/a.mp4', license='Public domain (item description)'), 'science interview'))
        self.assertFalse(w.local_fallback_eligible(media(provider='NASA', license='Public domain (item description)'), 'science interview'))

    def test_metadata_rejects_long_and_silent_sources(self):
        self.assertFalse(w.local_fallback_eligible(media(duration_seconds=1201)))
        self.assertFalse(w.local_fallback_eligible(media(duration_seconds='00:25:30')))
        self.assertFalse(w.local_fallback_eligible(media(has_audio=False)))
        self.assertTrue(w.local_fallback_eligible(media(duration_seconds='00:02:30')))

    def test_empty_discovery_rotates_to_fresh_queries(self):
        s = state()
        with tempfile.TemporaryDirectory() as tmp, patch.object(w, 'STATE', Path(tmp)), \
             patch.object(public_media, 'discover', side_effect=lambda *a, **k: iter([])) as discover:
            w.produce_local_fallback(s, 30, time.monotonic()+60, api=w)
            first = [c.args[0] for c in discover.call_args_list]
            discover.reset_mock()
            w.produce_local_fallback(s, 30, time.monotonic()+60, api=w)
            second = [c.args[0] for c in discover.call_args_list]
        self.assertEqual(len(first), 24)
        self.assertEqual(len(second), 24)
        self.assertTrue(set(second).isdisjoint(first))

    def test_candidate_cap_and_fallback_reservation(self):
        s = state()
        s['last_run']['attempted_ids'] = ['a', 'b', 'c', 'd']
        with tempfile.TemporaryDirectory() as tmp, patch.object(w, 'STATE', Path(tmp)), \
             patch.object(public_media, 'discover', return_value=iter([media(), media('second')])), \
             patch.object(clipper, 'process', side_effect=w.Hold('Not usable')) as process:
            w.produce_local_fallback(s, 30, time.monotonic() + 60, api=w)
        self.assertEqual(process.call_count, 1)
        self.assertEqual(len(s['last_run']['attempted_ids']), 5)

    def test_provider_replacement_and_real_mp4_gate(self):
        s = state()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def process(job, target, *, api, budget):
                self.assertIsNone(budget)
                if job['media']['source_url'] == media()['source_url']:
                    raise w.Hold('Source has no original audio')
                folder = root / job['id']
                folder.mkdir()
                video = folder / 'video.mp4'
                video.write_bytes(b'mocked renderer output')
                w.atomic_json(folder / 'review.json', {'video_sha256': w.digest(video)})
                job['status'] = 'REVIEW_REQUIRED'
            with patch.object(w, 'STATE', root), patch.object(w, 'OUTPUT', root), \
                 patch.object(public_media, 'discover', return_value=iter([media(), media('second')])), \
                 patch.object(clipper, 'process', side_effect=process), patch.object(w, 'ai') as ai:
                w.produce_local_fallback(s, 30, time.monotonic() + 60, api=w)
            self.assertEqual(s['last_run']['local_fallback'], 'review_ready')
            self.assertEqual(s['last_run']['attempted'], 2)
            self.assertEqual(s['last_run']['completed'], 1)
            self.assertEqual(s['last_run']['local_fallback_diagnostics']['eligible'], 2)
            ai.assert_not_called()

    def test_pending_fallback_survives_normal_editorial_cleanup(self):
        s = {'jobs': {'local': {'category': 'local_fallback', 'content_type': 'clipper',
             'status': 'WAITING', 'media': media()},
             'streamer': {'category': 'clipper', 'content_type': 'clipper', 'status': 'WAITING'}}}
        w.enforce_pulse_format(s)
        self.assertEqual(s['jobs']['local']['status'], 'WAITING')
        self.assertEqual(s['jobs']['streamer']['status'], 'HOLD')

    def test_fake_completion_rejected(self):
        s = state()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def process(job, *args, **kwargs):
                job['status'] = 'REVIEW_REQUIRED'
            with patch.object(w, 'STATE', root), patch.object(w, 'OUTPUT', root), \
                 patch.object(public_media, 'discover', return_value=iter([media()])), \
                 patch.object(clipper, 'process', side_effect=process):
                w.produce_local_fallback(s, 30, time.monotonic() + 60, api=w)
            self.assertNotEqual(s['last_run']['local_fallback'], 'review_ready')
            self.assertEqual(s['last_run']['completed'], 0)

    def test_archive_preserves_search_description_and_skips_item_error(self):
        class API:
            Hold = w.Hold
            Wait = w.Wait
        api = API()
        search = {'response': {'docs': [
            {'identifier': 'broken', 'title': 'Science interview'},
            {'identifier': 'good', 'title': 'A discovery', 'description': 'Science interview'}]}}
        details = {'metadata': {'title': 'A discovery', 'licenseurl': 'https://creativecommons.org/licenses/by/4.0/'},
                   'files': [{'name': 'video.mp4', 'size': '123'}]}
        with patch.object(api, 'json_http', create=True, side_effect=[search, w.Wait('unavailable'), details]):
            results = list(public_media.archive('science interview', api))
        self.assertEqual(len(results), 1)
        self.assertTrue(w.local_fallback_eligible(results[0], 'science interview'))


    def test_english_metadata_is_preferred_and_known_other_language_rejected(self):
        self.assertFalse(w.local_fallback_eligible(media(language={'id': 'fr'})))
        self.assertTrue(w.local_fallback_eligible(media(language='eng')))
        self.assertTrue(w.local_fallback_eligible(media(language=None)))
        self.assertLess(public_media.source_priority(media(language='en')),
                        public_media.source_priority(media(language=None)))

    def test_bank_retains_untried_alternatives_and_skips_failed_item_encodes(self):
        s = state()
        s['jobs']['old'] = {'category': 'local_fallback', 'content_type': 'clipper',
                            'status': 'HOLD', 'blocker': 'Source spoken language is not confidently English',
                            'media': media('old')}
        alternate = media('alternate', attribution_url=media('old')['attribution_url'])
        unknown = media('unknown')
        english = media('english', language='en')
        with tempfile.TemporaryDirectory() as tmp, patch.object(w, 'STATE', Path(tmp)), \
             patch.object(public_media, 'discover', return_value=iter([alternate, unknown, english])), \
             patch.object(clipper, 'process', side_effect=w.Hold('Not usable')) as process:
            w.produce_local_fallback(s, 30, time.monotonic()+60, api=w, max_attempts=1)
        self.assertEqual(process.call_args.args[0]['media']['source_url'], english['source_url'])
        self.assertEqual([item['media']['source_url'] for item in s['local_source_bank']], [unknown['source_url']])
        self.assertEqual(s['last_run']['local_fallback_diagnostics']['search_records'], 3)
        self.assertEqual(s['last_run']['local_fallback_diagnostics']['search_filtered'], 1)


    def test_missing_audio_item_does_not_consume_alternate_unknown_encodes(self):
        s = state()
        first = media('first')
        unknown = media('alternate', attribution_url=first['attribution_url'])
        confirmed = media('confirmed', attribution_url=first['attribution_url'], has_audio=True)
        other = media('different')
        s['local_source_bank'] = [{'media': item, 'query': ''} for item in [first, unknown, confirmed, other]]
        # Keep the bank in input order here to reproduce an unknown then a confirmed alternative.
        with tempfile.TemporaryDirectory() as tmp, patch.object(w, 'STATE', Path(tmp)), \
             patch.object(public_media, 'source_priority', return_value=0), \
             patch.object(public_media, 'discover', side_effect=lambda *a, **k: iter([])), \
             patch.object(clipper, 'process', side_effect=w.Hold('Downloaded source has no original audio or video')) as process:
            w.produce_local_fallback(s, 30, time.monotonic()+60, api=w)
        self.assertEqual([call.args[0]['media']['source_url'] for call in process.call_args_list],
                         [first['source_url'], confirmed['source_url'], other['source_url']])
        self.assertEqual(s['last_run']['attempted'], 3)

    def test_previous_missing_audio_holds_skip_same_item_across_runs(self):
        s = state()
        first = media('first')
        for i in range(2):
            s['jobs'][f'old{i}'] = {'content_type': 'clipper', 'status': 'HOLD', 'media': first,
                                   'blocker': 'Downloaded source has no original audio or video'}
        alternate = media('alternate', attribution_url=first['attribution_url'], has_audio=True)
        other = media('different')
        s['local_source_bank'] = [{'media': item, 'query': ''} for item in [alternate, other]]
        with tempfile.TemporaryDirectory() as tmp, patch.object(w, 'STATE', Path(tmp)), \
             patch.object(public_media, 'discover', side_effect=lambda *a, **k: iter([])), \
             patch.object(clipper, 'process', side_effect=w.Hold('Not usable')) as process:
            w.produce_local_fallback(s, 30, time.monotonic()+60, api=w)
        self.assertEqual([call.args[0]['media']['source_url'] for call in process.call_args_list], [other['source_url']])

    def test_silent_stock_reel_is_not_speech_candidate(self):
        self.assertFalse(w.local_fallback_eligible(media(title='Stock Footage II')))

    def test_category_cleanup_preserves_audio_failure_evidence(self):
        s = state()
        job = {'category': 'local_fallback', 'content_type': 'clipper', 'status': 'HOLD',
               'media': media(title='Stock footage II'),
               'blocker': 'Downloaded source has no original audio or video'}
        s['jobs']['silent'] = job
        w.enforce_pulse_format(s)
        self.assertEqual(job['status'], 'HOLD')
        self.assertEqual(job['blocker'], 'Downloaded source has no original audio or video')

    def test_public_domain_mark_does_not_establish_broadcast_rights(self):
        marked = 'https://creativecommons.org/publicdomain/mark/1.0/'
        for title in ('Superhuman On China TV News', 'Swiss Radio And Television News', 'Sat. 1 Clever'):
            self.assertFalse(w.local_fallback_eligible(media(title=title, license_url=marked)))
        self.assertTrue(w.local_fallback_eligible(media(title='USGS Volcano Science Demonstration', license_url=marked, creator='USGS', description='Public domain. Original https://www.usgs.gov/video/example')))
        self.assertFalse(w.local_fallback_eligible(media(title='Modern documentary', license_url=marked, creator='Individual uploader')))

    def test_distinct_uploader_aliases_do_not_consume_two_attempts(self):
        s = state()
        first = media('first', source_group='archive:group-a')
        alias = media('alias', source_group='archive:group-a')
        other = media('other', source_group='archive:group-b')
        s['local_source_bank'] = [{'media': item, 'query': ''} for item in (first, alias, other)]
        with tempfile.TemporaryDirectory() as tmp, patch.object(w, 'STATE', Path(tmp)), \
             patch.object(public_media, 'discover', side_effect=lambda *a, **k: iter([])), \
             patch.object(clipper, 'process', side_effect=w.Hold('Source spoken language is not confidently English')) as process:
            w.produce_local_fallback(s, 30, time.monotonic()+60, api=w)
        self.assertEqual([call.args[0]['media']['source_url'] for call in process.call_args_list],
                         [first['source_url'], other['source_url']])
        self.assertEqual(s['last_run']['attempted'], 2)

    def test_daily_quota_exhaustion_gives_local_route_all_five_attempts(self):
        s = state()
        s['jobs'] = {}
        budget = w.Budget(s)
        budget.counts['ai'] = 96
        deadline = time.monotonic() + 60
        def local(state, target, until, **kwargs):
            self.assertEqual(deadline, until)
            self.assertNotIn('max_attempts', kwargs)
            state['last_run']['attempted_ids'] = ['a', 'b', 'c', 'd', 'e']
        with patch.dict(__import__('os').environ, {'MAX_AI_CALLS': '96', 'MAX_CANDIDATES_PER_RUN': '5'}), \
             patch.object(w, 'produce_local_fallback', side_effect=local) as fallback, \
             patch.object(w, 'produce_batch') as batch:
            w.run_production_routes(s, budget, 30, deadline)
        fallback.assert_called_once()
        batch.assert_not_called()
        self.assertEqual(len(s['last_run']['attempted_ids']), 5)
