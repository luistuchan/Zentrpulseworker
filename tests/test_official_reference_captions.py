import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import clipper
from test_worker import w

VTT = """WEBVTT
Kind: captions
Language: en

00:00:00.000 --> 00:00:05.900
Nereus was lost doing a hadal exploration
imploded under the ocean

00:00:06.000 --> 00:00:12.000
And at that point we lost access to the hadal zone
"""

def example():
    text='Nierius was lost doing a hatel exploration and imploded under the ocean.'
    words=[{'word':word,'start':i*.46,'end':(i+1)*.46} for i,word in enumerate(text.split())]
    return words

class OfficialReferenceTests(unittest.TestCase):
    def test_reference_corrects_spelling_not_source_timing_or_extra_spoken_word(self):
        words=example()
        repaired, count=clipper.correct_official_cue_words(words,VTT)
        self.assertEqual(count,2)
        self.assertIn('Nereus was lost doing a hadal exploration and imploded', ' '.join(w['word'] for w in repaired))
        self.assertEqual([(w['start'],w['end']) for w in words],[(w['start'],w['end']) for w in repaired])

    def test_reference_not_applied_when_no_matching_spoken_context(self):
        words=example()
        wrong=VTT.replace('Nereus was lost doing a hadal exploration','Completely different text that was never spoken here')
        repaired,_=clipper.correct_official_cue_words(words,wrong)
        self.assertEqual(repaired,words)

    def test_exact_public_domain_source_and_vtt_required(self):
        words=example()
        media={'creator':'NOAA Ocean Exploration','description':'Item page: https://oceanexplorer.noaa.gov/multimedia/nereus/\nPublic domain.',
               'source_url':'https://archive.org/download/test/nereus.mp4'}
        page=b'<video src="https://oceanexplorer.noaa.gov/file/nereus.mp4"><track src="https://oceanexplorer.noaa.gov/file/nereus.vtt"></video>'
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            with patch.object(w,'http',side_effect=[(page,'https://oceanexplorer.noaa.gov/multimedia/nereus/','text/html'),
                (VTT.encode(),'https://oceanexplorer.noaa.gov/file/nereus.vtt','text/vtt')]) as request:
                repaired,ref=clipper.official_reference_captions({'media':media},'hash',words,folder,w)
            self.assertEqual(request.call_count,2)
            self.assertEqual(ref,'https://oceanexplorer.noaa.gov/file/nereus.vtt')
            self.assertEqual(repaired[0]['word'],'Nereus')
            with patch.object(w,'http',return_value=(page.replace(b'nereus.mp4',b'other.mp4'),
                'https://oceanexplorer.noaa.gov/multimedia/nereus/','text/html')) as request:
                unchanged,ref=clipper.official_reference_captions({'media':media},'other-hash',words,folder,w)
            self.assertEqual(request.call_count,1)
            self.assertIsNone(ref)
            self.assertEqual(unchanged,words)
