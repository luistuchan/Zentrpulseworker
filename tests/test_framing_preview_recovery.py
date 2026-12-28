import tempfile, shutil, unittest
from pathlib import Path
import worker as w

class RealFrameRecoveryTests(unittest.TestCase):
    def test_bounded_source_backdrops_keep_foreground_unchanged(self):
        candidates=list(w.framing_candidates({'width':1600,'height':900},illustrative=True))
        self.assertEqual(len(candidates),4)
        g1,m1=candidates[0]; g2,m2=candidates[1]
        self.assertEqual(m1['background_strategy'],'center_cover_blur')
        self.assertEqual(m2['background_strategy'],'full_source_blur')
        for key in ('visible_source_fraction','foreground_width','foreground_height','foreground_height_fraction','zoom_relative_to_fit'):
            self.assertEqual(m1[key],m2[key])
        self.assertIn('scale=270:480,boxblur=24:3',g2)
        self.assertEqual(len(list(w.framing_candidates({'width':1080,'height':1920}))),1)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg required')
    def test_preview_matches_gate_on_actual_encoded_mattes(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'matte.mp4'
            w.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','testsrc2=s=320x320:r=10:d=2',
                   '-vf','pad=320:568:0:124:black,scale=1080:1920,setsar=1','-c:v','libx264','-threads','2','-preset','ultrafast',str(path)])
            with self.assertRaises(w.FramingHold):w.framing_preview(path,'[0:v]null[framed]',2)
            with self.assertRaises(w.FramingHold):w.framing_quality(path)
            # Remove actual known opposing source bars and use genuine moving pixels.
            recovered=Path(folder)/'real.mp4'
            graph,meta=next(w.framing_candidates({'width':1080,'height':1920},crop=(1080,1080,0,420)))
            self.assertGreaterEqual(w.framing_preview(path,graph,2),3)
            w.run(['ffmpeg','-v','error','-y','-i',str(path),'-filter_complex_threads','2','-filter_complex',graph,'-map','[framed]','-an','-c:v','libx264','-threads','2','-preset','ultrafast',str(recovered)])
            self.assertEqual(w.framing_quality(recovered)['matte_check'],'passed')
