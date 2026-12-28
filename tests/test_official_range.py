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
            entry={'id':'x','media':self.r}
            def fake_fetch(r,p,api):
                self.assertFalse(p.exists())
                p.write_bytes(b'valid')
            with patch.object(w,'WORK',Path(t)),patch.object(o,'fetch',side_effect=fake_fetch) as fetch,patch.object(o,'render_local',return_value='review'):
                self.assertEqual(o.render(entry,30,api=w),'review')
                fetch.assert_called_once()

    def test_frame_proof_rejects_unrelated_pixels(self):
        class API:
            Hold=w.Hold
            def run(self,*a,**kw):return bytes(576)
        with self.assertRaises(w.Hold):o.frame_proof(self.r,'unrelated.mp4',API())

if __name__=='__main__':unittest.main()
