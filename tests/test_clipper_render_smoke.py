"""End-to-end local clipper render smoke test: no Gemini, credentials or network."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import clipper
import worker


class ClipperRenderSmoke(unittest.TestCase):
    def test_encoded_black_bars_are_detected(self):
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg unavailable")
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "letterboxed.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                            "testsrc2=size=360x360:rate=24", "-vf", "pad=360:640:0:140:black",
                            "-t", "5", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source)],
                           check=True, timeout=60)
            w, h, x, y = clipper.active_picture(source, 0, 5, 360, 640, worker)
            self.assertGreaterEqual(w, 350)
            self.assertTrue(350 <= h <= 370)
            self.assertTrue(130 <= y <= 150)

    def test_real_mp4_with_audio_and_captions(self):
        if not all(shutil.which(x) for x in ("ffmpeg", "ffprobe")):
            self.skipTest("ffmpeg/ffprobe unavailable")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-y",
                "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                "-t", "6", "-c:v", "libx264", "-preset", "ultrafast",
                "-pix_fmt", "yuv420p", "-c:a", "aac", str(source)
            ], check=True, timeout=90)
            words = [{"start": i * .45, "end": i * .45 + .35, "word": word}
                     for i, word in enumerate(
                         "Here is a local clip test with real audio and captions".split())]
            start, end = 0.0, 5.0
            shots = [{"start": 0.0, "end": 5.0, "centers": [],
                      "mode": "portrait_crop", "speaker_track": None}]
            output = root / "output" / "video.mp4"
            quality = clipper.render(source, words, start, end, shots, root, output, worker)
            self.assertTrue(output.is_file())
            self.assertGreater(output.stat().st_size, 10000)
            self.assertEqual(quality["dimensions"], [1080, 1920])
            self.assertTrue(quality["audio"])
            # A wide source with no confident speaker must retain its full scene.
            # 1080 * 360/640 = 607.5 pixels, rounded to an even 608.
            self.assertAlmostEqual(quality["foreground_coverage"], 608 / 1920, places=4)
            scene = quality["scene_framing"][0]
            self.assertEqual(scene["mode"], "adaptive_blurred_fill")
            self.assertEqual(scene["foreground_width"], 1080)
            self.assertEqual(scene["foreground_height"], 608)
            self.assertEqual(scene["zoom_relative_to_fit"], 1.0)
            self.assertEqual(scene["visible_source_fraction"], 1.0)
            self.assertEqual(quality["framing"]["matte_check"], "passed")
            self.assertIn("blurred fill", quality["layout"])
            self.assertEqual(quality["decode"], "passed")


if __name__ == "__main__":
    unittest.main()
