import unittest
import speech_integrity as s

class SpeechIntegrityTests(unittest.TestCase):
    def test_missing_first_or_last_word_fails_even_with_high_coverage(self):
        expected='These four astronauts had just completed a ten-day journey around the Moon.'
        self.assertTrue(s.compare(expected,'These four astronauts had just completed a 10-day journey around the moon')['pass'])
        self.assertFalse(s.compare(expected,'Four astronauts had just completed a 10-day journey around the moon')['pass'])
        self.assertFalse(s.compare(expected,'These four astronauts had just completed a ten-day journey around the')['pass'])
        self.assertFalse(s.compare(expected,'These four astronauts just completed a ten-day journey around the moon')['pass'])
    def test_date_and_original_partial_words(self):
        self.assertTrue(s.compare('On April tenth, twenty twenty-six, Orion splashed down off California.','On April 10th, 2026, Orion splashed down off California')['pass'])
        self.assertTrue(s.compare('Welcome home','Hey there, welcome home, yeah',partial=True)['pass'])
        self.assertFalse(s.compare('Welcome home','Home, yeah',partial=True)['pass'])
    def test_missing_or_unbound_proof_cannot_pass(self):
        review={'video_sha256':'abc','plan':{'scenes':[{'narration':'First word preserved.'}]},'quality':{'scene_seconds':[2.]}}
        self.assertFalse(s.verified(review))
        check=s.compare('First word preserved.','First word preserved.');check.update(start=0.,end=2.)
        review['quality']['speech_integrity']={'version':s.VERSION,'video_sha256':'abc','pass':True,'sections':[check]}
        self.assertTrue(s.verified(review))
        review['video_sha256']='different'
        self.assertFalse(s.verified(review))

    def test_reviewed_source_rejects_extra_boundary_fragment(self):
        expected='And we are delivering the farm bill.'
        self.assertTrue(s.compare(expected,expected,partial=True,strict_edges=True)['pass'])
        for heard in ['that, '+expected,expected+' so']:
            r=s.compare(expected,heard,partial=True,strict_edges=True)
            self.assertEqual(r['matched_fraction'],1.)
            self.assertFalse(r['pass'])
