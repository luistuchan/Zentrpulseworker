import os
import hashlib
from datetime import datetime, timezone
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import clipper
import public_media
from test_worker import w


def media(name='first', **changes):
    provider = changes.get('provider','Internet Archive')
    basis = {'Internet Archive':'original_item_date','PeerTube':'originally_published','NASA':'date_created'}.get(provider)
    return {'source_content_date':datetime.now(timezone.utc).date().isoformat(),'source_date_basis':basis,
            'provider': 'Internet Archive', 'source_url': f'https://archive.org/download/{name}/video.mp4',
            'attribution_url': f'https://archive.org/details/{name}',
            'title': 'A remarkable discovery', 'description': 'Science interview with a researcher',
            'license_url': 'https://creativecommons.org/licenses/by/4.0/', **changes}


def state():
    return {'jobs': {}, 'last_run': {'attempted_ids': [], 'completed_ids': [], 'completed': 0}}


class LocalFallbackTests(unittest.TestCase):
    def setUp(self):
        # Unit tests never contact the curated source catalog. The provider
        # has separate deterministic origin and expiry tests.
        catalog = patch.object(public_media, "verified_dvids_candidates", return_value=iter([]))
        catalog.start()
        self.addCleanup(catalog.stop)
        # Press candidates now precede DVIDS. Isolate unrelated routes from
        # that independent publisher so a successful live response cannot
        # consume these fixtures' bounded attempt.
        press_catalog = patch("press_story.catalog", return_value=[])
        press_catalog.start()
        self.addCleanup(press_catalog.stop)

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
             patch.object(public_media, 'discover', side_effect=lambda query, *a, **k: iter([media(), media('second')]) if query == 'science interview' else iter([])), \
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
                 patch.object(public_media, 'discover', side_effect=lambda query, *a, **k: iter([media(), media('second')]) if query == 'science interview' else iter([])), \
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
        details = {'metadata': {'title': 'A discovery', 'date':datetime.now(timezone.utc).date().isoformat(), 'licenseurl': 'https://creativecommons.org/licenses/by/4.0/'},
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
             patch.object(public_media, 'discover', side_effect=lambda query, *a, **k: iter([alternate, unknown, english]) if query == 'science interview' else iter([])), \
             patch.object(clipper, 'process', side_effect=w.Hold('Not usable')) as process:
            w.produce_local_fallback(s, 30, time.monotonic()+60, api=w, max_attempts=1)
        self.assertEqual(process.call_args.args[0]['media']['source_url'], english['source_url'])
        self.assertEqual([item['media']['source_url'] for item in s['local_source_bank']], [unknown['source_url']])
        self.assertEqual(s['last_run']['local_fallback_diagnostics']['search_records'], 3)
        self.assertEqual(s['last_run']['local_fallback_diagnostics']['search_filtered'], 1)
        self.assertEqual(s['last_run']['local_fallback_diagnostics']['search_rejection_reasons'], {'previously_rejected_or_used': 1})


    def test_rejected_search_records_report_specific_bounded_reasons(self):
        s = state()
        wrong = media('wrong', title='Unrelated event', description='Unrelated details')
        license_denied = media('denied', license_url='https://creativecommons.org/licenses/by-nc/4.0/')
        with tempfile.TemporaryDirectory() as tmp, patch.object(w, 'STATE', Path(tmp)), \
             patch.object(public_media, 'discover', side_effect=lambda query, *a, **k: iter([wrong, license_denied]) if query == 'science interview' else iter([])), \
             patch.object(clipper, 'process') as process:
            w.produce_local_fallback(s, 30, time.monotonic()+60, api=w, max_attempts=1)
        process.assert_not_called()
        info = s['last_run']['local_fallback_diagnostics']
        self.assertEqual(info['search_records'], 2)
        self.assertEqual(info['search_filtered'], 2)
        self.assertEqual(info['search_rejection_reasons'], {'query_metadata_mismatch': 1, 'license_not_permitted': 1})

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

    def test_cached_prior_editorial_hold_rechecked_only_when_current_gate_passes(self):
        from datetime import datetime, timezone
        blocker = 'Editorial gate: no worthwhile excerpt with a grounded introduction and payoff'
        s = state()
        good = media('valid')
        weak = media('weak')
        mismatched = media('mismatched')
        for i, candidate in enumerate((good, weak, mismatched)):
            jid = hashlib.sha256(('local-fallback:' + candidate['source_url']).encode()).hexdigest()[:16]
            s['jobs'][jid] = {'id': jid, 'title': candidate['title'], 'category': 'local_fallback',
                'content_type': 'clipper', 'status': 'HOLD', 'blocker': blocker, 'attempts': 1,
                'last_attempt_at': datetime.now(timezone.utc).isoformat(), 'media': candidate,
                'editorial_checked_version': clipper.EDITORIAL_GATE_VERSION - 1,
                'asr_language_check': {'probability': 1 - i*.01}}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good_text = ('The athlete shattered the record on Saturday. Nobody expected her to finish because she '
                         'had been running behind the leaders until the final lap. She caught both runners in '
                         'the last straight and crossed the line first. The crowd jumped up and cheered.')
            for job in s['jobs'].values():
                folder = root / job['id']
                folder.mkdir()
                source = folder / 'source.mp4'
                source.write_bytes(b'fixture')
                sha = w.digest(source)
                w.atomic_json(folder/'source.json', {'source_url': job['media']['source_url'],
                    'filename': 'source.mp4', 'sha256': sha})
                text = good_text if job['media'] != weak else 'People are meeting to talk about the usual plan and welcome back to this discussion of the mission because we like to support our work.'
                words = [{'word': token, 'start': n*.55, 'end': (n+1)*.55} for n,token in enumerate(text.split())]
                w.atomic_json(folder/'transcript.json', {'source_sha256': sha if job['media'] != mismatched else 'wrong',
                    'language_verified': 'en', 'words': words})
            with patch.object(w, 'WORK', root), patch.object(w, 'STATE', root), \
                    patch.object(w, 'duration', return_value=60), \
                    patch.object(public_media, 'discover', side_effect=lambda *a, **k: iter([])), \
                    patch.object(clipper, 'process', side_effect=w.Hold('Fixture continued to media quality')) as process:
                w.produce_local_fallback(s, 30, time.monotonic()+60, api=w)
                self.assertEqual(process.call_count, 1)
                self.assertEqual(process.call_args.args[0]['media']['source_url'], good['source_url'])
                self.assertEqual(process.call_args.args[0]['attempts'], 2)
                self.assertEqual(s['last_run']['local_fallback_diagnostics']['editorial_reopened'], 1)
                self.assertEqual(w.recheck_cached_editorial_hold(s, 30, time.monotonic()+60, api=w)[1], 0)

    def test_new_editorial_hold_is_not_reopened_without_gate_change(self):
        s = state()
        s['jobs']['new'] = {'id': 'new', 'category': 'local_fallback', 'status': 'HOLD',
            'blocker': 'Editorial gate: no worthwhile excerpt with a grounded introduction and payoff',
            'editorial_checked_version': clipper.EDITORIAL_GATE_VERSION, 'attempts': 1, 'media': media()}
        self.assertEqual(w.recheck_cached_editorial_hold(s, 30, time.monotonic()+60, api=w), (0, 0))

    def test_old_subtitle_hold_reopened_only_after_updated_ocr_confirms(self):
        s = state()
        candidate = media('ocr')
        job = {'id': 'ocr', 'category': 'local_fallback', 'content_type': 'clipper', 'status': 'HOLD',
               'title': candidate['title'], 'blocker': 'Conflicting embedded non-English subtitles detected; select another source',
               'editorial_checked_version': clipper.EDITORIAL_GATE_VERSION, 'subtitle_checked_version': 1,
               'attempts': 1, 'media': candidate}
        s['jobs']['ocr'] = job
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / 'ocr'
            folder.mkdir()
            source = folder / 'source.mp4'
            source.write_bytes(b'fixture')
            sha = w.digest(source)
            w.atomic_json(folder/'source.json', {'source_url': candidate['source_url'], 'filename': 'source.mp4', 'sha256': sha})
            words = [{'word': 'word', 'start': i*.5, 'end': (i+1)*.5} for i in range(30)]
            w.atomic_json(folder/'transcript.json', {'source_sha256': sha, 'language_verified': 'en', 'words': words})
            with patch.object(w, 'WORK', root), patch.object(w, 'duration', return_value=60), \
                 patch.object(clipper, 'editorial_highlight', return_value=(1, 27, words, 'fixture')), \
                 patch.object(clipper, 'check_embedded_subtitles') as ocr:
                self.assertEqual(w.recheck_cached_editorial_hold(s, 30, time.monotonic()+60, api=w), (1, 1))
                ocr.assert_called_once()
                self.assertEqual(job['status'], 'WAITING')
                self.assertEqual(job['subtitle_checked_version'], clipper.SUBTITLE_CHECK_VERSION)

    def test_framing_hold_requires_current_cached_native_cut_and_visible_subject(self):
        s = state()
        candidate = media('framing')
        job = {'id': 'framing', 'category': 'local_fallback', 'content_type': 'clipper', 'status': 'HOLD',
               'title': candidate['title'], 'blocker': 'Editorial gate: prolonged small foreground and no relevant visual variation',
               'editorial_checked_version': clipper.EDITORIAL_GATE_VERSION, 'framing_checked_version': 1,
               'attempts': 1, 'media': candidate}
        s['jobs']['framing'] = job
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / 'framing'
            folder.mkdir()
            source = folder / 'source.mp4'
            source.write_bytes(b'fixture')
            sha = w.digest(source)
            w.atomic_json(folder/'source.json', {'source_url': candidate['source_url'], 'filename': 'source.mp4', 'sha256': sha})
            words = [{'word': 'word', 'start': i*.5, 'end': (i+1)*.5} for i in range(30)]
            w.atomic_json(folder/'transcript.json', {'source_sha256': sha, 'language_verified': 'en', 'words': words})
            with patch.object(w, 'WORK', root), patch.object(w, 'duration', return_value=60), \
                 patch.object(clipper, 'editorial_highlight', return_value=(1, 27, words, 'fixture')), \
                 patch.object(clipper, 'native_visual_cuts', return_value=[8.5]), \
                 patch.object(clipper, 'track_faces', return_value=[]), \
                 patch.object(clipper, 'shot_plan', return_value=[{'start': 0, 'end': 8.5, 'centers': [[0, 2, 2, 1]]}]):
                self.assertEqual(w.recheck_cached_editorial_hold(s, 30, time.monotonic()+60, api=w), (1, 1))
                self.assertEqual(job['status'], 'WAITING')
                self.assertEqual(job['framing_checked_version'], clipper.CLIP_FRAMING_CHECK_VERSION)

    def test_local_search_interleaves_all_eight_categories(self):
        self.assertEqual(set(w.LOCAL_FALLBACK_QUERY_GROUPS), set(w.CONTENT_CYCLE))
        for off in range(0, len(w.LOCAL_FALLBACK_QUERIES), 8):
            families = [w.local_editorial_category(q) for q in w.LOCAL_FALLBACK_QUERIES[off:off+8]]
            self.assertEqual(len(families), 8)
            self.assertEqual(set(families), set(w.CONTENT_CYCLE))

    def test_recent_science_output_blocks_repeat_science_even_under_other_query(self):
        s = state()
        s['jobs']['recent'] = {'category':'local_fallback','status':'REVIEW_REQUIRED',
                               'editorial_category':'science','completed_at':'2026-12-26T22:00:00Z','video_sha256':'receipt-hash'}
        s['telegram_deliveries'] = {'receipt':{'status':'DELIVERED','message_id':187,'video_sha256':'receipt-hash'}}
        s['local_source_bank'] = [{'query':'museum curator interview', 'media': media('science',
            title='NOAA Ocean Exploration eDNA', description='Museum curator interview about eDNA')},
            {'query':'sports interview','media':media('sports', title='Athlete sports interview',description='Sports interview')}]
        with tempfile.TemporaryDirectory() as tmp, patch.object(w, 'STATE', Path(tmp)), \
             patch.object(public_media, 'discover', side_effect=lambda *a, **k: iter([])), \
             patch.object(clipper, 'process', side_effect=w.Hold('Fixture')) as process:
            w.produce_local_fallback(s, 30, time.monotonic()+60, api=w)
        self.assertEqual([c.args[0]['editorial_category'] for c in process.call_args_list], ['sports'])
        self.assertEqual(s['last_run']['local_fallback_diagnostics']['categories_deferred'], ['science'])
        self.assertEqual(w.local_editorial_category('museum curator interview', {'title':'NOAA Ocean Exploration eDNA'}), 'science')

    def test_old_science_animation_cannot_bypass_category_cooldown(self):
        self.assertEqual(w.local_editorial_category('', {'title':'El Nino and La Nina', 'description':'An animation for earth science concepts.'}), 'science')
        self.assertEqual(w.local_editorial_category('cultural interview', {'title':'El Niño', 'description':'Climate animation'}), 'science')

    def test_mismatched_queries_and_dubbed_feature_never_enter_local_attempts(self):
        self.assertFalse(w.local_fallback_eligible(media(title='Drunken Master [1978 Uncut Cantonese subtitled and dubbed in English]',
            description='Music producer interview'), 'music producer interview'))
        self.assertFalse(w.local_fallback_eligible(media(title='The Last Word', description='A conversation. ' + 'unrelated details '*40 + 'Comedy.'), 'comedy conversation'))
        self.assertFalse(w.local_fallback_eligible(media(title='An arts event', description='Published by a press. ' + 'unrelated details '*40 + 'International conference.'), 'international press conference'))
        self.assertTrue(w.local_fallback_eligible(media(title='Sports coach explains a comeback', description='An interview with a sports coach.'), 'coach interview'))

    def test_multiple_candidates_in_one_category_do_not_starve_other_categories(self):
        s = state()
        def discover(query, *args, **kwargs):
            if query == 'world news interview' or query == 'international affairs interview':
                return iter([media(f'world{i}',title='International affairs interview',description='International affairs interview') for i in range(5)])
            return iter([media(query.replace(' ','-'),title=query,description=query)])
        with tempfile.TemporaryDirectory() as tmp, patch.object(w, 'STATE', Path(tmp)), \
             patch.object(public_media, 'discover', side_effect=discover), \
             patch.object(clipper, 'process', side_effect=w.Hold('Fixture')) as process:
            w.produce_local_fallback(s, 30, time.monotonic()+60, api=w)
        categories = [c.args[0]['editorial_category'] for c in process.call_args_list]
        self.assertEqual(len(categories), 5)
        self.assertEqual(len(set(categories)), 5)

    def test_unrelated_explicit_title_and_music_performance_not_downloaded(self):
        self.assertFalse(w.local_fallback_eligible(media(title='Discussion about adult film scenes')))
        self.assertFalse(w.local_fallback_eligible(media(title='Official music video')))
        self.assertTrue(w.local_fallback_eligible(media(title='Musician interview', description='Music producer interview')))

    def test_local_rejects_broadcast_reposts_and_obvious_unknown_language(self):
        self.assertFalse(w.local_fallback_eligible(media(provider='PeerTube', title='Reality Winner: The 60 Minutes Interview', description='Presidential interview', language='en'), 'presidential interview'))
        self.assertFalse(w.local_fallback_eligible(media(provider='PeerTube', title='Film production interview | مقابلة مع مخرج الفيلم', description='حديث مع مخرج الفيلم عن حياته. Film production interview', language={'id':None,'label':'Unknown'}), 'film production interview'))
        self.assertTrue(w.local_fallback_eligible(media(provider='PeerTube', title='Film production interview: George Barbari', description='Film production interview about his work.', language='en'), 'film production interview'))

    def test_catalog_source_respects_normal_attempt_budget_and_disclaimer(self):
        from datetime import datetime, timezone
        record = dict(public_media.dvids_catalog()[0])
        record['rights_checked_on'] = datetime.now(timezone.utc).date().isoformat()
        s = state()
        with tempfile.TemporaryDirectory() as tmp, patch.object(w, 'STATE', Path(tmp)), \
             patch.object(public_media, 'dvids_catalog', return_value=[record]), \
             patch.object(public_media, 'verified_dvids_candidates', return_value=iter([record])), \
             patch.object(public_media, 'discover', return_value=iter([])), \
             patch.object(clipper, 'process', side_effect=w.Hold('Fixture draft held')) as process:
            self.assertTrue(w.local_fallback_eligible(record))
            self.assertEqual(w.local_editorial_category('', record), 'culture')
            w.produce_local_fallback(s, 30, time.monotonic()+60, api=w, max_attempts=1)
            self.assertEqual(process.call_count, 1)
            self.assertEqual(len(s['last_run']['attempted_ids']), 1)
            self.assertEqual(s['last_run']['completed_ids'], [])
            caption = Path(tmp) / 'caption.ass'
            w.captions('test', 2, caption)
            clipper.append_nonendorsement(caption, 2, w, public_media.DVIDS_DISCLAIMER)
            self.assertIn('NonEndorsement', caption.read_text())
            self.assertIn('does not imply or constitute DoW endorsement.', caption.read_text())

    def test_known_rejected_interview_series_is_not_recycled(self):
        self.assertFalse(w.local_fallback_eligible(media(title='MarginalizedAadhaar: T Shrinivasan', description='Documentary interview')))
        self.assertTrue(w.local_fallback_eligible(media(title='Another documentary interview', description='Documentary interview')))

    def test_undelivered_review_drafts_cannot_reset_category_cooldown(self):
        s = state()
        s['jobs'] = {'science':{'category':'local_fallback','editorial_category':'science','status':'REVIEW_REQUIRED',
                               'completed_at':'2026-12-26T22:00:00Z','video_sha256':'delivered'},
                     'culture':{'category':'local_fallback','editorial_category':'culture','status':'REVIEW_REQUIRED',
                               'completed_at':'2026-12-26T22:10:00Z','video_sha256':'stale1'},
                     'creator':{'category':'local_fallback','editorial_category':'creators','status':'REVIEW_REQUIRED',
                               'completed_at':'2026-12-26T22:20:00Z','video_sha256':'stale2'}}
        s['telegram_deliveries']={'receipt':{'status':'DELIVERED','message_id':1,'video_sha256':'delivered'}}
        self.assertEqual(w.recent_editorial_categories(s),['science'])

    def test_undelivered_draft_revalidates_source_and_never_retries_uncertain_receipt(self):
        from datetime import datetime,timezone
        s=state()
        candidate=media('legitimate')
        bad=media('bad',title='Madonna Rollingstone Interview',license_url='https://creativecommons.org/publicdomain/zero/1.0/')
        for jid,src,h in (('good',candidate,'old-good'),('bad',bad,'old-bad'),('uncertain',media('uncertain'),'old-uncertain')):
            s['jobs'][jid]={'id':jid,'category':'local_fallback','content_type':'clipper','status':'REVIEW_REQUIRED',
                'title':src['title'],'media':src,'video_sha256':h,'attempts':1,'completed_at':datetime.now(timezone.utc).isoformat()}
        s['telegram_deliveries']={'uncertain':{'status':'UNCONFIRMED','video_sha256':'old-uncertain'}}
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            folder=root/'good';folder.mkdir()
            source=folder/'source.mp4';source.write_bytes(b'fixture')
            sha=w.digest(source)
            w.atomic_json(folder/'source.json',{'source_url':candidate['source_url'],'filename':'source.mp4','sha256':sha})
            words=[{'word':'word','start':i*.5,'end':(i+1)*.5} for i in range(30)]
            w.atomic_json(folder/'transcript.json',{'source_sha256':sha,'language_verified':'en','words':words})
            with patch.object(w,'WORK',root),patch.object(w,'duration',return_value=60), \
                 patch.object(clipper,'editorial_highlight',return_value=(1,27,words,'fixture')):
                checked,reopened=w.recheck_undelivered_local_drafts(s,30,time.monotonic()+60,api=w)
        self.assertEqual(reopened,1)
        self.assertEqual(s['jobs']['bad']['status'],'HOLD')
        self.assertEqual(s['jobs']['good']['status'],'WAITING')
        self.assertEqual(s['jobs']['good']['prior_undelivered_draft']['video_sha256'],'old-good')
        self.assertEqual(s['jobs']['uncertain']['status'],'REVIEW_REQUIRED')
    def test_new_exact_long_staged_source_reaches_exchange_renderer(self):
        import exchange_story
        source = next(r for r in public_media.dvids_catalog() if r.get('official_video_id')=='OM8uxnfCqwo')
        previous = next(r for r in public_media.dvids_catalog() if r.get('official_video_id')=='9YoC172HTyA')
        s=state()
        s['jobs']['prior']={'category':'local_fallback','editorial_category':'world_news',
                            'status':'REVIEW_REQUIRED','media':previous,'video_sha256':'prior-hash',
                            'completed_at':datetime.now(timezone.utc).isoformat()}
        s['telegram_deliveries']={'prior':{'status':'DELIVERED','message_id':223,'video_sha256':'prior-hash'}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(w,'STATE',Path(tmp)), \
             patch.object(public_media,'verified_dvids_candidates',return_value=iter([source])), \
             patch.object(public_media,'discover',return_value=iter([])), \
             patch.object(exchange_story,'render',side_effect=w.Hold('fixture')) as render:
            self.assertTrue(w.local_fallback_eligible(source))
            w.produce_local_fallback(s,30,time.monotonic()+60,api=w,max_attempts=1)
            render.assert_called_once()
            self.assertEqual(len(s['last_run']['attempted_ids']),1)
            self.assertEqual(s['last_run']['local_fallback_diagnostics']['metadata_rejected'],0)

    def test_explicit_science_deferral_applies_even_with_no_prior_delivery(self):
        with patch.dict(os.environ,{'PULSE_DEFER_SCIENCE':'1'}):
            state={'jobs':{}}
            self.assertIn('science',w.editorial_cooldown(state))
            self.assertNotIn('world_news',w.editorial_cooldown(state))
        with patch.dict(os.environ,{'PULSE_DEFER_SCIENCE':'0'}):
            self.assertNotIn('science',w.editorial_cooldown({'jobs':{}}))

    def test_president_cooldown_uses_actual_deliveries_and_blocks_query_alias(self):
        s=state()
        s['jobs']['trump1']={'category':'local_fallback','editorial_category':'president','status':'REVIEW_REQUIRED',
                             'completed_at':'2026-12-27T01:00:00Z','video_sha256':'trump'}
        s['telegram_deliveries']={'trump':{'status':'DELIVERED','message_id':1,'video_sha256':'trump'}}
        self.assertIn('president',w.editorial_cooldown(s))
        self.assertEqual(w.local_editorial_category('creator funny moment',media(title='Trump jokes about a bill')),'president')
        s['jobs']['sports']={'category':'sports','status':'QUEUED','id':'sports','title':'A sports moment'}
        s['jobs']['politics']={'category':'president','status':'QUEUED','id':'politics','title':'President news'}
        s['jobs']['mislabel']={'category':'world_news','status':'QUEUED','id':'mislabel','title':'Trump jokes again'}
        s['content_batch']={'category':'president','completed':1}
        self.assertEqual(w.current_batch(s)['category'],'sports')
        self.assertEqual(s['deferred_content_batches']['president']['completed'],1)
        for i,family in enumerate(('sports','creators'),2):
            s['jobs'][family].update(status='REVIEW_REQUIRED',completed_at=f'2026-12-27T0{i}:00:00Z',video_sha256=family) if family in s['jobs'] else s['jobs'].update({family:{'category':family,'status':'REVIEW_REQUIRED','completed_at':f'2026-12-27T0{i}:00:00Z','video_sha256':family}})
            s['telegram_deliveries'][family]={'status':'DELIVERED','message_id':i,'video_sha256':family}
        self.assertNotIn('president',w.editorial_cooldown(s))
