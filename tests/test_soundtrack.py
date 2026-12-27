import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch, Mock

import soundtrack
from test_worker import w


class SoundtrackTests(unittest.TestCase):
    def test_no_generic_bed_for_science_news_or_neutral_interview(self):
        for entry in (
            {'title':'What is eDNA?', 'editorial_category':'science'},
            {'title':'War footage shocking reveal', 'category':'world_news'},
            {'title':'Actor interview', 'category':'movies'},
            {'title':'Sports celebration', 'category':'sports', 'music':{'mode':'none'}},
        ):
            result = soundtrack.decision(entry, api=Mock())
            self.assertEqual(result['mode'], 'none')
            self.assertFalse(result['embedded'])
            self.assertEqual(soundtrack.review_note(result), '')

    def test_only_fresh_category_matched_metadata_suggested(self):
        entries = [
            {'platform':'tiktok','title':'Test A','artist':'Artist A','fits':['celebration'],
             'observed_on':'2026-12-26','expires_on':'2026-12-29','source_url':'https://example.com/chart'},
            {'platform':'instagram','title':'Test B','artist':'Artist B','fits':['nostalgia'],
             'observed_on':'2026-12-26','expires_on':'2026-12-29','source_url':'https://example.com/chart'},
            {'platform':'youtube','title':'Stale','artist':'Artist C','fits':['celebration'],
             'observed_on':'2026-11-26','expires_on':'2026-11-29','source_url':'https://example.com/chart'},
        ]
        matched = soundtrack.trend_candidates({'tracks':entries}, 'celebration', today=date(2026,12,27))
        self.assertEqual([x['title'] for x in matched], ['Test A'])
        note = soundtrack.review_note({'mode':'platform_suggestion','suggestions':matched})
        self.assertIn('not embedded', note)
        self.assertIn('Test A', note)
        self.assertNotIn('Test B', note)

    def test_unapproved_or_generic_audio_never_mixed(self):
        api = Mock()
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp)/'video.mp4'
            for manifest in ({}, {'mode':'mix','rights_confirmed':False},
                             {'mode':'mix','rights_confirmed':True,'cross_platform_commercial':True,
                              'rights_note':'fixture','artist':'fixture','title':'fixture piano','style':'generic_stock',
                              'fits':['celebration'],'path':'fixture.mp3'}):
                result = soundtrack.mix_if_authorized(video, {'music':manifest},
                    {'fit':'celebration','embedded':False}, api=api,target=30)
                self.assertFalse(result['embedded'])
            api.run.assert_not_called()

    def test_authorized_matching_cue_mixes_on_original_audio_and_preserves_duration(self):
        # Synthetic isolated tones are an audio-mix diagnostic, not publishable music.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video, track = root/'video.mp4', root/'tone.wav'
            w.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','testsrc2=s=1080x1920:r=15:d=4',
                   '-f','lavfi','-i','sine=frequency=340:sample_rate=48000:duration=4',
                   '-c:v','libx264','-preset','ultrafast','-c:a','aac','-pix_fmt','yuv420p',str(video)])
            w.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','sine=frequency=760:sample_rate=48000:duration=4',str(track)])
            before = w.digest(video)
            entry={'music':{'mode':'mix','path':track.name,'sha256':w.digest(track),'rights_confirmed':True,
                'cross_platform_commercial':True,'rights_note':'Synthetic diagnostic','title':'Test cue','artist':'Test',
                'fits':['celebration']}}
            with patch.object(w,'ROOT',root):
                result=soundtrack.mix_if_authorized(video,entry,{'fit':'celebration','embedded':False},
                        api=w,target=4,intro_seconds=2)
            self.assertTrue(result['embedded'])
            self.assertEqual(result['cue_seconds'],2)
            self.assertNotEqual(w.digest(video),before)
            self.assertAlmostEqual(w.duration(video),4,delta=.12)
            self.assertEqual(w.media_quality(video,4)['decode'],'passed')
