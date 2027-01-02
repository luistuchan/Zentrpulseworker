import copy
import tempfile
import time
from datetime import date
from pathlib import Path
import public_media
import unittest
from unittest.mock import patch
import press_story as p
import publisher_press
from test_worker import w

class StagedPressStoryTests(unittest.TestCase):
    def setUp(self):
        self.r=next(r for r in p.catalog() if p.staged(r))

    def test_only_exact_video_only_mov_eligible(self):
        self.assertTrue(p.eligible(self.r))
        self.assertEqual(w.local_fallback_rejection_reason(self.r),None)
        self.assertEqual(w.local_editorial_category('',self.r),'culture')
        for changes in ({'source_url':'https://example.com/a.mov'},{'has_audio':True},{'curated_category':'movies'},{'source_metadata_sha256':'0'*64}):
            self.assertEqual(w.local_fallback_rejection_reason({**self.r,**changes}),'unverified_press_story')
        other=copy.deepcopy(self.r)
        other['assets'][0]['ranges'][0]['start']+=1
        self.assertFalse(p.eligible(other))

    def test_exact_metadata_and_rights_rechecked(self):
        r=self.r
        def get(url,**kw): return b'',url,'text/html'
        item={'direct_asset_url':r['source_url'],'title':r['publisher_asset_title'],'publisher_item_date':r['publisher_item_date']}
        with patch.object(w,'http',side_effect=get),patch.object(publisher_press,'times_square',return_value=[item]):
            self.assertEqual(p.confirm(r,w),r)
        with patch.object(w,'http',side_effect=get),patch.object(publisher_press,'times_square',return_value=[{**item,'publisher_item_date':'2026-12-28'}]):
            with self.assertRaises(w.Hold):p.confirm(r,w)

    def test_staged_source_enters_bounded_worker_route(self):
        r=self.r
        item={'direct_asset_url':r['source_url'],'title':r['publisher_asset_title'],'publisher_item_date':r['publisher_item_date']}
        s={'jobs':{},'last_run':{'attempted_ids':[],'completed_ids':[],'completed':0}}
        age=public_media.date_age
        with tempfile.TemporaryDirectory() as tmp, patch.object(w,'STATE',Path(tmp)), \
             patch.object(public_media,'date_age',side_effect=lambda value, today=None:age(value,today=today or date(2026,12,28))), \
             patch.object(p,'catalog',return_value=[r]), patch.object(w,'http',side_effect=lambda url,**kw:(b'',url,'text/html')), \
             patch.object(publisher_press,'times_square',return_value=[item]), \
             patch.object(public_media,'verified_dvids_candidates',return_value=iter([])), \
             patch.object(public_media,'discover',return_value=iter([])) as discover, \
             patch.object(p,'render',side_effect=w.Hold('Fixture prevents draft delivery')) as render:
            w.produce_local_fallback(s,30,time.monotonic()+30,api=w,max_attempts=1)
        render.assert_called_once()
        discover.assert_not_called()
        self.assertEqual(len(s['last_run']['attempted_ids']),1)
        self.assertEqual(next(iter(s['jobs'].values()))['media']['source_url'],r['source_url'])

    def test_delivery_requires_every_exact_range_proof_and_no_audio(self):
        r=self.r; proofs={}
        for a in r['assets']:
            proofs[a['id']]={'source_total_bytes':r['source_total_bytes'],'source_etag':r['source_etag'],'source_metadata_sha256':r['source_metadata_sha256'],
                            'source_start':a['absolute_start'],'source_end':a['absolute_end'],'video_sample_byte_ranges':a['ranges'],
                            'audio_bytes_fetched':False,'video_only':True,'output_duration_seconds':a['duration_seconds'],'output_sha256':'a'*64}
            self.assertTrue(p.staged_proof_valid(r,a,proofs[a['id']]))
        q={'scene_seconds':[3.8,4.3,4.4,3.6],'scene_narration_seconds':[3.4,4.0,4.0,3.2],'scene_initial_narration_seconds':[3.4,4.0,4.0,3.2],'scene_source_seconds':[a['duration_seconds'] for a in r['assets']],'scene_narration_choices':['default']*len(r['scenes']),'scene_timing_policy':'natural-source-span-v2','scene_framing':[{'foreground_height_fraction':.5}]*4,'source_pixel_differences':[30]*3,'source_motion':{s['id']:[12,12] for s in r['scenes']},'decode':'passed','audio':True,'dimensions':[1080,1920],'duration_seconds':16.1,'assets':r['assets'],'exact_source_footage':True,'opening_title':r['opening_title'],'context_label':r['context_label'],'video_only_source_proofs':proofs}
        review={'editorial_gate_version':w.EDITORIAL_GATE_VERSION,'source_media_sha256':r['source_sha256'],'source_recipe_sha256':p.action_story.recipe_hash(r),'editorial_category':'culture','plan':{'title':r['title'],'description':r['description'],'scenes':r['scenes']},'quality':q,'editorial_review':{'facts':r['facts'],'status':'passed'},'soundtrack':{'mode':'none','embedded':False},'attribution':{'creator':r['creator'],'url':r['attribution_url'],'license':r['license'],'license_url':r['license_url']}}
        self.assertTrue(p.verify_delivery_manifest(review,w))
        for changes in ({'audio_bytes_fetched':True},{'video_sample_byte_ranges':[]},{'source_metadata_sha256':'b'*64}):
            bad=copy.deepcopy(review);bad['quality']['video_only_source_proofs']['seven'].update(changes)
            self.assertFalse(p.verify_delivery_manifest(bad,w))
