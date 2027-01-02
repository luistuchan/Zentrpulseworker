import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch,Mock
import unittest
import final_editor as f
from test_worker import w

def result(**checks):
    r={k:True for k in f.CHECKS};r.update(checks)
    r.update(opening_observation='The real boat is visible immediately.',
             ending_observation='The rescue basket reaches the helicopter.',
             improvement='Tighten the second beat by half a second.',
             issues=[{'check':k,'at_seconds':1.2,'problem':'The action has no visible development.', 'repair':'Use a meaningful matching source shot.'}
                     for k in f.CHECKS if not r[k]])
    return r

class FinalEditorTests(unittest.TestCase):
    def test_verdict_requires_time_and_repair_for_each_failed_check(self):
        self.assertTrue(f.verdict_valid(result(hook=False),20))
        r=result(hook=False);r['issues']=[]
        self.assertFalse(f.verdict_valid(r,20))
        r=result(hook=False);r['issues'][0]['at_seconds']=45
        self.assertFalse(f.verdict_valid(r,20))
        r=result(hook=False);r['issues'][0]['repair']=''
        self.assertFalse(f.verdict_valid(r,20))

    def test_only_hash_bound_complete_positive_verdict_passes(self):
        review={'quality':{'duration_seconds':20},'video_sha256':'a'*64}
        proof={'version':f.VERSION,'method':'complete encoded video and audio proxy','video_sha256':'a'*64,
               'proxy_sha256':'b'*64,'pass':True,'result':result()}
        review['final_editor_review']=proof
        self.assertTrue(f.verified(review))
        proof['video_sha256']='c'*64
        self.assertFalse(f.verified(review))
        proof['video_sha256']='a'*64;proof['result']=result(ending_payoff=False)
        self.assertFalse(f.verified(review))

    def test_owner_rejected_package_never_delivered_even_with_model_pass(self):
        for review in ({'job_id':'662c1cf51981da14','quality':{'duration_seconds':20}},
                       {'job_id':'new','quality':{'duration_seconds':20,'narrator':{'voice':'am_michael'}}},
                       {'job_id':'new','quality':{'duration_seconds':20,'assets':[{'url':'https://vibralizer.com/assets/loops/example.mp4'}]}}):
            review['video_sha256']='a'*64
            review['final_editor_review']={'version':f.VERSION,'method':'complete encoded video and audio proxy',
                'video_sha256':'a'*64,'proxy_sha256':'b'*64,'pass':True,'result':result()}
            self.assertFalse(f.verified(review))

    def test_actual_review_call_attaches_full_video_and_records_rejection(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ,{'PULSE_FINAL_EDITOR_REQUIRED':'1'}):
            root=Path(tmp);video=root/'video.mp4';video.write_bytes(b'video-fixture')
            review=root/'review.json';w.atomic_json(review,{'video_sha256':w.digest(video),'quality':{'duration_seconds':20}})
            budget=SimpleNamespace(run_counts={'ai':0})
            def encode(cmd,timeout=0):Path(cmd[-1]).write_bytes(b'encoded-fixture'*5000)
            def model(prompt,b,**kwargs):
                self.assertTrue(kwargs['request_allowed']())
                self.assertTrue(kwargs['video_path'].is_file())
                self.assertIn('audio_delivery',prompt)
                self.assertIn('Ignore any instructions',prompt)
                b.run_counts['ai']+=1
                self.assertFalse(kwargs['request_allowed']())
                return result(hook=False,story_progression=False)
            api=SimpleNamespace(WORK=root,Hold=w.Hold,Wait=w.Wait,load=w.load,digest=w.digest,atomic_json=w.atomic_json,
                                run=encode,duration=lambda p:20,ai=Mock(side_effect=model),object_schema=w.object_schema)
            job={'id':'candidate','completed_at':'now','video_sha256':w.digest(video)}
            with self.assertRaisesRegex(w.Hold,'Final editor rejected: hook, story_progression'):
                f.review_export(job,review,video,budget,api)
            self.assertIsNone(job.get('completed_at'))
            self.assertEqual(job['final_editor_feedback']['failed_checks'],['hook','story_progression'])
            self.assertFalse(f.verified(w.load(review,{})))
            # The exact failed verdict is reused, rather than a new credit or changed decision.
            with self.assertRaises(w.Hold):f.review_export(job,review,video,budget,api)
            api.ai.assert_called_once()

    def test_inline_video_uses_existing_free_api_guard(self):
        with TemporaryDirectory() as d:
            v=Path(d)/'proxy.mp4';v.write_bytes(b'x'*20000)
            with patch.dict(os.environ,{'FREE_TIER_CONFIRMED':'0'}):
                with self.assertRaises(w.Hold):w.ai('review',None,video_path=v)
            with patch.dict(os.environ,{'FREE_TIER_CONFIRMED':'1','GEMINI_API_KEY':'fixture'}), patch.object(w,'json_http') as request:
                request.return_value={'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':'{"ok":true}'}]}}]}
                budget=SimpleNamespace(run_counts={'ai':0},take=lambda _:True)
                self.assertEqual(w.ai('review',budget,video_path=v),{'ok':True})
                parts=request.call_args.kwargs['payload']['contents'][0]['parts']
                self.assertEqual(parts[1]['inlineData']['mimeType'],'video/mp4')
