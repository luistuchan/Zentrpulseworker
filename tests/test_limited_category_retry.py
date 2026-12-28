import copy
import unittest
from scripts import limited_category_run as m

class LimitedRetry(unittest.TestCase):
 def test_only_specific_failed_technical_attempt(self):
  for category, group in m.TARGETS.items():
   job_id, blocker=m.TECHNICAL_RETRY[category]
   url='https://example.test/source'
   job={'id':job_id,'editorial_category':category,'status':'HOLD','blocker':blocker,'attempts':1,
        'media':{'source_group':group,'source_url':url}}
   previous={'attempted_ids':[job_id],'completed_ids':[]}
   self.assertTrue(m.retryable(job,category,group,url,previous))
   for changes in [{'attempts':2},{'status':'REVIEW_REQUIRED'},{'blocker':'Editorial gate rejected'},{'video_sha256':'abc'},{'completed_at':'now'},{'editorial_category':'president'}]:
    self.assertFalse(m.retryable({**job,**changes},category,group,url,previous))
   self.assertFalse(m.retryable(job,category,group,url,{**previous,'completed_ids':[job_id]}))
   bad=copy.deepcopy(job);bad['media']['source_group']='unrelated'
   self.assertFalse(m.retryable(bad,category,group,url,previous))
