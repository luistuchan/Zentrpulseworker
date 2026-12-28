import copy
import unittest
from unittest.mock import patch
import datetime
import exchange_story as e
import public_media as p
import speech_integrity as si
from test_worker import w

class ExchangeStoryTests(unittest.TestCase):
    def setUp(self):
        self.record=copy.deepcopy(next(r for r in p.dvids_catalog() if r.get('format')=='speech_exchange'))
        self.record['rights_checked_on']=datetime.datetime.now(datetime.timezone.utc).date().isoformat()
        self.catalog=patch.object(p,'dvids_catalog',return_value=[self.record])
        self.catalog.start();self.addCleanup(self.catalog.stop)
    def test_exact_reviewed_source_only(self):
        self.assertTrue(p.verified_commons_exchange(self.record))
        self.assertEqual(e.validate(self.record,w),self.record)
        self.assertTrue(w.local_fallback_eligible(self.record))
        self.assertFalse(p.verified_commons_exchange({**self.record,'source_sha256':'f'*64}))
        self.assertFalse(p.verified_commons_exchange({**self.record,'official_url':'https://example.org/video'}))
    def test_reaction_cuts_and_uninterrupted_source_boundaries(self):
        for change in ('crop','gap','arc','opening'):
            bad=copy.deepcopy(self.record)
            if change=='crop':bad['shots'][0]['crop']=[1920,1080,0,0]
            elif change=='gap':bad['shots'][2]['start']+=.3
            elif change=='arc':bad['story_arc'].pop('resolution')
            else:bad['transcript_words'][0]['start']=bad['source_range']['start']
            with patch.object(p,'dvids_catalog',return_value=[bad]):
                with self.assertRaises(w.Hold):e.validate(bad,w)
    def test_sound_preservation_rejects_a_truncated_original(self):
        import numpy as np
        rng=np.random.default_rng(2)
        source=rng.uniform(-.2,.2,280800).astype('f4')
        self.assertTrue(e.audio_similarity(source,source*.8)['pass'])
        clipped=np.concatenate([source[8000:],np.zeros(8000,dtype='f4')])
        self.assertFalse(e.audio_similarity(source,clipped)['pass'])

    def test_final_word_proof_is_required_and_bound_to_actual_file(self):
        r=self.record;secs=r['source_range']['end']-r['source_range']['start']
        review={'content_type':e.CONTENT_TYPE,'source_recipe_sha256':e.recipe_hash(r),'source_media_sha256':r['source_sha256'],
            'editorial_gate_version':w.EDITORIAL_GATE_VERSION,'editorial_category':r['curated_category'],
            'video_sha256':'proof','plan':{'title':r['title'],'description':r['description']},
            'attribution':{'official_url':r['official_url']},'soundtrack':{'embedded':False},
            **{k:r[k] for k in ('story_arc','shots','source_range','transcript_words')},
            'quality':{'decode':'passed','dimensions':[1080,1920],'scene_framing':[{'foreground_height_fraction':.7}]*len(r['shots']),
              'source_pixel_differences':[25.]*(len(r['shots'])-1),'duration_seconds':secs,
              'source_audio_proof':{'pass':True,'video_sha256':'proof','source_start':r['source_range']['start'],'source_end':r['source_range']['end'],'windows':35,'active_windows':35,'minimum_similarity':.99}}}
        self.assertFalse(e.verify_delivery_manifest(review,w))
        word_text=' '.join(x['word'] for x in r['transcript_words'])
        proof=si.compare(word_text,word_text,partial=True);proof.update(start=0.,end=round(secs,3))
        review['quality']['speech_integrity']={'version':si.VERSION,'video_sha256':'proof','pass':True,'sections':[proof]}
        self.assertTrue(e.verify_delivery_manifest(review,w))
        review['video_sha256']='changed';self.assertFalse(e.verify_delivery_manifest(review,w))
    def test_short_complete_interval_preserves_every_audio_window(self):
        import numpy as np
        rng=np.random.default_rng(4)
        source=rng.uniform(-.2,.2,int(13.58*16000)).astype('f4')
        self.assertFalse(e.audio_similarity(source,source)['pass'])
        proof=e.audio_similarity(source,source,minimum_seconds=13)
        self.assertTrue(proof['pass'])
        self.assertEqual(proof['windows'],28)
        damaged=source.copy();damaged[:8000]=0
        self.assertFalse(e.audio_similarity(source,damaged,minimum_seconds=13)['pass'])
