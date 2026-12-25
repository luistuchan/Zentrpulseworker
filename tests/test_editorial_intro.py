import unittest
from types import SimpleNamespace
import clipper

class Hold(Exception):
    pass

api = SimpleNamespace(Hold=Hold)

def words(text):
    return [{'word': token, 'start': i * .32, 'end': (i+1)*.32} for i, token in enumerate(text.split())]

class EditorialIntroTests(unittest.TestCase):
    def test_delivered_administrative_interview_rejected(self):
        with self.assertRaises(Hold):
            clipper.editorial_teaser(words('What Seabass does is we take best practices from around the country to ensure more cities and regions can build out of school time systems. We advocate for federal policy and promote lessons learned.'), api)

    def test_concrete_raw_moment_gets_grounded_narrated_setup(self):
        raw = words('The pressure dropped from ninety to twenty in seconds. The team checked the damaged valve and traced the leak to a cracked seal inside the pump assembly before replacing it.')
        intro = clipper.editorial_teaser(raw, api)
        self.assertIn(intro['evidence'], ' '.join(w['word'] for w in raw))
        self.assertTrue(intro['narration'].startswith('Listen to this:'))
        self.assertEqual(intro['gate_version'], clipper.EDITORIAL_GATE_VERSION)

    def test_vague_question_not_a_hook(self):
        with self.assertRaises(Hold):
            clipper.editorial_teaser(words('What do we do around here? Well we work with people and share information and then we continue with all of the other things that we do.'), api)
