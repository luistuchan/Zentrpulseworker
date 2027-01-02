import asyncio
import base64
import io
import json
import os
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch, Mock

from test_worker import w


def wav_fixture():
    stream = io.BytesIO()
    with wave.open(stream, 'wb') as wav:
        wav.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))
        wav.writeframes(b'\x01\x00' * 24000 * 3)
    return stream.getvalue()


def response():
    return {'steps': [{'type': 'model_output', 'content': [
        {'type': 'text', 'text': 'not narration'},
        {'type': 'audio', 'data': base64.b64encode(wav_fixture()).decode()},
    ]}]}


class PuckNarratorTests(unittest.TestCase):
    def test_exact_audition_schema_and_verbatim_text(self):
        proof = "Look! That's the whole point, isn't it?"
        with tempfile.TemporaryDirectory() as temp, patch.object(w, 'STATE', Path(temp)), \
                patch.dict(os.environ, {'GEMINI_API_KEY':'dummy','FREE_TIER_CONFIRMED':'1'}), \
                patch.object(w, 'json_http', return_value=response()) as request:
            budget = w.Budget({})
            out = Path(temp)/'out.wav'
            asyncio.run(w.speech(proof, out, 'Puck', budget))
            self.assertEqual(out.read_bytes(), wav_fixture())
            request.assert_called_once()
            args, kwargs = request.call_args
            self.assertEqual(args[0], 'https://generativelanguage.googleapis.com/v1beta/interactions')
            self.assertEqual(kwargs['retries'], 0)
            payload = kwargs['payload']
            self.assertEqual(payload['model'], 'gemini-3.8-flash-lite-tts')
            self.assertEqual(payload['generation_config']['speech_config'], [{'voice':'Puck'}])
            content = payload['input'][0]['content'][0]
            self.assertEqual(content['text'], proof)
            self.assertEqual(content['annotations'], [{'type':'speech_metadata','style':w.NARRATOR_SPEECH_STYLE}])
            self.assertEqual(payload['response_format'], {'type':'audio'})
            self.assertEqual(budget.counts['tts'], 1)

    def test_guard_and_no_fallback_or_budget_bypass(self):
        budget = Mock()
        for env, voice, context in [
            ({'GEMINI_API_KEY':'dummy','FREE_TIER_CONFIRMED':'0'}, 'Puck', budget),
            ({'GEMINI_API_KEY':'','FREE_TIER_CONFIRMED':'1'}, 'Puck', budget),
            ({'GEMINI_API_KEY':'dummy','FREE_TIER_CONFIRMED':'1'}, 'en-US-AndrewNeural', budget),
            ({'GEMINI_API_KEY':'dummy','FREE_TIER_CONFIRMED':'1'}, 'Puck', None),
        ]:
            with patch.dict(os.environ, env), patch.object(w, 'json_http') as request:
                with self.assertRaises(w.Hold):
                    asyncio.run(w.speech('Hi', Path('/unused'), voice, context))
                request.assert_not_called()
        budget.take.assert_not_called()

    def test_daily_and_run_caps_persist_and_failed_attempts_count(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(w,'STATE',Path(temp)), \
                patch.dict(os.environ, {'GEMINI_API_KEY':'dummy','FREE_TIER_CONFIRMED':'1',
                                        'MAX_TTS_CALLS':'2','MAX_TTS_CALLS_PER_RUN':'1'}), \
                patch.object(w,'json_http',side_effect=w.Wait('HTTP 429')) as request:
            out = Path(temp)/'out.wav'
            state = {}
            budget = w.Budget(state)
            for _ in range(2):
                with self.assertRaises(w.Wait):
                    asyncio.run(w.speech('Hi',out,'Puck',budget))
            request.assert_called_once()
            persisted = json.loads((Path(temp)/'queue.json').read_text())
            self.assertEqual(persisted['budget']['tts'],1)
            new_budget = w.Budget(persisted)
            with self.assertRaises(w.Wait):
                asyncio.run(w.speech('Hi',out,'Puck',new_budget))
            final_budget = w.Budget(persisted)
            with self.assertRaises(w.Wait):
                asyncio.run(w.speech('Hi',out,'Puck',final_budget))
            self.assertEqual(request.call_count,1)
            self.assertGreater(persisted["budget"]["tts_429_until"],0)
            self.assertFalse(out.exists())

    def test_cache_reuses_valid_puck_and_replaces_legacy_or_tampered(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(w,'STATE',Path(temp)), \
                patch.dict(os.environ, {'GEMINI_API_KEY':'dummy','FREE_TIER_CONFIRMED':'1',
                                        'ZENTR_VISUAL_QUALITY_GATE':'1'}), \
                patch.object(w,'json_http',return_value=response()) as request:
            root = Path(temp)
            (root/'s01.mp3').write_bytes(b'legacy Andrew')
            scene = {'id':'s01','narration':'The payoff.'}
            budget = w.Budget({})
            result, secs = w.narration(scene,root,{},budget)
            self.assertTrue(result.is_file())
            self.assertAlmostEqual(secs,3.22,places=2)
            w.narration(scene,root,{},budget)
            request.assert_called_once()
            report = json.loads((root/'s01.audio.json').read_text())
            self.assertEqual(report['narrator']['voice'],'Puck')
            self.assertEqual(report['narrator']['model'],w.NARRATOR_MODEL)
            (root/'s01.narrator-v4.wav').write_bytes(b'tampered')
            w.narration(scene,root,{},budget)
            self.assertEqual(request.call_count,2)

    def test_supplied_or_silent_audio_does_not_spend_tts(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(w,'ROOT',Path(temp)), \
                patch.object(w,'json_http') as request:
            root=Path(temp)
            (root/'source.wav').write_bytes(wav_fixture())
            budget=Mock()
            w.narration({'id':'s01','narration':'Original source'},root,{'audio':{'s01':'source.wav'}},budget)
            w.narration({'id':'s02','narration':''},root,{},budget)
            self.assertEqual(w.scene_voice_metadata({'id':'s01','narration':'Original source'},
                            {'audio':{'s01':'source.wav'}})['provider'],'user-supplied audio')
            request.assert_not_called()
            budget.take.assert_not_called()
