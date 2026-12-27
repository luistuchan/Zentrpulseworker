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
        self.assertTrue(intro['narration'].startswith('The pressure dropped'))
        self.assertEqual(intro['gate_version'], clipper.EDITORIAL_GATE_VERSION)

    def test_vague_question_not_a_hook(self):
        with self.assertRaises(Hold):
            clipper.editorial_teaser(words('What do we do around here? Well we work with people and share information and then we continue with all of the other things that we do.'), api)

    def test_scientific_measurement_is_grounded_hook_not_dramatic_word_requirement(self):
        raw = words('Animals and plants shed cellular material into their environment, which researchers can collect from water samples. Estimates are that I am dropping about 40 ,000 skin cells an hour just around my environment and marine animals do that too.')
        intro = clipper.editorial_teaser(raw, api)
        self.assertEqual(intro['narration'], 'About 40,000 skin cells an hour?')
        self.assertIn(intro['evidence'], ' '.join(w['word'] for w in raw))
        self.assertEqual(intro['gate_version'], clipper.EDITORIAL_GATE_VERSION)

    def test_fragment_and_promotional_measurement_rejected(self):
        for raw in ('Then they were in the terrestrial environment because it was big. We chatted with the people from there about all the things around the area afterwards.',
                    'Welcome back. About 40,000 skin cells an hour. We are asking everyone to subscribe for more information from the sponsor today.'):
            with self.assertRaises(Hold):
                clipper.editorial_teaser(words(raw), api)

    def test_filter_before_shortlist_does_not_hide_eligible_passage(self):
        raw = words(' '.join('What happened first? The audience asked how the meeting went but there was nothing interesting.' for _ in range(20)) +
                    ' The pressure dropped from ninety to twenty in seconds. The team checked the damaged valve and traced the leak to a cracked seal inside the pump assembly before replacing it.')
        ranked = clipper.choose_highlight(raw, 10, api, shortlist=True,
            candidate_filter=lambda chunk: 'pressure dropped' in ' '.join(w['word'] for w in chunk))
        self.assertTrue(ranked)
        self.assertTrue(all('pressure dropped' in ' '.join(w['word'] for w in r[3]) for r in ranked))

    def test_disfluency_and_tenure_number_are_not_a_viral_hook(self):
        for text in ('Like I had the chance to write my new public won show. The people were talking together and were sharing many details all about the new show.',
                     '38 years I taught at Jawaharlal Naira University. The room was full of many people from different parts of the region who were studying.'):
            with self.assertRaises(Hold):
                clipper.editorial_teaser(words(text), api)
