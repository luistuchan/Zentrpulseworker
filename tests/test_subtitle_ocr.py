import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import clipper
from test_worker import w


def token(text, line=(1, 2, 1, 1), box=(100, 560, 40, 22)):
    return {'arabic': text, 'line': line, 'box': box}


class SubtitleOCRTests(unittest.TestCase):
    def test_non_tsv_output_cannot_pass_as_no_subtitles(self):
        with patch.object(clipper.subprocess, 'run', return_value=SimpleNamespace(stdout=b'plain text')):
            with self.assertRaisesRegex(w.Wait, 'no TSV'):
                clipper.subtitle_ocr_words(Path('fixture.png'), w)

    def run_check(self, detector):
        with tempfile.TemporaryDirectory() as tmp, patch('shutil.which', return_value='tesseract'), \
                patch.object(w, 'run'), patch.object(clipper, 'subtitle_ocr_words', side_effect=detector):
            clipper.check_embedded_subtitles(Path('source.mp4'), 0, 20, Path(tmp), w)

    def test_isolated_clothing_pattern_not_confused_with_subtitle(self):
        samples = iter([token('صحد', box=(769, 560, 52, 19))] + [None]*6)
        def ocr(frame, api, *, psm='11'):
            if frame.name == 'subtitle-check.png':
                found = next(samples)
                return (1280, 720), [found] if found else []
            return (1280, 720), []
        self.run_check(ocr)

    def test_real_multiword_arabic_line_is_rejected(self):
        def ocr(frame, api, *, psm='11'):
            return (1280, 720), [token('هذه'), token('الترجمة', box=(150, 560, 70, 22))]
        with self.assertRaisesRegex(w.Hold, 'embedded non-English subtitles'):
            self.run_check(ocr)

    def test_single_word_confirmed_by_localized_ocr_is_rejected(self):
        def ocr(frame, api, *, psm='11'):
            return (1280, 720), [token('الترجمة')]
        with self.assertRaisesRegex(w.Hold, 'embedded non-English subtitles'):
            self.run_check(ocr)

    def test_bright_lower_caption_detected_even_when_raw_ocr_empty(self):
        def ocr(frame, api, *, psm='11'):
            if frame.name == 'subtitle-bright-text.png':
                self.assertEqual(psm, '6')
                return (1280, 720), [token('هذه'), token('الترجمة')]
            return (1280, 720), []
        with self.assertRaisesRegex(w.Hold, 'embedded non-English subtitles'):
            self.run_check(ocr)
