import copy
import tempfile
import time
import unittest
from pathlib import Path
from datetime import datetime, timezone
from unittest.mock import patch

import action_story as action
import public_media as p
import clipper
from test_worker import w
from test_local_fallback import state


class VerifiedActionStoryTests(unittest.TestCase):
    def setUp(self):
        self.record=copy.deepcopy(next(x for x in p.dvids_catalog() if x.get('format')=='action_story'))
        self.record['rights_checked_on']=datetime.now(timezone.utc).date().isoformat()
        self.catalog=patch.object(p,'dvids_catalog',return_value=[self.record]);self.catalog.start();self.addCleanup(self.catalog.stop)
        press_catalog = patch('press_story.catalog', return_value=[])
        press_catalog.start()
        self.addCleanup(press_catalog.stop)

    def test_exact_source_and_scene_mapping_only(self):
        self.assertEqual(action.validate_recipe(self.record,w),self.record)
        for edit in ({'source_url':'https://example.org/a.mp4'},{'source_sha256':'f'*64},{'license':'Public domain'}):
            with self.assertRaises(w.Hold): action.validate_recipe({**self.record,**edit},w)
        wrong=copy.deepcopy(self.record);wrong['scenes'][2]['narration']='made-up story'
        with self.assertRaises(w.Hold): action.validate_recipe(wrong,w)

    def test_veto_or_missing_story_arc_is_rejected(self):
        for change in ({'editorial_veto':'review rejected actual edit'},{'story_arc':{}}):
            bad={**self.record,**change}
            with patch.object(p,'dvids_catalog',return_value=[bad]):
                with self.assertRaises(w.Hold): action.validate_recipe(bad,w)

    def test_no_repeated_visuals_or_fake_transitions(self):
        with self.assertRaises(w.Hold):action.variation([b'\x01'*32]*6,w)
        self.assertEqual(len(action.variation([bytes([i*30])*32 for i in range(6)],w)),5)

    def test_delivery_requires_actual_source_recipe_and_verified_visual_quality(self):
        n=len(self.record['scenes'])
        review={'source_recipe_sha256':action.recipe_hash(self.record),'source_media_sha256':self.record['source_sha256'],
                'editorial_gate_version':w.EDITORIAL_GATE_VERSION,'editorial_category':self.record['curated_category'],
                'editorial_review':{'status':'passed','facts':self.record['facts']},
                'plan':{'title':self.record['title'],'description':self.record['description'],'scenes':self.record['scenes']},
                'quality':{'exact_source_footage':True,'decode':'passed','dimensions':[1080,1920],
                           'scene_seconds':[3.2]*n,'scene_framing':[{'foreground_height_fraction':.6}]*n,
                           'source_pixel_differences':[25.]*(n-1),'duration_seconds':3.2*n,
                           'natural_narration_seconds':3.2*n,'duration_window':self.record['duration_window']},
                'attribution':{'nonendorsement_notice':p.DVIDS_DISCLAIMER},'soundtrack':{'embedded':False}}
        self.assertTrue(action.verify_delivery_manifest(review,w))
        for field,value in [('source_recipe_sha256','incorrect'),('source_media_sha256','incorrect'),('editorial_gate_version',0)]:
            self.assertFalse(action.verify_delivery_manifest({**review,field:value},w))
        review['quality']['source_pixel_differences']=[2.]*(n-1)
        self.assertFalse(action.verify_delivery_manifest(review,w))

    def test_action_story_consumes_same_single_bounded_attempt(self):
        s=state()
        with tempfile.TemporaryDirectory() as tmp,patch.object(w,'STATE',Path(tmp)),patch.object(p,'verified_dvids_candidates',return_value=iter([self.record])),patch.object(p,'discover',return_value=iter([])),patch.object(action,'render',side_effect=w.Hold('fixture')) as render,patch.object(clipper,'process') as speech_only:
            w.produce_local_fallback(s,30,time.monotonic()+60,api=w,max_attempts=1)
            self.assertEqual(len(s['last_run']['attempted_ids']),1)
            self.assertEqual(render.call_count,1);speech_only.assert_not_called()
            self.assertEqual(s['last_run']['completed_ids'],[])

    def test_corrected_duration_reopens_only_undelivered_timing_hold_once(self):
        old=copy.deepcopy(self.record);old.pop('duration_window')
        job={'id':'held','category':'local_fallback','content_type':action.CONTENT_TYPE,'status':'HOLD','blocker':action.TIMING_HOLD,'attempts':1,'media':old}
        s={'jobs':{'held':job}}
        self.assertEqual(action.requeue_corrected_timing(s,w),1)
        self.assertEqual(job['status'],'WAITING')
        self.assertTrue(job['editorial_recheck_pending'])
        self.assertEqual(job['media']['duration_window'],[16,30])
        self.assertEqual(job['attempts'],1)
        job.update(status='HOLD',blocker=action.TIMING_HOLD)
        self.assertEqual(action.requeue_corrected_timing(s,w),0)
        wrong=copy.deepcopy(old);wrong['source_sha256']='f'*64
        s={'jobs':{'other':{**job,'media':wrong,'action_timing_reopened':False}}}
        self.assertEqual(action.requeue_corrected_timing(s,w),0)

    def test_mixed_recipe_requires_real_source_audio_and_checked_caption_bounds(self):
        from pathlib import Path
        import json
        records=json.loads((Path(p.__file__).parent/'assets'/'editorial_sources.json').read_text())['sources']
        mixed=copy.deepcopy(next(r for r in records if 'original speech' in r.get('source_audio_verified','')))
        mixed.pop('editorial_veto',None)
        mixed['story_arc']=copy.deepcopy(self.record['story_arc'])
        mixed['rights_checked_on']=datetime.now(timezone.utc).date().isoformat()
        with patch.object(p,'dvids_catalog',return_value=[mixed]):
            self.assertEqual(action.validate_recipe(mixed,w),mixed)
        wrong=copy.deepcopy(mixed);scene=next(s for s in wrong['scenes'] if s.get('audio_mode')=='original');scene['caption_words'][0]['start']=scene['start']-1
        with patch.object(p,'dvids_catalog',return_value=[wrong]):
            with self.assertRaises(w.Hold): action.validate_recipe(wrong,w)
        speechless=copy.deepcopy(mixed);speechless['source_audio_verified']='effectively silent'
        with patch.object(p,'dvids_catalog',return_value=[speechless]):
            with self.assertRaises(w.Hold): action.validate_recipe(speechless,w)

    def test_mixed_delivery_rejects_dubbing_an_original_speech_scene(self):
        import json
        records=json.loads((Path(p.__file__).parent/'assets'/'editorial_sources.json').read_text())['sources']
        record=copy.deepcopy(next(r for r in records if 'original speech' in r.get('source_audio_verified','')))
        record.pop('editorial_veto',None)
        record['story_arc']=copy.deepcopy(self.record['story_arc'])
        record['rights_checked_on']=datetime.now(timezone.utc).date().isoformat()
        modes=[s.get('audio_mode','narration') for s in record['scenes']]
        durations=[s['end']-s['start'] if mode=='original' else 4 for s,mode in zip(record['scenes'],modes)]
        total=sum(durations);n=len(modes)
        review={'source_recipe_sha256':action.recipe_hash(record),'source_media_sha256':record['source_sha256'],
                'editorial_gate_version':w.EDITORIAL_GATE_VERSION,'editorial_category':record['curated_category'],
                'editorial_review':{'status':'passed','facts':record['facts']},
                'plan':{'title':record['title'],'description':record['description'],'scenes':record['scenes']},
                'quality':{'exact_source_footage':True,'decode':'passed','dimensions':[1080,1920],
                           'scene_seconds':durations,'scene_framing':[{'foreground_height_fraction':.6}]*n,
                           'source_pixel_differences':[25.]*(n-1),'duration_seconds':total,
                           'natural_narration_seconds':total,'duration_window':record['duration_window'],
                           'audio_modes':modes,'original_audio_seconds':sum(d for d,m in zip(durations,modes) if m=='original')},
                'attribution':{'nonendorsement_notice':p.DVIDS_DISCLAIMER},'soundtrack':{'embedded':False}}
        with patch.object(p,'dvids_catalog',return_value=[record]):
            self.assertTrue(action.verify_delivery_manifest(review,w))
            review['quality']['audio_modes']=['narration']*n
            self.assertFalse(action.verify_delivery_manifest(review,w))

    def test_reopen_only_exact_reviewed_speech_revision_once(self):
        prior=copy.deepcopy(self.record)
        revised=copy.deepcopy(prior)
        revised['scenes'][1]['narration']='The rescue helicopter lifted the basket away from the water.'
        blocker='Final speech integrity: missing or mismatched words at 3.36s; reject draft rather than deliver'
        revised['speech_revision']={'previous_recipe_sha256':action.recipe_hash(prior),
            'blocker':blocker,'corrected_scene_ids':[prior['scenes'][1]['id']],
            'failed_output_sha256':'a'*64,'reason':'Unambiguous factual wording after reviewed speech mismatch.'}
        job={'id':'speech-held','category':'local_fallback','content_type':action.CONTENT_TYPE,
             'status':'HOLD','blocker':blocker,'attempts':1,'media':prior,
             'action_timing':{'recipe_sha256':action.recipe_hash(prior)}}
        with patch.object(p,'dvids_catalog',return_value=[revised]):
            q={'jobs':{job['id']:job}}
            self.assertEqual(action.requeue_corrected_speech(q,w),1)
            self.assertTrue(job['action_speech_reopened'])
            self.assertTrue(job['editorial_recheck_pending'])
            self.assertEqual(job['status'],'WAITING')
            self.assertEqual(job['attempts'],1)
            self.assertEqual(job['media']['scenes'],revised['scenes'])
            job.update(status='HOLD',blocker=blocker)
            self.assertEqual(action.requeue_corrected_speech(q,w),0)
            # No retry for already delivered, exhausted, unrelated, or
            # hash-mismatched material even if a new recipe exists.
            base={**job,'media':prior,'action_speech_reopened':False}
            for field,value in [('completed_at','2026-12-27'),('video_sha256','delivered'),
                               ('attempts',5),('blocker',action.TIMING_HOLD),
                               ('action_timing',{'recipe_sha256':'bad'})]:
                self.assertEqual(action.requeue_corrected_speech({'jobs':{'bad':{**base,field:value}}},w),0)
        for change in ('facts','range','original'):
            bad=copy.deepcopy(revised)
            if change=='facts':bad['facts']['f1']='invented'
            if change=='range':bad['scenes'][1]['start']+=.25
            if change=='original':bad['scenes'][1]['audio_mode']='original'
            with patch.object(p,'dvids_catalog',return_value=[bad]):
                self.assertEqual(action.requeue_corrected_speech({'jobs':{'bad':{**base}}},w),0)

    def test_speech_repair_uses_existing_bounded_production_route(self):
        prior=copy.deepcopy(self.record);revised=copy.deepcopy(prior)
        revised['scenes'][1]['narration']='The rescue helicopter lifted the basket away from the water.'
        blocker='Final speech integrity: missing or mismatched words at 3.36s; reject draft rather than deliver'
        revised['speech_revision']={'previous_recipe_sha256':action.recipe_hash(prior),
            'blocker':blocker,'corrected_scene_ids':[prior['scenes'][1]['id']],
            'failed_output_sha256':'b'*64,'reason':'Verified actual speech mismatch.'}
        import hashlib
        ident=hashlib.sha256(('local-fallback:'+prior['source_url']).encode()).hexdigest()[:16]
        s=state()
        s['jobs'][ident]={'id':ident,'category':'local_fallback','content_type':action.CONTENT_TYPE,'status':'HOLD',
                         'blocker':blocker,'attempts':1,'media':prior,
                         'action_timing':{'recipe_sha256':action.recipe_hash(prior)}}
        with tempfile.TemporaryDirectory() as tmp,patch.object(w,'STATE',Path(tmp)),patch.object(p,'dvids_catalog',return_value=[revised]),patch.object(p,'verified_dvids_candidates',return_value=iter([])),patch.object(p,'discover',return_value=iter([])),patch.object(action,'render',side_effect=w.Hold('fixture')) as render:
            w.produce_local_fallback(s,30,time.monotonic()+60,api=w,max_attempts=1)
            self.assertEqual(s['last_run']['attempted_ids'],[ident])
            self.assertEqual(s['jobs'][ident]['attempts'],2)
            self.assertEqual(render.call_count,1)
            self.assertEqual(s['jobs'][ident]['media']['scenes'],revised['scenes'])
