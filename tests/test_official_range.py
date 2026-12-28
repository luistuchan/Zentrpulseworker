import copy
import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch
import unittest
import official_range as o
import official_media
import speech_integrity as speech
import public_media as p
from test_worker import w

class ApprovedRange(unittest.TestCase):
    def setUp(self):
        self.r=copy.deepcopy(next(x for x in p.dvids_catalog() if x.get('bounded_source') is True))
    def test_reviewed_range_is_eligible(self):
        self.assertTrue(p.verified_commons_exchange(self.r))
        self.assertTrue(w.local_fallback_eligible(self.r))
        self.assertEqual(o.validate(self.r,w),self.r)
    def test_exact_metadata_no_arbitrary_sources(self):
        for k,v in [('source_url','https://example.com/video.webm'),('upstream_sha1','a'*40),('absolute_source_range',{'start':0,'end':22.68}),('bounded_source',False)]:
            r={**self.r,k:v}
            self.assertFalse(p.verified_commons_exchange(r))
            with self.assertRaises(w.Hold):o.validate(r,w)
    def test_reverify_requires_original_file_identity(self):
        x={**self.r,'source_size_bytes':self.r['size_bytes']}
        with patch.object(official_media,'discover',return_value=[x]):
            self.assertTrue(o.reverify(self.r,w))
        with patch.object(official_media,'discover',return_value=[{**x,'upstream_sha1':'wrong'}]):
            self.assertFalse(o.reverify(self.r,w))
    def test_missing_receipt_proof_rejected(self):
        import exchange_story
        self.assertFalse(exchange_story.verify_delivery_manifest({'bounded_source':True,'source_recipe_sha256':exchange_story.recipe_hash(self.r)},w))
    def test_repeated_ending_requires_exact_independent_tail_and_waveform(self):
        r=self.r; words=r['transcript_words']; expected=' '.join(x['word'] for x in words)
        check=speech.compare(expected,' '.join(x['word'] for x in words[:-4]),partial=True)
        self.assertFalse(check['pass'])
        check['tail_proof']={'expected':' '.join(x['word'] for x in words[-4:]),
                             'heard':'They don’t expect it.', 'start':words[-4]['start']-.10,
                             'end':r['source_range']['end']}
        review={**r,'video_sha256':'video','quality':{'source_audio_proof':{'pass':True,'video_sha256':'video'}}}
        self.assertTrue(speech.bounded_tail_matches(review,check,expected))
        check['tail_proof']['heard']='They don’t expect.'
        self.assertFalse(speech.bounded_tail_matches(review,check,expected))
        check['tail_proof']['heard']='They don’t expect it.'
        review['quality']['source_audio_proof']['pass']=False
        self.assertFalse(speech.bounded_tail_matches(review,check,expected))

    def test_opaque_runner_hold_reopens_only_once(self):
        job={'media':self.r,'status':'HOLD','content_type':'verified_exchange','attempts':1,
             'blocker':'Local media command failed; check dependencies or asset integrity'}
        state={'jobs':{'x':job}}
        self.assertEqual(o.requeue_opaque_failure(state,w),1)
        self.assertEqual(job['status'],'WAITING')
        job['status']='HOLD'
        self.assertEqual(o.requeue_opaque_failure(state,w),0)
        other={**job,'media':{**self.r,'official_video_id':'fake'},'official_range_diagnostic_retry':False}
        self.assertEqual(o.requeue_opaque_failure({'jobs':{'bad':other}},w),0)

    def test_stage_diagnostics_report_safe_error_class_not_stderr(self):
        old=os.environ.get('PULSE_RANGE_DIAGNOSTICS')
        e=subprocess.CalledProcessError(1,['ffmpeg'],stderr=b'ff_frame_thread_encoder_init failed https://example.org/SECRET')
        with patch.object(w.subprocess,'run',side_effect=e):
            with self.assertRaises(w.Hold) as caught:
                with o.stage(w,'shot 2 encode'):
                    w.run(['ffmpeg'])
        self.assertIn('shot 2 encode',str(caught.exception))
        self.assertIn('encoder thread initialization',str(caught.exception))
        self.assertNotIn('SECRET',str(caught.exception))
        self.assertEqual(os.environ.get('PULSE_RANGE_DIAGNOSTICS'),old)

    def test_invalid_cached_capture_is_rejected_and_recovery_is_bounded(self):
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/'official-range.mkv';path.write_bytes(b'not video'*4000)
            with self.assertRaises(w.Wait):o.capture_preflight(self.r,path,w)
        job={'media':self.r,'status':'HOLD','content_type':'verified_exchange','attempts':2,
             'blocker':'Official range source duration probe: Local media command failed: ffprobe: invalid input',
             'official_range_diagnostic_retry':True}
        self.assertEqual(o.requeue_opaque_failure({'jobs':{'x':job}},w),1)
        self.assertTrue(job['official_range_capture_repair'])
        job['status']='HOLD'
        self.assertEqual(o.requeue_opaque_failure({'jobs':{'x':job}},w),0)

    def test_zero_frame_capture_never_promoted_even_when_process_succeeds(self):
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/'official-range.mkv'
            def fake_run(command,**kwargs):
                Path(command[-1]).write_bytes(b'')
                return subprocess.CompletedProcess(command,0)
            with patch.object(o,'reverify',return_value=True),patch.object(w,'public_url'),patch.object(o.subprocess,'run',side_effect=fake_run):
                with self.assertRaises(w.Wait):o.fetch(self.r,path,w)
            self.assertFalse(path.exists())
            self.assertFalse(path.with_name('official-range.partial.mkv').exists())

    def test_invalid_cache_is_deleted_before_one_refetch(self):
        with tempfile.TemporaryDirectory() as t:
            folder=Path(t)/'x';folder.mkdir()
            path=folder/'official-range.mkv';path.write_bytes(b'bad')
            record={k:v for k,v in self.r.items() if k!='staged_source'}
            entry={'id':'x','media':record}
            def fake_fetch(r,p,api):
                self.assertFalse(p.exists())
                p.write_bytes(b'valid')
            with patch.object(p,'dvids_catalog',return_value=[record]),patch.object(w,'WORK',Path(t)),patch.object(o,'fetch',side_effect=fake_fetch) as fetch,patch.object(o,'render_local',return_value='review'):
                self.assertEqual(o.render(entry,30,api=w),'review')
                fetch.assert_called_once()

    def test_staged_recovery_migrates_only_same_reviewed_original_once(self):
        old={k:v for k,v in self.r.items() if k!='staged_source'}
        job={'status':'WAITING','content_type':'verified_exchange','attempts':3,'media':old,
             'blocker':'Approved official speech range: empty media response; no bypass or rapid retry'}
        self.assertEqual(o.requeue_opaque_failure({'jobs':{'x':job}},w),1)
        self.assertEqual(job['media']['staged_source'],self.r['staged_source'])
        self.assertEqual(o.requeue_opaque_failure({'jobs':{'x':job}},w),0)
        bad={**job,'media':{**old,'recorded_on':'2026-12-23'},'official_range_staged_recovery':False}
        self.assertEqual(o.requeue_opaque_failure({'jobs':{'bad':bad}},w),0)

    def test_staged_asset_checksum_and_source_identity_required(self):
        with patch.object(o,'reverify',return_value=True),patch.object(o,'capture_preflight') as preflight,patch.object(o,'frame_proof'):
            path=o.staged_capture(self.r,w)
            self.assertTrue(path.is_file())
            preflight.assert_called_once()
        with patch.object(o,'reverify',return_value=False):
            with self.assertRaises(w.Wait):o.staged_capture(self.r,w)
        tampered={**self.r,'staged_source':{**self.r['staged_source'],'sha256':'0'*64}}
        with self.assertRaises(w.Hold):o.staged_capture(tampered,w)

    def test_staged_route_does_not_refetch_media(self):
        job={'id':'x','media':self.r}
        with tempfile.TemporaryDirectory() as d,patch.object(w,'WORK',Path(d)),patch.object(o,'staged_capture',return_value=Path('reviewed.mp4')),patch.object(o,'fetch') as fetch,patch.object(o,'render_local',return_value='review'):
            self.assertEqual(o.render(job,30,api=w),'review')
            fetch.assert_not_called()

    def test_real_staged_reference_is_portable(self):
        # Exercise actual reviewed source, not a mocked frame buffer.
        from hashlib import sha256
        path=Path(o.__file__).resolve().parent/self.r['staged_source']['path']
        self.assertEqual(sha256(path.read_bytes()).hexdigest(),self.r['staged_source']['sha256'])
        proof=o.frame_proof(self.r,path,w)
        self.assertTrue(proof['pass'])
        self.assertEqual(len(proof['mean_absolute_errors']),3)
        self.assertLessEqual(max(proof['mean_absolute_errors']),8)

    def test_exact_staged_luma_repair_has_one_remaining_retry(self):
        job={'media':self.r,'status':'HOLD','content_type':'verified_exchange','attempts':4,
             'blocker':'Official range differs from reviewed event frames'}
        state={'jobs':{'x':job}}
        self.assertEqual(o.requeue_opaque_failure(state,w),1)
        self.assertTrue(job['official_range_luma_repair'])
        job['status']='HOLD'
        self.assertEqual(o.requeue_opaque_failure(state,w),0)
        job['attempts']=5;job['official_range_luma_repair']=False
        self.assertEqual(o.requeue_opaque_failure(state,w),0)

    def test_long_original_only_eligible_when_staged_exact_reviewed_range(self):
        records=[r for r in p.dvids_catalog() if r.get('official_video_id')=='OM8uxnfCqwo']
        self.assertEqual(len(records),1)
        r=records[0]
        self.assertTrue(p.verified_commons_exchange(r))
        self.assertEqual(o.validate(r,w),r)
        self.assertEqual(o.minimum_reviewed_span(r),13)
        self.assertEqual(o.minimum_reviewed_span(self.r),16)
        self.assertLess(r['source_range']['end'],16)
        self.assertTrue(r['complete_joke'])
        self.assertTrue(w.local_fallback_eligible(r))
        self.assertIsNone(w.local_fallback_rejection_reason(r))
        self.assertFalse(w.local_fallback_eligible({**r,'staged_source':{**r['staged_source'],'sha256':'0'*64}}))
        path=Path(o.__file__).resolve().parent/r['staged_source']['path']
        self.assertTrue(o.frame_proof(r,path,w)['pass'])
        unstaged={k:v for k,v in r.items() if k!='staged_source'}
        with patch.object(p,'dvids_catalog',return_value=[unstaged]):
            self.assertFalse(p.verified_commons_exchange(unstaged))
            self.assertFalse(w.local_fallback_eligible(unstaged))

    def test_frame_proof_rejects_unrelated_pixels(self):
        class API:
            Hold=w.Hold
            def run(self,*a,**kw):return bytes(1920*1080)
        with self.assertRaises(w.Hold):o.frame_proof(self.r,'unrelated.mp4',API())


    def test_nasa_tail_exact_predecessor_only_when_guard_overlaps(self):
        r=next(x for x in p.dvids_catalog() if x.get('official_video_id')=='HTJjdMPllkQ')
        words=r['transcript_words'];expected=' '.join(x['word'] for x in words)
        heard=expected.replace('Anil Menon','a nil menin').replace('21st.','21.')
        check=speech.compare(expected,heard,partial=True,strict_edges=True)
        self.assertFalse(check['pass'])
        self.assertTrue(check['opening'])
        check['tail_proof']={'expected':' '.join(x['word'] for x in words[-4:]),'heard':'Down on Monday December 21st.',
                             'start':words[-4]['start']-.10,'end':r['source_range']['end']}
        review={**r,'video_sha256':'video','quality':{'source_audio_proof':{'pass':True,'video_sha256':'video'}}}
        self.assertTrue(speech.bounded_tail_matches(review,check,expected))
        for bad in ('Something on Monday December 21st.','Down on Monday December 21.', 'Down on Monday December 21st. more'):
            check['tail_proof']['heard']=bad
            self.assertFalse(speech.bounded_tail_matches(review,check,expected))
        check['tail_proof']['heard']='Down on Monday December 21st.'
        review['quality']['source_audio_proof']['pass']=False
        self.assertFalse(speech.bounded_tail_matches(review,check,expected))
        job={'media':r,'status':'HOLD','content_type':'verified_exchange','attempts':1,
             'blocker':'Final speech integrity: missing or mismatched words at 0.00s; reject draft rather than deliver'}
        self.assertEqual(o.requeue_opaque_failure({'jobs':{'x':job}},w),0)
        self.assertFalse(job.get('official_range_verified_tail_repair'))
        job['status']='HOLD'
        self.assertEqual(o.requeue_opaque_failure({'jobs':{'x':job}},w),0)

    def test_rejected_nasa_actual_native_action_has_no_progress(self):
        r=next(x for x in p.dvids_catalog() if x.get('official_video_id')=='HTJjdMPllkQ')
        self.assertTrue(r['editorial_veto'])
        source=Path(o.__file__).resolve().parent/r['staged_source']['path']
        cutaways=[(Path(o.__file__).resolve().parent/c['staged_source']['path'],{}) for c in r['visual_cutaways']]
        with self.assertRaisesRegex(w.Hold,'visually stagnant'):
            o.native_action_progress(source,r['shots'],cutaways,w)
        with self.assertRaisesRegex(w.Hold,'plain-language narrated setup'):
            o.opening_review(r,w)
        self.assertFalse(w.local_fallback_eligible(r))

    def test_hook_gates_fail_generic_or_missing_context(self):
        self.assertEqual(o.opening_review(self.r,w)['mode'],'dialogue')
        for bad in ({},dict(self.r['opening_review'],context='WATCH THIS NOW!'),dict(self.r['opening_review'],payoff='He talks.')):
            with self.assertRaises(w.Hold):o.opening_review({**self.r,'opening_review':bad},w)

if __name__=='__main__':unittest.main()
