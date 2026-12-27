import copy
from datetime import datetime,timezone
import unittest
from unittest.mock import patch
import action_story as a
import public_media as p
from test_worker import w

class SilentFilmTests(unittest.TestCase):
    def setUp(self):
        self.record=copy.deepcopy(next(r for r in p.dvids_catalog() if r.get('provider')==p.COMMONS_SILENT_FILM_PROVIDER))
        self.record['rights_checked_on']=datetime.now(timezone.utc).date().isoformat()
        patcher=patch.object(p,'dvids_catalog',return_value=[self.record]);patcher.start();self.addCleanup(patcher.stop)

    def test_exact_vetted_silent_film_and_movies_category(self):
        self.assertTrue(p.verified_commons_film(self.record))
        self.assertTrue(w.local_fallback_eligible(self.record))
        self.assertEqual(w.local_editorial_category('',self.record),'movies')
        self.assertEqual(a.validate_recipe(self.record,w),self.record)
        for field,value in [('source_url','https://example.com/fake.webm'),('has_audio',True),('recorded_on','1952')]:
            bad={**self.record,field:value}
            with patch.object(p,'dvids_catalog',return_value=[bad]):
                self.assertFalse(p.verified_commons_film(bad))

    def test_silent_visuals_are_bounded_and_interleaved(self):
        bad=copy.deepcopy(self.record)
        bad['scenes'][2]['end']=bad['scenes'][2]['start']+5.6
        with patch.object(p,'dvids_catalog',return_value=[bad]):
            with self.assertRaises(w.Hold):a.validate_recipe(bad,w)
        bad=copy.deepcopy(self.record);bad['scenes'][3]['audio_mode']='silent_visual';bad['scenes'][3]['narration']=''
        with patch.object(p,'dvids_catalog',return_value=[bad]):
            with self.assertRaises(w.Hold):a.validate_recipe(bad,w)

    def test_exact_zero_audio_never_sent_through_loudness_gain(self):
        self.assertEqual(a.scene_audio_filter('silent_visual'),'anull')
        self.assertIn('loudnorm',a.scene_audio_filter('narration'))
        self.assertIn('loudnorm',a.scene_audio_filter('original'))
        self.assertEqual(w.scene_audio_filter({'narration':' '}),'anull')
        self.assertIn('loudnorm',w.scene_audio_filter({'narration':'Spoken sentence.'}))
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            audio=Path(d)/'quiet.m4a'
            w.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','anullsrc=r=48000:cl=mono',
                   '-t','0.5','-af',a.scene_audio_filter('silent_visual'),'-c:a','aac',str(audio)])
            w.run(['ffmpeg','-v','error','-xerror','-i',str(audio),'-f','null','-'])

    def test_exact_film_provenance_rechecked(self):
        r=self.record
        body=(r['source_url']+' '+r['parent_source'].replace(' ','_')+' 1920 PD-US-expired public domain').encode()
        with patch.object(w,'http',return_value=(body,r['attribution_url'],'text/html')):
            self.assertTrue(p.reverify_commons_film(r,w))
        with patch.object(w,'http',return_value=(b'copyright unknown',r['attribution_url'],'text/html')):
            self.assertFalse(p.reverify_commons_film(r,w))
