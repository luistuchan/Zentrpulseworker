import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import clipper
import worker as w


class ASRLanguageTests(unittest.TestCase):
    def transcribe(self, language, probability):
        class Model:
            def __init__(self, *args, **kwargs):
                pass

            def transcribe(self, source, **kwargs):
                if kwargs['language_detection_segments'] != 3 or kwargs['language_detection_threshold'] != .70:
                    raise AssertionError('Must try bounded alternate windows without lowering threshold')
                words = [SimpleNamespace(start=i + .1, end=i + .5, word='word') for i in range(12)]
                return iter([SimpleNamespace(words=words)]), SimpleNamespace(language=language,
                    language_probability=probability)

        entry = {}
        with tempfile.TemporaryDirectory() as tmp, patch.object(w, 'WORK', Path(tmp)), \
                patch.dict(sys.modules, {'faster_whisper': SimpleNamespace(WhisperModel=Model)}):
            if language == 'en' and probability >= .70:
                words, _ = clipper.transcript(entry, Path(tmp)/'source.mp4', Path(tmp), 20, 'hash', w)
                self.assertEqual(len(words), 12)
            else:
                with self.assertRaisesRegex(w.Hold, 'not confidently English'):
                    clipper.transcript(entry, Path(tmp)/'source.mp4', Path(tmp), 20, 'hash', w)
        self.assertEqual(entry['asr_language_check'], {'version': 2, 'language': language,
                                                       'probability': round(probability, 4)})

    def test_confident_english_detected_after_ambiguous_opening(self):
        self.transcribe('en', .8022)

    def test_low_confidence_and_non_english_still_rejected(self):
        self.transcribe('en', .69)
        self.transcribe('cy', .95)
