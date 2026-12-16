import tempfile
import unittest
from pathlib import Path
import shutil
from test_worker import w

class AdaptiveFramingTests(unittest.TestCase):
    def test_portrait_square_landscape_crop_budget(self):
        for width,height,mode in [(1080,1920,'full_portrait'),(1080,1080,'adaptive_blurred_fill'),
                                   (1920,1080,'adaptive_blurred_fill'),(1080,1440,'adaptive_blurred_fill')]:
            graph, info = w.adaptive_framing({'width':width,'height':height,'sample_aspect_ratio':'1:1'})
            self.assertEqual(info['mode'],mode)
            self.assertLessEqual(info['zoom_relative_to_fit'],1.25)
            self.assertGreaterEqual(info['visible_source_fraction'],.79)
            if mode == 'adaptive_blurred_fill':
                self.assertIn('boxblur',graph)
        _, info = w.adaptive_framing({'width':1920,'height':1080},conservative=True)
        self.assertEqual(info['visible_source_fraction'],1.)

    def test_matte_detection_with_overlay_and_dark_scene(self):
        frame = bytearray([100]*90*160)
        for y in list(range(30))+list(range(130,160)):
            frame[y*90:(y+1)*90] = bytes([0]*90)
        frame[10*90:10*90+5]=bytes([255]*5)
        self.assertIn('top_bottom',w.matte_axes(frame))
        self.assertEqual(w.matte_axes(bytes([0])*(90*160)),[])
        self.assertEqual(w.matte_axes(bytes([100])*(90*160)),[])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg required')
    def test_reject_actual_matted_mp4(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'matte.mp4'
            w.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','testsrc2=s=1080x1080:r=5:d=2',
                   '-vf','pad=1080:1920:0:420:black,setsar=1','-c:v','libx264','-preset','ultrafast',str(path)])
            with self.assertRaises(w.FramingHold):
                w.framing_quality(path)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg required')
    def test_clipper_actual_wide_source_preserves_audio_and_context(self):
        import clipper
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            source=root/'source.mp4'
            w.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','testsrc2=s=320x180:r=30:d=2',
                   '-f','lavfi','-i','sine=frequency=440:duration=2','-c:v','libx264','-c:a','aac','-shortest',str(source)])
            output=root/'out'/'video.mp4'
            shot={'start':0.,'end':2.,'centers':[[0.,160,90,25]],'fallback_focus':None}
            words=[{'word':'Test','start':0.,'end':1.},{'word':'caption','start':1.,'end':2.}]
            with patch.object(clipper,'contextual_broll',return_value={}):
                result=clipper.render(source,words,0.,2.,[shot],root,output,w)
            self.assertTrue(output.is_file())
            self.assertTrue(result['audio'])
            self.assertEqual(result['scene_framing'][0]['mode'],'adaptive_blurred_fill')
            self.assertGreaterEqual(result['scene_framing'][0]['visible_source_fraction'],.79)
            self.assertEqual(result['framing']['matte_check'],'passed')
