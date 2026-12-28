import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch
import nasa_hls as n
import public_media as p
import official_range as r
from test_worker import w

class NasaHlsTests(unittest.TestCase):
    def setUp(self):
        self.record=next(x for x in p.dvids_catalog() if x.get('official_video_id')=='HTJjdMPllkQ')

    def test_real_catalog_requires_exact_staged_source_and_first_party_urls(self):
        x=self.record
        self.assertTrue(p.verified_nasa_hls(x))
        self.assertTrue(p.fresh_source(x))
        self.assertFalse(w.local_fallback_eligible(x))
        self.assertEqual(w.local_editorial_category('',x),'science')
        with self.assertRaises(w.Hold):r.validate(x,w)
        self.assertFalse(p.verified_nasa_hls({**x,'source_url':'https://example.com/unknown.m3u8'}))
        self.assertFalse(p.verified_nasa_hls({k:v for k,v in x.items() if k!='staged_source'}))
        self.assertFalse(p.verified_nasa_hls({**x,'upstream_manifest_sha256':'0'*64}))

    def test_discovery_is_public_metadata_only_and_filters_recent_items(self):
        rows=[{'modified':'2026-12-27T13:52:38','link':self.record['official_url'],'title':{'rendered':'U.S. Spacewalk 103'}},
              {'modified':'2026-03-01T12:00:00','link':'https://plus.nasa.gov/scheduled-video/old-launch/','title':{'rendered':'Launch'}},
              {'modified':'2026-12-27T13:52:38','link':'https://example.com/scheduled-video/fake/','title':{'rendered':'Spacewalk'}}]
        self.assertEqual(n.recent_event_links(rows,today=date(2026,12,28)),[self.record['official_url']])

    def test_valid_manifest_and_exact_clip_segments(self):
        master=self.record['stream_master']
        page=f'<meta property="og:title" content="U.S. Spacewalk 103"><video data-fallback-url="{master}" data-video-url="https://www.youtube.com/live/HTJjdMPllkQ">'
        self.assertEqual(n.event_metadata(page,self.record['official_url'])['official_video_id'],'HTJjdMPllkQ')
        self.assertIsNone(n.event_metadata(page.replace(master,'https://evil.example/master.m3u8'),self.record['official_url']))
        variant=n.vod_variant(master,'#EXTM3U\n#EXT-X-STREAM-INF:RESOLUTION=1920x1080\nmaster_1080.m3u8\n')
        self.assertEqual(variant,self.record['source_url'])
        vodtext='#EXTM3U\n#EXT-X-PLAYLIST-TYPE:VOD\n#EXTINF:10.0,\nmaster_1080_00001.ts\n#EXTINF:10.0,\nmaster_1080_00002.ts\n#EXT-X-ENDLIST\n'
        vod=n.parse_vod(variant,vodtext)
        self.assertEqual(n.matching_segments(vod,9,12),['master_1080_00001.ts','master_1080_00002.ts'])
        self.assertIsNone(n.parse_vod(variant,vodtext.replace('master_1080_00002.ts','https://elsewhere.example/x.ts')))
        self.assertIsNone(n.parse_vod(variant,vodtext.replace('#EXT-X-ENDLIST','')))
        self.assertIsNone(n.parse_vod(variant,vodtext.replace('#EXT-X-ENDLIST','#EXT-X-KEY:METHOD=AES-128\n#EXT-X-ENDLIST')))

    def test_real_primary_and_later_cutaway_proof(self):
        path=Path(r.__file__).resolve().parent/self.record['staged_source']['path']
        self.assertTrue(r.frame_proof(self.record,path,w)['pass'])
        c=self.record['visual_cutaways'][0]
        cut,proof=r.verified_cutaway(c,w)
        self.assertTrue(proof['pass'])
        self.assertEqual(w.digest(cut),c['staged_source']['sha256'])
        bad={**c,'staged_source':{**c['staged_source'],'sha256':'f'*64}}
        with self.assertRaises(w.Hold):r.verified_cutaway(bad,w)
