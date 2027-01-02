import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
import safe_overlay as so
from test_worker import w

class SafeOverlayTests(unittest.TestCase):
    def test_rejected_actual_opening_wraps_and_gap_is_safe(self):
        title='SHE LOST HEARING. THEN MADE SOUND VISIBLE.'
        context='VIBRALIZER • OFFICIAL APP DEMO'
        output=so.title_and_context(title,context,'0:00:03.00',preferred=50)
        self.assertIn(r'\N',output)
        self.assertIn(r'\fnDejaVu Sans',output)
        size,lines=so.fit(title,50,4)
        self.assertEqual(' '.join(lines),title)
        self.assertGreaterEqual(size,40)
        self.assertLessEqual(len(lines),2)
        for line in lines:
            self.assertLessEqual(so._units(line)*size+8,so.SAFE_WIDTH)
        self.assertEqual(output.count('Dialogue:'),2)
    def test_unreadable_or_injected_text_fails_closed(self):
        for title in ('','x'*140,'bad{\\pos(0,0)}','line\nbreak'):
            with self.assertRaises(ValueError):
                so.fit(title)
    @unittest.skipUnless(shutil.which('ffmpeg'),'FFmpeg is required for actual pixel verification')
    def test_real_libass_output_keeps_full_headlines_inside_safe_area(self):
        samples=[
           ('SHE LOST HEARING. THEN MADE SOUND VISIBLE.','VIBRALIZER • OFFICIAL APP DEMO'),
           ('TWO FORMER SEAHAWKS. ONE ARMY BOWL.','DEC 2 FLAG FOOTBALL • ACTUAL EVENT FOOTAGE'),
           ('HOW TIMES SQUARE LIFTS THE GIANT 7','DECEMBER 2026 • ACTUAL EVENT FOOTAGE'),
           ('WWWWWWWW WWWWWWWWW WIDE HEADLINE','ORIGINAL FOOTAGE')]
        with tempfile.TemporaryDirectory() as root:
            for index,(title,context) in enumerate(samples):
                with self.subTest(title=title):
                    ass=Path(root)/f'{index}.ass'
                    w.captions('',2,ass)
                    with ass.open('a') as f:
                        f.write(so.title_and_context(title,context,'0:00:02.00'))
                    pixels=subprocess.check_output(['ffmpeg','-v','error','-threads','1','-filter_threads','1',
                        '-f','lavfi','-i','color=c=black:s=1080x1920:r=1','-vf',f'ass={ass},format=gray',
                        '-frames:v','1','-pix_fmt','gray','-f','rawvideo','-'])
                    self.assertEqual(len(pixels),1080*1920)
                    minx,miny,maxx,maxy=1080,1920,-1,-1
                    # Require actual light outline/fill, not the black background.
                    for y in range(1920):
                        row=pixels[y*1080:(y+1)*1080]
                        xs=[x for x,n in enumerate(row) if n>80]
                        if xs:
                            minx=min(minx,xs[0]);maxx=max(maxx,xs[-1]);miny=min(miny,y);maxy=max(maxy,y)
                    self.assertGreater(maxx-minx,300)
                    self.assertGreater(maxy-miny,40)
                    self.assertGreaterEqual(minx,105)
                    self.assertLessEqual(maxx,975)
                    self.assertGreaterEqual(miny,200)
                    self.assertLessEqual(maxy,650)
if __name__=='__main__': unittest.main()
