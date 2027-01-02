import unittest
from unittest.mock import patch
from types import SimpleNamespace
import press_story as p
import copy
from test_worker import w

class SportsPressStoryTests(unittest.TestCase):
    def record(self):
        return next((x for x in p.catalog() if x.get('staged_source_kind')=='dvids_sports_video_only'),None)
    def test_exact_reviewed_sports_record_and_provenance(self):
        r=self.record()
        if r is None:self.skipTest('Sports source recovery still pending')
        self.assertTrue(p.eligible(r))
        for mutation in ({'source_url':r['source_url']+'?other'},{'license':'unknown'},{'recorded_on':'2026-12-01'},{'has_audio':True}):
            self.assertFalse(p.eligible({**r,**mutation}))
        copy_r=copy.deepcopy(r);copy_r['assets'][0]['ranges'][0]['sha256']='0'*64
        self.assertFalse(p.eligible(copy_r))
    def test_press_confirm_rechecks_item_rights_and_official_score(self):
        r=self.record()
        if r is None:self.skipTest('Sports source recovery still pending')
        item={'video_id':'1033325','title':'127th Army-Navy Game B-Roll','event_date':'2026-12-12','source_page':p.SPORT_PAGE,
              'source_urls':[r['source_url']],'public_domain_item':True,'audio_status':'audio_unverified_do_not_fetch','production_eligible':False}
        good=b'<html>Army won 27-24. Navy led 24-17. A 38-yard field goal with 7:26 left.</html>'
        def http(url,**kw):return (good,url,'text/html')
        api=SimpleNamespace(http=http,Hold=w.Hold)
        with patch('dvids_sports.parse_item',return_value=item):self.assertEqual(p.confirm(r,api),r)
        with patch('dvids_sports.parse_item',return_value={**item,'public_domain_item':False}):
            with self.assertRaises(w.Hold):p.confirm(r,api)
        def bad_http(url,**kw):return (b'<html>Unverified result.</html>',url,'text/html')
        with patch('dvids_sports.parse_item',return_value=item):
            with self.assertRaises(w.Hold):p.confirm(r,SimpleNamespace(http=bad_http,Hold=w.Hold))
