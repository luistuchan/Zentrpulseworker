import json
import unittest
from datetime import date
from unittest.mock import patch
import tempfile
from pathlib import Path
import official_media as o

TODAY=date(2026,12,27)
ID='OM8uxnfCqwo'
TITLE='President Trump Participates in Signing Time, Dec. 23, 2026'
EVENT={'@type':'VideoObject','name':TITLE,'url':'https://www.whitehouse.gov/videos/signing-time/',
       'uploadDate':'2026-12-23T22:00:00Z','contentUrl':'https://www.youtube.com/watch?v='+ID}
FILE='President_Trump_Participates_in_Signing_Time%2C_Dec._23%2C_2026.webm'
INFO={'url':'https://upload.wikimedia.org/wikipedia/commons/1/14/'+FILE+'?utm_source=commons',
      'descriptionurl':'https://commons.wikimedia.org/wiki/File:'+FILE,
      'mime':'video/webm','size':639379701,'duration':2882.148,'sha1':'932e64ca0a9eccf40a57f3bd8c864fc030a42abd',
      'extmetadata':{k:{'value':v} for k,v in {'Artist':'<a>The White House</a>',
      'DateTimeOriginal':'2026-12-23','Credit':'<a href="https://www.youtube.com/watch?v='+ID+'">Source</a>',
      'LicenseShortName':'Public domain','Categories':'WebM videos|Executive Office of the President files',
      'ImageDescription':'Palm Beach, FL'}.items()}}

def html():
    return ('<script type="application/ld+json">'+json.dumps({'@type':'ItemList','itemListElement':[{'item':EVENT}]})+'</script>').encode()

class OfficialMedia(unittest.TestCase):
    def test_matches_original_file_not_headline(self):
        event=o.official_events(html(),today=TODAY)[0]
        record=o.match_file(event,{'imageinfo':[INFO]},today=TODAY)
        self.assertEqual(record['source_url'],'https://upload.wikimedia.org/wikipedia/commons/1/14/'+FILE)
        self.assertEqual(record['recorded_on'],'2026-12-23')
        self.assertTrue(record['research_only'])
        self.assertEqual(record['status'],'REVIEW_PENDING')

    def test_reject_wrong_id_old_original_fake_licence(self):
        event=o.official_events(html(),today=TODAY)[0]
        for key,value in [('Credit','https://www.youtube.com/watch?v=AAAAAAAAAAA'),
                          ('DateTimeOriginal','2026-06-23'),('Artist','Unknown uploader'),
                          ('LicenseShortName','CC BY-NC'),('Categories','WebM videos'),
                          ('ImageDescription','Contains copyrighted music')]:
            info=json.loads(json.dumps(INFO));info['extmetadata'][key]['value']=value
            self.assertIsNone(o.match_file(event,{'imageinfo':[info]},today=TODAY),key)
    def test_stale_event_and_official_host(self):
        for key,value in [('uploadDate','2026-01-01'),('url','https://example.com/videos/clip/'),
                          ('name','President Trump participates in a music performance')]:
            e={**EVENT,key:value}
            raw='<script type="application/ld+json">'+json.dumps(e)+'</script>'
            self.assertEqual(o.official_events(raw,today=TODAY),[])
    def test_only_metadata_endpoints_and_batch(self):
        class API:
            def http(self,url,**kwargs):
                assert url==o.LIBRARY
                return html(),url,'text/html'
            def json_http(self,url,**kwargs):
                assert url.startswith(o.COMMONS_API+'?')
                return {'query':{'pages':[{'imageinfo':[INFO]}]}}
        self.assertEqual(len(o.discover(API(),today=TODAY)),1)
    def test_refresh_does_not_enqueue_and_removes_used_id(self):
        class API:
            class Hold(Exception): pass
            class Wait(Exception): pass
            def atomic_json(self,path,data):
                self.written=data
        api=API()
        with tempfile.TemporaryDirectory() as d:
            api.OUTPUT=Path(d)
            record={**o.match_file(o.official_events(html(),today=TODAY)[0],{'imageinfo':[INFO]},today=TODAY),'recorded_on':'2026-12-23'}
            state={'jobs':{'used':{'media':{'official_video_id':ID}}}}
            with patch.object(o,'discover',return_value=[record]),patch.object(o.public_media,'date_age',return_value=4):
                self.assertEqual(o.refresh(state,api,[]),[])
            self.assertEqual(set(state['jobs']),{'used'})

if __name__=='__main__':unittest.main()
