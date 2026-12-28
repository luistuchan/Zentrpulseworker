import base64
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import wave

from scripts import voice_audition as va


def fixture_wav():
    buf = io.BytesIO()
    with wave.open(buf, "wb") as f:
        f.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        f.writeframes(b"\x01\x00" * 32000)
    return buf.getvalue()


class VoiceAuditionTests(unittest.TestCase):
    def test_gemini_one_request_schema_and_wav(self):
        wav = fixture_wav()
        fixture = {"steps": [{"type": "model_output", "content": [
            {"type": "text", "text": "ignore this"},
            {"type": "audio", "data": base64.b64encode(wav).decode()},
        ]}]}
        with patch.object(va.urllib.request, "urlopen", return_value=io.BytesIO(json.dumps(fixture).encode())) as call:
            result = va.gemini_audio("Puck", "test-secret")
        self.assertEqual(result, wav)
        self.assertEqual(va.validate_wav(result), 4.0)
        call.assert_called_once()
        request = call.call_args.args[0]
        body = json.loads(request.data)
        self.assertEqual(body["model"], va.MODEL)
        self.assertEqual(body["response_format"], {"type": "audio"})
        self.assertEqual(body["generation_config"]["speech_config"], [{"voice": "Puck"}])
        content = body["input"][0]["content"][0]
        self.assertEqual(content["text"], va.TEXT)
        self.assertEqual(content["annotations"][0]["type"], "speech_metadata")
        self.assertNotIn("test-secret", request.full_url)

    def test_error_is_not_retried_and_body_not_leaked(self):
        error = urllib.error.HTTPError(va.URL, 429, "secret info", {}, None)
        with patch.object(va.urllib.request, "urlopen", side_effect=error) as call:
            with self.assertRaises(urllib.error.HTTPError):
                va.gemini_audio("Charon", "test-secret")
            call.assert_called_once()
        self.assertEqual(va.safe_error(error), "HTTP 429")

    def test_missing_guard_skips_gemini(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"FREE_TIER_CONFIRMED": "0", "GEMINI_API_KEY": "test"}, clear=True), patch.object(va, "andrew_audio", return_value=fixture_wav()), patch.object(va, "gemini_audio") as gemini:
            # Async patched coroutine is recognized automatically.
            self.assertEqual(va.run(Path(temp)), 1)
            gemini.assert_not_called()
            self.assertTrue((Path(temp) / "Andrew.wav").exists())
            report = json.loads((Path(temp) / "manifest.json").read_text())
            self.assertEqual([x["status"] for x in report["results"]], ["ok", "skipped", "skipped"])

    def test_partial_success_persists(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"FREE_TIER_CONFIRMED": "1", "GEMINI_API_KEY": "test"}, clear=True), patch.object(va, "andrew_audio", return_value=fixture_wav()), patch.object(va, "gemini_audio", side_effect=[fixture_wav(), ValueError("private")]) as gemini:
            self.assertEqual(va.run(Path(temp)), 1)
            self.assertEqual(gemini.call_count, 2)
            self.assertTrue((Path(temp) / "Andrew.wav").exists())
            self.assertTrue((Path(temp) / "Puck.wav").exists())
            self.assertFalse((Path(temp) / "Charon.wav").exists())
            self.assertNotIn("private", (Path(temp) / "manifest.json").read_text())


if __name__ == "__main__":
    unittest.main()
