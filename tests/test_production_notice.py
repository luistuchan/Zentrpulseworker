import unittest
from unittest.mock import patch
import production_notice as n

class NoticeTests(unittest.TestCase):
    def test_no_source_and_current_queue(self):
        state={'last_run':{'started_at':'2026-12-28T01:08:00+00:00','attempted':0,'local_fallback':'no_review_ready_source','local_fallback_diagnostics':{'search_filtered':11}}}
        msg=n.message('production',state,'2026-12-28T01:07:58+0000','455','1','https://github.com/run/455','1')
        self.assertIn('#455 (attempt 1) FAILED',msg)
        self.assertIn('11 search matches rejected',msg)
        self.assertIn('recovery remains enabled',msg)
        self.assertIn('No draft was sent',msg)
        self.assertNotIn('11 search matches',n.classify(state,'2026-12-28T01:09:00+00:00','production'))
    def test_stage_and_sanitized_blocker(self):
        self.assertIn('Telegram delivery',n.classify({},'','delivery'))
        state={'last_run':{'started_at':'2026-12-28T01:08:00+00:00','attempted':1,'attempted_ids':['x']},'jobs':{'x':{'blocker':'Final speech integrity: token secret abc'}}}
        msg=n.message('production',state,'2026-12-28T01:07:58+0000','1','2','url','0')
        self.assertIn('speech integrity',msg)
        self.assertNotIn('secret',msg)
        self.assertIn('paused',msg)
