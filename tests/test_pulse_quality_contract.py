import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from test_worker import w


class PulseQualityContractTests(unittest.TestCase):
    def test_creator_story_requires_its_real_subject(self):
        scene = {'id': 's01', 'requires_exact_footage': False}
        entry = {'category': 'creators', 'assets': {}}
        with self.assertRaisesRegex(w.Hold, 'actual subject footage'):
            w.require_primary_footage({'scenes': [scene]}, entry)
        scene['requires_exact_footage'] = True
        with self.assertRaises(w.Hold):
            w.require_primary_footage({'scenes': [scene]}, entry)
        entry['assets']['s01'] = {'path': 'verified.mp4'}
        w.require_primary_footage({'scenes': [scene]}, entry)

    def test_long_narration_rejected_before_stock_selection(self):
        with tempfile.TemporaryDirectory() as folder:
            async def synth(text, path, voice):
                self.assertEqual(voice, w.DEFAULT_NARRATOR_VOICE)
                path.write_bytes(b'audio')
            with patch.object(w, 'speech', side_effect=synth), patch.object(w, 'duration', return_value=6.7), patch.dict(os.environ, {'ZENTR_VISUAL_QUALITY_GATE': '1'}):
                with self.assertRaisesRegex(w.Hold, 'shorten the scene before footage review'):
                    w.narration({'id': 's01', 'narration': 'Spoken example'}, Path(folder), {})

    def test_silent_beat_and_voice_contract(self):
        self.assertLessEqual(w.VISUAL_ONLY_SECONDS, 2)
        self.assertEqual(w.DEFAULT_NARRATOR_VOICE, 'en-US-AndrewNeural')

    def test_framing_expands_only_with_context_or_stable_speaker(self):
        source = {'width': 1920, 'height': 1080}
        _, stock = w.adaptive_framing(source, illustrative=True)
        _, speaker = w.adaptive_framing(source, subject_focus=True)
        _, uncertain = w.adaptive_framing(source, conservative=True, subject_focus=True)
        self.assertGreaterEqual(stock['foreground_height_fraction'], .50)
        self.assertGreaterEqual(speaker['foreground_height_fraction'], .65)
        self.assertGreaterEqual(stock['visible_source_fraction'], .62)
        self.assertEqual(uncertain['visible_source_fraction'], 1.)

    def test_preflight_does_not_spend_attempts_on_missing_primary_footage(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            state = {'jobs': {'movie': {'id': 'movie', 'title': 'Film interview', 'category': 'movies',
                                      'content_type': 'explainer', 'status': 'QUEUED'}},
                     'content_cycle_index': w.CONTENT_CYCLE.index('movies')}
            with patch.object(w, 'STATE', root), patch.object(w, 'WORK', root), patch.object(w, 'process') as process:
                w.produce_batch(state, w.Budget(state), 30)
                process.assert_not_called()
                self.assertEqual(state['jobs']['movie']['status'], 'SOURCE_PENDING')
                self.assertEqual(state['last_run']['attempted_ids'], [])
                self.assertEqual(state['last_run']['missing_primary_footage'], 1)
                state['jobs']['movie']['assets'] = {'s01': {'path': 'fixture.mp4'}}
                process.side_effect = w.Hold('Fixture asset still needs verification')
                w.produce_batch(state, w.Budget(state), 30)
                process.assert_called_once()
                self.assertEqual(state['last_run']['attempted_ids'], ['movie'])
