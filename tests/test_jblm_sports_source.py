import copy
import json
from datetime import date
from unittest import TestCase
from unittest.mock import Mock, patch
from pathlib import Path
import jblm_sports_source as j
import press_story as p
import video_track_ranges as ranges
from test_worker import w

PAGE=(f'<meta property="og:url" content="{j.PAGE}"><meta property="og:title" content="{j.TITLE}">'
      '<meta property="og:description" content="17th Long Range Fires and Effects Brigade, coached by former Seattle Seahawks cornerback Marcus Trufant, and the 62nd Medical Brigade, coached by former Seattle Seahawks running back Randall Morris, on Dec. 2, 2026">'
      f'<source src="{j.SOURCE}" type="video/mp4"><td>Date Taken:</td><td>12.02.2026</td><td>Video ID:</td><td>1031598</td><td>Filename:</td><td>DOD_112187038</td><h4 class="public-domain">PUBLIC DOMAIN</h4>').encode()
FACT=(f'<meta property="og:url" content="{j.FACT}"><meta property="og:description" content="17th Long Range Fires and Effects Brigade celebrate after their victory over the 62nd Medical Brigade in the 2026 Holiday Bowl championship game on Dec. 2, 2026">').encode()

class JBLMTests(TestCase):
    def test_metadata_and_date(self):
        x=j.parse(PAGE,FACT,today=date(2026,12,28))
        self.assertTrue(x['public_domain_item'])
        self.assertEqual(x['source_url'],j.SOURCE)
        self.assertEqual(x['coach'],'Marcus Trufant')
    def test_no_stale_or_tampered_metadata(self):
        for page,fact,today in ((PAGE,FACT,date(2027,1,2)),(PAGE.replace(b'PUBLIC DOMAIN',b'RESTRICTED'),FACT,date(2026,12,28)),(PAGE.replace(b'12.02.2026',b'12.01.2026'),FACT,date(2026,12,28)),(PAGE,FACT.replace(b'victory over',b'defeat by'),date(2026,12,28)),(PAGE.replace(j.SOURCE.encode(),b'https://example.com/video.mp4'),FACT,date(2026,12,28))):
            with self.assertRaises(ValueError): j.parse(page,fact,today=today)
    def test_exact_two_source_allowlist(self):
        self.assertTrue(ranges.safe_sports_mp4(j.SOURCE))
        self.assertTrue(ranges.safe_sports_mp4('https://d34w7g4gy10iej.cloudfront.net/video/2612/DOD_112219090/DOD_112219090.mp4'))
        for u in (j.SOURCE+'?x',j.SOURCE.replace('DOD_112187038','DOD_112187039'),j.SOURCE.replace('DOD_112187038.mp4','DOD_112219090.mp4')):
            self.assertFalse(ranges.safe_sports_mp4(u))
    def test_exact_catalog_recipe(self):
        r=next(x for x in p.catalog() if j.matches(x))
        self.assertTrue(p.eligible(r))
        self.assertEqual(r['source_metadata_sha256'],j.META_SHA)
        self.assertEqual(sum(len(a['ranges']) for a in r['assets']),1234)
        for key,value in [('source_etag','"changed"'),('source_url','https://example.com/media.mp4'),('fact_url',j.PAGE)]:
            bad={**r,key:value}
            self.assertFalse(p.eligible(bad))
            with self.assertRaises(ValueError):j.validate(bad)
    def test_confirmation_fetches_only_metadata(self):
        r=next(x for x in p.catalog() if j.matches(x))
        with patch.object(j,'date', wraps=date) as d:
            d.today.return_value=date(2026,12,28)
            api=Mock();api.Hold=w.Hold
            api.http.side_effect=[(PAGE,j.PAGE,'text/html'),(FACT,j.FACT,'text/html')]
            self.assertEqual(j.confirm(r,api),r)
            self.assertEqual([x.args[0] for x in api.http.call_args_list],[j.PAGE,j.FACT])
    def test_stage_requires_video_only_and_exact_hash_ranges(self):
        r=next(x for x in p.catalog() if j.matches(x));a=r['assets'][0]
        proof={'source_total_bytes':r['source_total_bytes'],'source_etag':r['source_etag'],'source_metadata_sha256':r['source_metadata_sha256'],'source_start':a['absolute_start'],'source_end':a['absolute_end'],'video_sample_byte_ranges':a['ranges'],'audio_bytes_fetched':False,'video_only':True,'output_duration_seconds':a['duration_seconds'],'output_sha256':'a'*64}
        self.assertTrue(p.staged_proof_valid(r,a,proof))
        for key,value in [('audio_bytes_fetched',True),('video_only',False),('source_etag','"changed"'),('video_sample_byte_ranges',[])]:
            self.assertFalse(p.staged_proof_valid(r,a,{**proof,key:value}))
