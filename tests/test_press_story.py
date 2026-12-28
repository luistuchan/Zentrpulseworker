import copy
import unittest
from unittest.mock import patch
from datetime import date
import tempfile
import time
from pathlib import Path
import press_story as p
import public_media
from test_worker import w

class PressStoryTests(unittest.TestCase):
    def setUp(self):
        self.r=p.catalog()[0]
    def test_exact_asset_rights_and_category(self):
        self.assertTrue(p.eligible(self.r))
        self.assertEqual(w.local_editorial_category('',self.r),'culture')
        self.assertTrue(public_media.fresh_source(self.r,today=date(2026,12,27)))
        self.assertFalse(public_media.fresh_source(self.r,today=date(2027,4,1)))
        for key,val in [('title','Different film'),('curated_category','movies'),('source_sha256','0'*64),('recorded_on','2026-12-27')]:
            self.assertFalse(p.eligible({**self.r,key:val}))
        wrong=copy.deepcopy(self.r);wrong['assets'][2]['url']='https://evil.example/b-roll/movie.mp4'
        self.assertFalse(p.eligible(wrong))

    def test_confirm_exact_publisher_rights_and_assets(self):
        e=self.r['rights_evidence']
        md='\n'.join([e['metadata_title'],e['publisher'],e['release'],e['policy'],e['broll_heading']]+['- '+a['asset_title']+' (1920): '+a['url'] for a in self.r['assets']])
        page=e['policy']+' the game’s own sound, no music bed. '+e['recording_statement']
        def handler(url,**_):return (md.encode() if url.endswith('.md') else page.encode(),url,'text/plain')
        with patch.object(w,'http',side_effect=handler):
            self.assertEqual(p.confirm(self.r,w),self.r)
            md=md.replace(self.r['assets'][0]['url'],'https://evil.example/a.mp4')
            with self.assertRaises(w.Hold):p.confirm(self.r,w)
            md=md.replace('https://evil.example/a.mp4',self.r['assets'][0]['url']).replace(e['policy'],'No editing allowed')
            with self.assertRaises(w.Hold):p.confirm(self.r,w)

    def test_verified_publisher_enters_production_once_and_uses_shared_attempt(self):
        # Real catalog, real confirmation logic; the successful publisher HTTP
        # response is deterministic input, never a network dependency.
        e=self.r['rights_evidence']
        md='\n'.join([e['metadata_title'],e['publisher'],e['release'],e['policy'],e['broll_heading']]+['- '+a['asset_title']+' (1920): '+a['url'] for a in self.r['assets']])
        page=e['policy']+' the game’s own sound, no music bed. '+e['recording_statement']
        def handler(url, **_):
            self.assertIn(url,(self.r['metadata_url'],self.r['attribution_url']))
            return (md.encode() if url.endswith('.md') else page.encode(),url,'text/plain')
        # Fix only the date reference for this historical fixture; execute the
        # production freshness rules, rather than replacing them with True.
        age = public_media.date_age
        def dated(value, *, today=None):
            return age(value,today=today or date(2026,12,27))
        s={'jobs':{},'last_run':{'attempted_ids':[],'completed_ids':[],'completed':0}}
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(w,'STATE',Path(tmp)), \
                patch.object(public_media,'date_age',side_effect=dated), \
                patch.object(w,'http',side_effect=handler) as http, \
                patch.object(public_media,'verified_dvids_candidates',return_value=iter([])), \
                patch.object(public_media,'discover',return_value=iter([])) as search, \
                patch.object(p,'render',side_effect=w.Hold('Fixture keeps video undelivered')) as render:
            w.produce_local_fallback(s,30,time.monotonic()+60,api=w,max_attempts=1)
            self.assertEqual(http.call_count,2)
            render.assert_called_once()
            search.assert_not_called()
            self.assertEqual(len(s['last_run']['attempted_ids']),1)
            self.assertEqual(s['last_run']['completed_ids'],[])
            job=s['jobs'][s['last_run']['attempted_ids'][0]]
            self.assertEqual(job['content_type'],p.CONTENT_TYPE)
            self.assertEqual(job['media']['source_url'],self.r['source_url'])
            self.assertEqual(job['status'],'HOLD')
            self.assertEqual(job['attempts'],1)
            self.assertEqual(s['last_run']['local_fallback_diagnostics']['catalog_verification'][0]['result'],'verified')

    def test_malformed_source_response_is_held_not_crashed(self):
        with patch.object(w,'http',return_value=()):
            with self.assertRaisesRegex(w.Hold,'Malformed publisher response'):
                p.confirm(self.r,w)

    def test_delivery_bound_to_exact_assets_and_editorial_proof(self):
        r=self.r; q={'scene_seconds':[4]*5,'scene_narration_seconds':[3.8]*5,'scene_initial_narration_seconds':[3.8]*5,'scene_source_seconds':[a['duration_seconds'] for a in r['assets']],'scene_narration_choices':['default']*len(r['scenes']),'scene_timing_policy':'natural-source-span-v2','scene_framing':[{'foreground_height_fraction':.5}]*5,'source_pixel_differences':[22]*4,'source_motion':{s['id']:[12,12] for s in r['scenes']},'decode':'passed','audio':True,'dimensions':[1080,1920],'duration_seconds':20,'assets':r['assets'],'exact_source_footage':True,'opening_title':r['opening_title'],'context_label':r['context_label']}
        review={'editorial_gate_version':w.EDITORIAL_GATE_VERSION,'source_media_sha256':r['source_sha256'],'source_recipe_sha256':p.action_story.recipe_hash(r),'editorial_category':'culture','plan':{'title':r['title'],'description':r['description'],'scenes':r['scenes']},'quality':q,'editorial_review':{'facts':r['facts'],'status':'passed'},'soundtrack':{'mode':'none','embedded':False},'attribution':{'creator':r['creator'],'url':r['attribution_url'],'license':r['license'],'license_url':r['license_url']}}
        self.assertTrue(p.verify_delivery_manifest(review,w))
        for key,val in [('source_pixel_differences',[0]*4),('assets',[]),('context_label','real store'),('source_motion',{})]:
            changed=copy.deepcopy(review); changed['quality'][key]=val
            self.assertFalse(p.verify_delivery_manifest(changed,w))
        changed=copy.deepcopy(review);changed['soundtrack']['embedded']=True
        self.assertFalse(p.verify_delivery_manifest(changed,w))
