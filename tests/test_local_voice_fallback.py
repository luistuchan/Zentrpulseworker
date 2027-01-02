import asyncio
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from test_puck_narrator import wav_fixture
from test_worker import w
import local_voice

class LocalVoiceFallbackTests(unittest.TestCase):
    def test_explicit_local_selection_restarts_whole_candidate_and_preserves_puck(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(w, 'STATE', Path(tmp)), patch.dict(os.environ, {'PULSE_OFFLINE_TTS_VOICE':'am_puck','PULSE_OFFLINE_TTS_MODEL_DIR':tmp,'FREE_TIER_CONFIRMED':'1','GEMINI_API_KEY':'x','GEMINI_TTS_API_KEY':''}), patch.object(w, 'json_http', side_effect=w.Wait('HTTP 429')):
            folder=Path(tmp)
            budget=w.Budget({})
            attempts=[]
            def offline(text, path, voice, b):
                self.assertEqual(voice,'am_puck')
                self.assertTrue(b.take('local_tts'))
                path.write_bytes(wav_fixture())
            def draft():
                attempts.append(w.narrator_settings()['voice'])
                return [w.narration({'id':i,'narration':'Exact spoken words.'},folder,{},budget)[0] for i in ('one','two')]
            with patch.object(w,'offline_speech',side_effect=offline),patch.object(w,'edge_speech') as edge:
                paths=w.with_consistent_narrator(draft)
                self.assertEqual(attempts,['Puck','am_puck'])
                self.assertEqual(w.narrator_settings()['voice'],'Puck')
                self.assertTrue(all('-offline-am_puck' in p.name for p in paths))
                self.assertEqual(budget.counts['local_tts'],2)
                meta=json.loads((folder/'one-offline-am_puck.audio.json').read_text())
                self.assertEqual(meta['narrator']['provider'],'Kokoro offline')
                self.assertEqual(meta['narrator']['model_sha256'],local_voice.MODEL_SHA256)
                self.assertEqual(meta['protected_sha256'],w.digest(paths[0]))
                edge.assert_not_called()
                w.with_consistent_narrator(draft)
                self.assertEqual(budget.counts['local_tts'],2)

    def test_owner_rejected_michael_fails_closed(self):
        with patch.dict(os.environ, {'PULSE_OFFLINE_TTS_VOICE':'am_michael'}):
            def quota(): raise w.NarrationQuota('confirmed quota')
            with patch.object(w,'offline_speech') as local, patch.object(w,'edge_speech') as edge:
                with self.assertRaisesRegex(w.Hold,'Owner rejected Michael'):
                    w.with_consistent_narrator(quota)
                local.assert_not_called()
                edge.assert_not_called()
            self.assertEqual(w.narrator_settings()['voice'],'Puck')

    def test_unknown_voice_or_missing_artifacts_fail_closed(self):
        with patch.dict(os.environ, {'PULSE_OFFLINE_TTS_VOICE':'unknown'}):
            def quota(): raise w.NarrationQuota('confirmed quota')
            with self.assertRaisesRegex(w.Hold,'Unapproved offline narrator'):
                w.with_consistent_narrator(quota)
            self.assertEqual(w.narrator_settings()['voice'],'Puck')
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError,'missing or incorrect size'):
                local_voice.verified_artifacts(Path(tmp))

    def test_model_hash_verification(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(local_voice,'ARTIFACTS',(('test.bin',3,hashlib.sha256(b'abc').hexdigest()),)):
            path=Path(tmp)/'test.bin'
            path.write_bytes(b'xyz')
            with self.assertRaisesRegex(ValueError,'integrity'):
                local_voice.verified_artifacts(Path(tmp))
            path.write_bytes(b'abc')
            self.assertEqual(local_voice.verified_artifacts(Path(tmp)),[path])

    def test_local_attempt_cap(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(w,'STATE',Path(tmp)),patch.dict(os.environ,{'MAX_LOCAL_TTS_CALLS':'999','MAX_LOCAL_TTS_CALLS_PER_RUN':'999'}):
            b=w.Budget({})
            self.assertTrue(all(b.take('local_tts') for _ in range(10)))
            self.assertFalse(b.take('local_tts'))
            self.assertEqual(b.run_counts['local_tts'],10)

if __name__=='__main__': unittest.main()
