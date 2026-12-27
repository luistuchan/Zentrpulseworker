import copy
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('pulse', Path(__file__).resolve().parents[1] / 'worker.py')
w = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(w)


def fixture():
    quote = 'This is a documented example with enough exact text to validate.'
    sources = [{'id': 's1', 'url': 'https://alpha.example/article', 'text': quote},
               {'id': 's2', 'url': 'https://beta.example/article', 'text': quote + ' Second.'}]
    claims = [{'id': 'c1', 'text': 'An example.', 'evidence': [{'source_id': 's1', 'quote': quote},
                                                           {'source_id': 's2', 'quote': quote}]}]
    scenes = [{'id': f's{i:02}', 'narration': 'This documented example explains how a mechanism works clearly.',
               'claim_ids': ['c1'], 'visual_query': 'mechanism', 'visual_description': 'A mechanism',
               'requires_exact_footage': True} for i in range(1, 7)]
    return {'decision': 'draft', 'title': 'Example', 'description': 'Explanation',
            'claims': claims, 'scenes': scenes}, sources


class WorkerTests(unittest.TestCase):
    def test_exhausted_candidate_replaced_without_relaxing_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = {'jobs': {
                'old': {'id': 'old', 'title': 'Old exhausted topic', 'category': 'science',
                        'status': 'WAITING', 'attempts': 4, 'created_at': '1'},
                'new': {'id': 'new', 'title': 'Fresh scientific finding', 'category': 'science',
                        'status': 'QUEUED', 'attempts': 0, 'created_at': '2'},
            }}
            def process(job, budget, target):
                if job['id'] == 'old':
                    raise w.Wait('Candidate reached 10 Gemini requests; saved progress')
                folder = root / 'output' / job['id']
                folder.mkdir(parents=True)
                video = folder / 'video.mp4'
                video.write_bytes(b'fixture only')
                w.atomic_json(folder / 'review.json', {'video_sha256': w.digest(video)})
                job['status'] = 'REVIEW_REQUIRED'
            with patch.object(w, 'STATE', root / 'state'), patch.object(w, 'WORK', root / 'work'), \
                    patch.object(w, 'OUTPUT', root / 'output'), patch.object(w, 'process', side_effect=process), \
                    patch.dict(os.environ, {'MAX_AI_CALLS': '96'}):
                w.produce_batch(state, w.Budget(state), 30)
            self.assertEqual(state['jobs']['old']['status'], 'HOLD')
            self.assertEqual(state['jobs']['old']['attempts'], 5)
            self.assertEqual(state['last_run']['attempted_ids'], ['old', 'new'])
            self.assertEqual(state['last_run']['completed_ids'], ['new'])

    def test_stalled_category_leaves_attempts_for_other_categories(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = {'jobs': {
                **{f'bad{i}': {'id': f'bad{i}', 'title': f'Science {i}', 'category': 'science',
                              'status': 'QUEUED', 'attempts': 0, 'created_at': str(i)}
                   for i in range(5)},
                'good': {'id': 'good', 'title': 'A movie effect', 'category': 'movies', 'assets': {'s01': {'path': 'fixture.mp4'}},
                         'status': 'QUEUED', 'attempts': 0, 'created_at': '6'},
            }, 'content_cycle_index': w.CONTENT_CYCLE.index('science')}
            def process(job, budget, target):
                if job['id'] != 'good':
                    raise w.Hold('Unsuitable evidence')
                folder = root / 'output' / job['id']
                folder.mkdir(parents=True)
                video = folder / 'video.mp4'
                video.write_bytes(b'fixture only')
                w.atomic_json(folder / 'review.json', {'video_sha256': w.digest(video)})
                job['status'] = 'REVIEW_REQUIRED'
            with patch.object(w, 'STATE', root / 'state'), patch.object(w, 'WORK', root / 'work'), \
                 patch.object(w, 'OUTPUT', root / 'output'), patch.object(w, 'process', side_effect=process):
                w.produce_batch(state, w.Budget(state), 30)
            self.assertEqual(state['last_run']['attempted_ids'], ['bad0', 'bad1', 'good'])
            self.assertEqual(state['last_run']['completed_ids'], ['good'])
            self.assertEqual(state['jobs']['bad2']['status'], 'QUEUED')

    def test_cache_cleanup_keeps_selected_assets_and_rendered_parts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / 'draft'
            folder.mkdir()
            selected = folder / 'pixabay_1.mp4'
            unused = folder / 'pixabay_2.mp4'
            rendered = folder / 's01.mp4'
            for path in (selected, unused, rendered, unused.with_suffix('.jpg')):
                path.write_bytes(b'fixture')
            w.atomic_json(folder / 's01.selected.json', {'filename': selected.name})
            with patch.object(w, 'WORK', root):
                w.prune_resumable_media({'jobs': {'draft': {'id': 'draft'}}})
            self.assertTrue(selected.is_file())
            self.assertTrue(rendered.is_file())
            self.assertFalse(unused.exists())
            self.assertFalse(unused.with_suffix('.jpg').exists())

    def test_provider_quota_preserves_candidate_attempt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = {'jobs': {'old': {'id': 'old', 'title': 'Science topic', 'category': 'science',
                                      'status': 'QUEUED', 'attempts': 4}}}
            with patch.object(w, 'STATE', root), patch.object(w, 'WORK', root), \
                    patch.object(w, 'process', side_effect=w.Wait('AI request cap reached; saved progress')), \
                    patch.dict(os.environ, {'MAX_AI_CALLS': '96'}):
                w.produce_batch(state, w.Budget(state), 30)
            self.assertEqual(state['jobs']['old']['status'], 'WAITING')
            self.assertEqual(state['jobs']['old']['attempts'], 4)

    def test_publisher_backup_excludes_existing_topics(self):
        from email.utils import format_datetime
        published = format_datetime(datetime.now(timezone.utc))
        rss = f'<rss><channel><item><title>Old duplicate scientific report</title><link>https://example.org/old</link></item><item><title>Fresh experiment reveals a mechanism</title><link>https://example.org/new</link><pubDate>{published}</pubDate></item></channel></rss>'.encode()
        with patch.object(w, 'http', return_value=(rss, '', 'application/rss+xml')):
            leads = w.backup_publisher_leads('science', ['Old duplicate scientific report'])
        self.assertEqual([x['source_urls'] for x in leads], [['https://example.org/new']])
        self.assertEqual(leads[0]['content_type'], 'explainer')

    def test_stalled_news_batch_does_not_restore_excluded_clipper(self):
        news_batch = {'category': 'world_news', 'completed': 1, 'story_keys': ['prior-news']}
        state = {
            'content_batch': news_batch,
            'jobs': {
                'news': {'id': 'news', 'title': 'Waiting news', 'category': 'world_news',
                         'status': 'WAITING', 'blocker': 'AI request cap reached'},
                'clip': {'id': 'clip', 'title': 'Stream highlight', 'category': 'clipper',
                         'content_type': 'clipper', 'status': 'QUEUED'},
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(w, 'WORK', root), patch.object(w, 'STATE', root), \
                    patch.object(w, 'process', side_effect=w.Hold('Test clip source unavailable')) as process, \
                    patch.dict(os.environ, {'MAX_AI_CALLS': '96'}):
                budget = w.Budget(state)
                budget.counts['ai'] = 96
                w.produce_batch(state, budget, 30)
        self.assertEqual(state['last_run']['attempted_ids'], [])
        self.assertEqual(state['deferred_content_batches']['world_news'], news_batch)
        self.assertEqual(state['jobs']['news']['status'], 'WAITING')
        process.assert_not_called()

    def test_description_credit_policy(self):
        meta = {'provider': 'Internet Archive', 'license_url': 'https://creativecommons.org/licenses/by/4.0/', 'creator': 'Example', 'source_url': 'https://example.org/video'}
        self.assertTrue(w.description_credit_allowed(meta))
        self.assertFalse(w.description_credit_allowed({**meta, 'requires_on_screen_credit': True}))
        self.assertFalse(w.description_credit_allowed({'provider': 'unknown'}))
        self.assertIn('Example', w.footage_credit_lines([meta])[0])

    def test_preflight_excludes_youtube_and_invalid_files_without_stopping(self):
        def clip(id, url, provider='PeerTube'):
            return {'id': id, 'title': id, 'content_type': 'clipper',
                    'category': 'clipper', 'status': 'QUEUED',
                    'media': {'source_url': url, 'provider': provider,
                              'rights_confirmed': True, 'rights_note': 'Reusable test source'}}
        state = {'jobs': {
            'a': clip('a', 'https://www.youtube.com/watch?v=example'),
            'b': clip('b', 'https://one.example/no-audio.mp4'),
            'c': clip('c', 'https://two.example/ready.mp4'),
            'd': clip('d', 'https://three.example/blocked.mp4'),
            'e': clip('e', 'https://four.example/ready.mp4'),
            'f': clip('f', 'https://www.facebook.com/watch?v=example'),
        }}
        checked = []
        def loader(job, folder, api):
            checked.append(job['id'])
            if job['id'] == 'd':
                raise w.Wait('HTTP 429')
            path = folder / 'source.mp4'
            path.write_bytes(b'test')
            return path, {}
        def probe(path):
            return {'streams': [{'codec_type': 'video'}] +
                    ([] if path.parent.name == 'b' else [{'codec_type': 'audio'}])}
        warnings = []
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(w, 'WORK', root), patch.object(w, 'STATE', root), \
                    patch.object(w, 'probe', side_effect=probe), patch.object(w, 'duration', return_value=60):
                w.preflight_sources(state, warnings, api=w, source_loader=loader)
        self.assertEqual(checked, ['b', 'c', 'd', 'e'])
        self.assertEqual(state['jobs']['a']['status'], 'HOLD')
        self.assertEqual(state['jobs']['b']['status'], 'HOLD')
        self.assertEqual(state['jobs']['c']['status'], 'QUEUED')
        self.assertEqual(state['jobs']['d']['status'], 'SOURCE_PENDING')
        self.assertEqual(state['jobs']['e']['status'], 'QUEUED')
        self.assertEqual(state['jobs']['f']['status'], 'HOLD')

    def test_valid_plan(self):
        plan, sources = fixture()
        self.assertIs(w.validate_plan(plan, sources, 20), plan)

    def test_editorial_narration_has_no_scene_quota(self):
        plan, sources = fixture()
        # Fully narrated, one quiet beat, quiet opening, and mostly quiet are all valid.
        for silent_indices in ((), (2,), (0,), (1, 2, 3, 4, 5), (0, 1, 2, 3, 4, 5)):
            candidate = copy.deepcopy(plan)
            for i in silent_indices:
                candidate['scenes'][i]['narration'] = ''
            self.assertIs(w.validate_plan(candidate, sources, 20, sparse=True), candidate)

    def test_narration_coverage_reports_without_a_quota(self):
        scenes = [{'narration': 'Watch this.'}, {'narration': ''}, {'narration': ''}]
        with patch.object(w, 'duration', side_effect=[3, 4.5, 4.5]):
            coverage = w.narration_coverage(scenes, ['a', 'b', 'c'])
        self.assertEqual(coverage['spoken_scene_fraction'], .25)
        with patch.object(w, 'duration', side_effect=[8, 1, 1]):
            coverage = w.narration_coverage(scenes, ['a', 'b', 'c'])
        self.assertEqual(coverage['spoken_scene_fraction'], .8)
        self.assertNotIn('maximum_fraction', coverage)

    def test_visual_only_beat_never_calls_tts_and_has_no_captions(self):
        if not w.shutil.which('ffmpeg') or not w.shutil.which('ffprobe'):
            self.skipTest('FFmpeg unavailable')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            scene = {'id': 's02', 'narration': ''}
            with patch.object(w, 'speech', side_effect=AssertionError('Unexpected TTS')):
                audio, seconds = w.narration(scene, folder, {})
            self.assertAlmostEqual(seconds, w.VISUAL_ONLY_SECONDS, places=2)
            self.assertTrue(audio.exists())
            sub = folder / 's02.ass'
            w.captions('', seconds, sub)
            self.assertNotIn('Dialogue:', sub.read_text())

    def test_fabricated_quote_rejected(self):
        plan, sources = fixture()
        plan['claims'][0]['evidence'][0]['quote'] = 'Fabricated quote not in the source text.'
        with self.assertRaises(w.Hold):
            w.validate_plan(plan, sources, 20)

    def test_one_domain_rejected(self):
        plan, sources = fixture()
        sources[1]['url'] = 'https://www.alpha.example/second'
        with self.assertRaises(w.Hold):
            w.validate_plan(plan, sources, 20)

    def test_unsupported_scene_rejected(self):
        plan, sources = fixture()
        plan['scenes'][0]['claim_ids'] = ['invented']
        with self.assertRaises(w.Hold):
            w.validate_plan(plan, sources, 20)

    def test_duplicate_scene_rejected(self):
        plan, sources = fixture()
        plan['scenes'][1]['id'] = plan['scenes'][0]['id']
        with self.assertRaises(w.Hold):
            w.validate_plan(plan, sources, 20)

    def test_wrong_script_length_rejected(self):
        plan, sources = fixture()
        with self.assertRaises(w.Hold):
            w.validate_plan(plan, sources, 70)

    def test_duplicate_titles(self):
        self.assertTrue(w.duplicate('How the hidden game mechanic really works!', ['How the hidden game mechanic really works']))
        self.assertFalse(w.duplicate('A comet passing Jupiter', ['Underwater diving safety']))

    def test_private_urls_blocked(self):
        for url in ('file:///etc/passwd', 'http://example.com', 'https://user:pass@example.com',
                    'https://127.0.0.1/', 'https://[::1]/'):
            with self.subTest(url=url), self.assertRaises(w.Hold):
                w.public_url(url)

    def test_path_traversal_blocked(self):
        with self.assertRaises(w.Hold):
            w.local_file('../../../../etc/passwd')

    def test_budget_persists_and_caps(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(w, 'STATE', Path(temp)), patch.dict(os.environ, {'MAX_AI_CALLS': '2'}):
            state = {'schema_version': 3, 'jobs': {}}
            budget = w.Budget(state)
            self.assertTrue(budget.take('ai'))
            self.assertTrue(budget.take('ai'))
            self.assertFalse(budget.take('ai'))
            self.assertEqual(w.load(Path(temp) / 'queue.json', {})['budget']['ai'], 2)

    def test_budget_resets_at_pacific_midnight_not_utc(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(w, 'STATE', Path(temp)):
            state = {'schema_version': 3, 'jobs': {}, 'budget': {'day': '2026-11-16', 'ai': 96}}
            # UTC Nov 17 07:30 is still Nov 16 at 11:30 p.m. in Los Angeles.
            with patch.object(w, 'datetime') as clock:
                clock.now.side_effect = lambda tz: datetime(2026, 11, 17, 7, 30, tzinfo=timezone.utc).astimezone(tz)
                before = w.Budget(state)
                self.assertEqual(before.counts['day'], '2026-11-16')
                self.assertEqual(before.counts['ai'], 96)
                # 08:30 UTC is 12:30 a.m. Pacific: new daily allowance.
                clock.now.side_effect = lambda tz: datetime(2026, 11, 17, 8, 30, tzinfo=timezone.utc).astimezone(tz)
                after = w.Budget(state)
                self.assertEqual(after.counts['day'], '2026-11-17')
                self.assertEqual(after.counts['reset_timezone'], 'America/Los_Angeles')
                self.assertEqual(after.counts.get('ai', 0), 0)

    def test_stalled_rotation_moves_to_next_available_category(self):
        state = {'jobs': {
            'news': {'id': 'news', 'title': 'Fresh report', 'category': 'world_news', 'status': 'QUEUED'},
            'clip': {'id': 'clip', 'title': 'Science discovery', 'category': 'science', 'status': 'QUEUED'}},
            'content_cycle_index': 0, 'content_batch': {'category': 'world_news', 'completed': 0,
            'story_keys': [], 'media_hashes': [], 'source_urls': []}}
        batch = w.current_batch(state, excluded={'world_news'})
        self.assertEqual(batch['category'], 'science')

    def test_other_topics_remain_in_rotation(self):
        self.assertNotIn('clipper', w.CONTENT_CYCLE)
        self.assertIn('science', w.CONTENT_CYCLE)
        self.assertNotIn('true_events', w.CONTENT_CYCLE)
        self.assertNotIn('gaming', w.CONTENT_CYCLE)
        self.assertEqual(w.CONTENT_CYCLE.count('world_news'), 1)
        self.assertEqual(len(w.CONTENT_CYCLE), 8)
        self.assertIn('president', w.CONTENT_CYCLE)
        self.assertEqual(w.BATCH_SIZE, 3)

    def test_migrate_legacy_utc_exhaustion_after_zero_attempts(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(w, 'STATE', Path(temp)):
            state = {'schema_version': 3, 'jobs': {}, 'budget': {
                'day': '2026-11-17', 'ai': 96, 'youtube': 18, 'pixabay': 18},
                'last_run': {'attempted': 0}}
            with patch.object(w, 'datetime') as clock:
                clock.now.side_effect = lambda tz: datetime(
                    2026, 11, 17, 9, 2, tzinfo=timezone.utc).astimezone(tz)
                fresh = w.Budget(state)
                self.assertTrue(fresh.day_reset)
                self.assertEqual(fresh.counts.get('ai', 0), 0)
                self.assertEqual(fresh.counts['day'], '2026-11-17')
                self.assertEqual(fresh.counts['reset_timezone'], 'America/Los_Angeles')
                fresh.take('ai')
                subsequent = w.Budget(state)
                self.assertFalse(subsequent.day_reset)
                self.assertEqual(subsequent.counts['ai'], 1)

    def test_legacy_nonempty_run_preserves_counts_until_reset(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(w, 'STATE', Path(temp)):
            state = {'schema_version': 3, 'jobs': {}, 'budget': {
                'day': '2026-11-17', 'ai': 6},
                'last_run': {'attempted': 2}}
            with patch.object(w, 'datetime') as clock:
                clock.now.side_effect = lambda tz: datetime(
                    2026, 11, 17, 9, 2, tzinfo=timezone.utc).astimezone(tz)
                budget = w.Budget(state)
            self.assertFalse(budget.day_reset)
            self.assertEqual(budget.counts['ai'], 6)

    def test_ai_disabled_without_free_confirmation(self):
        with patch.dict(os.environ, {'FREE_TIER_CONFIRMED': '0'}):
            with self.assertRaises(w.Hold):
                w.ai('test', None)

    def test_exact_footage_cannot_use_stock(self):
        plan, _ = fixture()
        with self.assertRaises(w.Hold):
            w.select_asset(plan['scenes'][0], {}, Path('.'), None)

    def test_changed_asset_rejected(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(w, 'ROOT', Path(temp)):
            (Path(temp) / 'asset.mp4').write_bytes(b'changed')
            entry = {'assets': {'s01': {'path': 'asset.mp4', 'rights_confirmed': True,
                                      'matches_scene': True, 'rights_note': 'Owned', 'sha256': 'wrong'}}}
            with self.assertRaises(w.Hold):
                w.select_asset({'id': 's01'}, entry, Path(temp), None)

    def test_caption_escaping_and_complete_tail(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'captions.ass'
            w.captions('First {danger} \\ then the last words remain visible.', 5.25, path)
            rows = [x for x in path.read_text().splitlines() if x.startswith('Dialogue')]
            self.assertIn('0:00:05.25', rows[-1])
            joined = '\n'.join(rows)
            gold = r'{\c&H00D7FF&}'
            white = r'{\c&HFFFFFF&}'
            self.assertEqual(joined.count(gold), len(rows))
            self.assertEqual(joined.count(white), len(rows))
            clean = joined.replace(gold, '').replace(white, '')
            self.assertNotIn('{', clean)
            self.assertNotIn('}', clean)
            self.assertNotIn('\\', clean)
            self.assertIn('visible.', rows[-1])

    def test_atomic_state_and_corruption(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'queue.json'
            w.atomic_json(path, {'jobs': []})
            self.assertEqual(w.load(path, None), {'jobs': []})
            path.write_text('{broken')
            with self.assertRaises(json.JSONDecodeError):
                w.load(path, {})


if __name__ == '__main__':
    unittest.main()
