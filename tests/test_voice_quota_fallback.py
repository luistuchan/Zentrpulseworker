import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, Mock
from test_puck_narrator import response, wav_fixture
from test_worker import w

class QuotaFallback(unittest.TestCase):
    def test_mid_draft_restarts_entire_narration_and_isolates_cache(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(w,'STATE',Path(tmp)), patch.dict(os.environ,{'GEMINI_API_KEY':'x','GEMINI_TTS_API_KEY':'','FREE_TIER_CONFIRMED':'1'}), patch.object(w,'json_http', side_effect=[response(),w.Wait('Service HTTP 429; no paid fallback attempted')]) as request:
            root=Path(tmp); budget=w.Budget({}); scenes=[{'id':'one','narration':'Exact first sentence.'},{'id':'two','narration':'Exact second sentence.'}]; attempts=[]
            async def edge(text,path,b):
                self.assertTrue(b.take('edge_tts'));path.write_bytes(wav_fixture())
            def draft():
                attempts.append(w.narrator_settings()['voice'])
                paths=[w.narration(scene,root,{},budget)[0] for scene in scenes]
                return paths,w.narrator_settings()
            with patch.object(w,'edge_speech',side_effect=edge):
                paths,metadata=w.with_consistent_narrator(draft)
                self.assertEqual(attempts,['Puck',w.EDGE_NARRATOR])
                self.assertTrue(all('-edge' in p.name for p in paths))
                self.assertEqual(metadata['voice'],w.EDGE_NARRATOR)
                self.assertEqual(w.narrator_settings()['voice'],'Puck')
                self.assertEqual(request.call_count,2)
                self.assertEqual(budget.counts['edge_tts'],2)
                w.with_consistent_narrator(draft)
                self.assertEqual(request.call_count,2)
                self.assertEqual(budget.counts['edge_tts'],2)
                meta=json.loads((root/'one-edge.audio.json').read_text())
                self.assertEqual(meta['narrator']['provider'],'Microsoft Edge TTS')
                self.assertEqual(meta['protected_sha256'],w.digest(paths[0]))
                paths[0].write_bytes(b'corrupt')
                w.with_consistent_narrator(draft)
                self.assertEqual(w.digest(paths[0]),meta['protected_sha256'])
    def test_nonquota_and_guard_dont_fallback(self):
        for env,err in [({'FREE_TIER_CONFIRMED':'0','GEMINI_API_KEY':'x'},w.Wait('HTTP 429')),({'FREE_TIER_CONFIRMED':'1','GEMINI_API_KEY':''},w.Wait('HTTP 429')),({'FREE_TIER_CONFIRMED':'1','GEMINI_API_KEY':'x'},w.Wait('HTTP 503'))]:
            with tempfile.TemporaryDirectory() as tmp, patch.object(w,'STATE',Path(tmp)), patch.dict(os.environ,{'GEMINI_TTS_API_KEY':'',**env}),patch.object(w,'json_http',side_effect=err),patch.object(w,'edge_speech') as edge:
                b=w.Budget({})
                with self.assertRaises(w.Hold): w.with_consistent_narrator(lambda: asyncio.run(w.speech('Words',Path(tmp)/'x.wav',w.narrator_settings()['voice'],b)))
                edge.assert_not_called()
    def test_adapter_exact_parameters_and_tls_diagnostics(self):
        class ClientConnectorCertificateError(Exception):
            errno=1
        async def fail(path):raise ClientConnectorCertificateError('sensitive transport detail')
        communicate=Mock(return_value=SimpleNamespace(save=fail))
        with tempfile.TemporaryDirectory() as tmp,patch.object(w,'STATE',Path(tmp)),patch.dict(os.environ,{'GEMINI_API_KEY':'x','FREE_TIER_CONFIRMED':'1'}),patch.object(w,'json_http',side_effect=w.Wait('HTTP 429')),patch.dict(sys.modules,{'edge_tts':SimpleNamespace(Communicate=communicate)}):
            b=w.Budget({})
            with self.assertRaisesRegex(w.Wait,'TLS certificate verification failed') as held:
                w.with_consistent_narrator(lambda: asyncio.run(w.speech('Exact words',Path(tmp)/'x.wav',w.narrator_settings()['voice'],b)))
            communicate.assert_called_once_with('Exact words',w.EDGE_NARRATOR,rate='+0%',pitch='+0Hz',max_retries=0)
            self.assertNotIn('sensitive transport detail',str(held.exception))
            self.assertIn('provider_stream: ClientConnectorCertificateError; errno=1',str(held.exception))
            self.assertEqual(b.counts['edge_tts'],1)
    def test_hard_edge_cap(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(w,'STATE',Path(tmp)),patch.dict(os.environ,{'MAX_EDGE_TTS_CALLS':'999','MAX_EDGE_TTS_CALLS_PER_RUN':'999'}):
            b=w.Budget({})
            self.assertTrue(all(b.take('edge_tts') for _ in range(10)))
            self.assertFalse(b.take('edge_tts'))
            b2=w.Budget(b.state)
            self.assertTrue(all(b2.take('edge_tts') for _ in range(10)))
            self.assertFalse(w.Budget(b.state).take('edge_tts'))
