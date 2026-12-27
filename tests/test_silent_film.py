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
        self.assertFalse(w.local_fallback_eligible(self.record))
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


class LibraryArchivePerformanceTests(unittest.TestCase):
    def setUp(self):
        self.record=copy.deepcopy(next(r for r in p.dvids_catalog() if r.get('provider')==p.LOC_SILENT_FILM_PROVIDER))
        self.record['rights_checked_on']=datetime.now(timezone.utc).date().isoformat()
        patcher=patch.object(p,'dvids_catalog',return_value=[self.record]);patcher.start();self.addCleanup(patcher.stop)

    def test_exact_archive_source_culture_and_checked_fixed_region(self):
        self.assertTrue(p.verified_commons_film(self.record))
        self.assertFalse(w.local_fallback_eligible(self.record))
        self.assertEqual(w.local_editorial_category('',self.record),'culture')
        self.assertEqual(a.validate_recipe(self.record,w),self.record)
        for field,value in [('source_url','https://example.org/fake.mp4'),('parent_source','ntscrm.00000000'),('recorded_on','1952'),('source_audio_exact_zero',False)]:
            bad={**self.record,field:value}
            with patch.object(p,'dvids_catalog',return_value=[bad]):
                self.assertFalse(p.verified_commons_film(bad))
        for field,value in [('fixed_review_roi',[20,20,0,0]),('archive_contrast',2.0)]:
            bad={**self.record,field:value}
            with patch.object(p,'dvids_catalog',return_value=[bad]),self.assertRaises(w.Hold):
                a.validate_recipe(bad,w)

    def test_library_primary_item_verifies_publication_silence_and_file_identity(self):
        r=self.record
        response={'item':{'access_restricted':False,'title':r['archive_title'],'date':r['recorded_on'],
            'genre':['Silent films','Nonfiction films'],'digital_id':['https://hdl.loc.gov/loc.mbrsmi/'+r['parent_source']],
            'notes':['Copyright: registered '+r['copyright_registration']],
            'created_published':['United States : '+r['recorded_on']]},
            'resources':[{'download_restricted':False,'files':[[{'url':r['source_url'],'mimetype':'video/mp4','size':r['size_bytes']}]]}]}
        with patch.object(w,'json_http',return_value=response):
            self.assertTrue(p.reverify_commons_film(r,w))
            # A long catalog of delivered items cannot hide new verified sources.
            already=[{**r,'source_url':f'https://example.org/{i}.mp4'} for i in range(13)]
            with patch.object(p,'dvids_catalog',return_value=already+[r]):
                self.assertEqual(list(p.verified_dvids_candidates(w,excluded_urls={x['source_url'] for x in already})),[r])
            response['resources'][0]['download_restricted']=True
            self.assertFalse(p.reverify_commons_film(r,w))

    def test_actual_silence_not_cancelled_by_downmix(self):
        import numpy as np
        from pathlib import Path
        r={**self.record,'duration_seconds':1.0}
        streams=[{'codec_type':'audio','sample_rate':'16000','channels':2}]
        with patch.object(w,'run',return_value=np.zeros(32000,dtype='<f4').tobytes()):
            self.assertTrue(a.verify_archival_silence(Path('fixture.mp4'),r,streams,w)['exact_zero'])
        not_silent=np.tile([.2,-.2],16000).astype('<f4')
        with patch.object(w,'run',return_value=not_silent.tobytes()),self.assertRaises(w.Hold):
            a.verify_archival_silence(Path('fixture.mp4'),r,streams,w)

    def test_fast_real_action_needs_two_nonidentical_pairs(self):
        # Start/middle/end all happen to share a static frame, while the
        # independent sampled frames catch action at different times.
        times=[.1,.35,.6,.85,1.1,1.35,1.6]
        frames=[bytes([c])*1296 for c in [0,0,40,0,0,40,0]]
        pairs=a.dense_motion_pairs(frames,times)
        self.assertTrue(a.verified_dense_motion(pairs,1.8))
        flash=[bytes([c])*1296 for c in [0,0,40,0,0,0,0]]
        self.assertEqual(a.dense_motion_pairs(flash,times),[])

    def test_loc_transport_failure_uses_attributable_publisher_mirror_only(self):
        from html import escape
        r=self.record
        page=(f'<a href="{r["license_url"]}" rel="license">Public Domain Mark</a>'
              f'<a href="{r["archive_mirror_profile"]}">Library &nbsp; of Congress</a>'
              f'<a title="{r["archive_title"]}" href="{escape(r["archive_mirror_legacy_item"],quote=True)}">Entry for this film</a>'
              f'<h1>{r["archive_title"]}</h1><p>{r["archive_mirror_publication"]} '
              f'{r["archive_mirror_collection"]} {r["archive_mirror_creator"]}</p>').encode()
        with patch.object(w,'json_http',side_effect=w.Wait('Network request failed after bounded retries')),patch.object(w,'http',return_value=(page,r['archive_mirror_url'],'text/html')):
            diagnostics=[]
            self.assertEqual(list(p.verified_dvids_candidates(w,diagnostics=diagnostics)),[r])
            self.assertEqual(diagnostics[0]['verification_path'],'institution-published alternate catalog')
        for corrupted in (page.replace(b'Public Domain Mark',b'All rights reserved'),
                          page.replace(b'/users/loc',b'/users/unknown'),
                          page.replace(b'NUMBER(4005)',b'NUMBER(9999)')):
            with patch.object(w,'json_http',side_effect=w.Wait('Network request failed')),patch.object(w,'http',return_value=(corrupted,r['archive_mirror_url'],'text/html')):
                self.assertFalse(p.reverify_commons_film(r,w))
        with patch.object(w,'json_http',return_value={'item':{'access_restricted':True}}),patch.object(w,'http') as mirror:
            self.assertFalse(p.reverify_commons_film(r,w))
            mirror.assert_not_called()
        with patch.object(w,'json_http',side_effect=w.Hold('Service HTTP 404; no paid fallback attempted')),patch.object(w,'http') as mirror,self.assertRaises(w.Hold):
            p.reverify_commons_film(r,w)
        mirror.assert_not_called()

    def test_catalog_provenance_block_is_visible_in_diagnostics(self):
        with patch.object(w,'json_http',side_effect=w.Wait('Network request failed')),patch.object(w,'http',side_effect=w.Wait('Network request failed')):
            d=[]
            self.assertEqual(list(p.verified_dvids_candidates(w,diagnostics=d)),[])
            self.assertEqual(d[0]['result'],'Wait')
            self.assertEqual(d[0]['title'],self.record['title'])
