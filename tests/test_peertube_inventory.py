import copy,io,unittest,datetime as dt
from unittest.mock import patch
import peertube_inventory as p
NOW=dt.datetime(2026,12,28,tzinfo=dt.timezone.utc)
UID='12345678-1234-1234-1234-123456789abc';HOST='creator.example.com'
ROOT='https://'+HOST+'/static/streaming-playlists/hls/'+UID+'/'
FILE_ID='aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';HASH_ID='bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb'
FNAME=FILE_ID+'-720-fragmented.mp4';HASHURL=ROOT+HASH_ID+'-segments-sha256.json'
FILE={'hasAudio':False,'hasVideo':True,'height':720,'width':1280,'size':310,'playlistUrl':ROOT+FILE_ID+'-720.m3u8','fileUrl':ROOT+FNAME,'storage':0}
BASE={'uuid':UID,'licence':{'id':1},'privacy':{'id':1},'language':{'id':'en'},'nsfw':False,'isLive':False,'publishedAt':'2026-12-25T11:00:00Z','originallyPublishedAt':'2026-12-24T11:00:00Z','duration':30,'name':'Streamer reveals unexpected reaction','description':'Original streamer interview. Streamed on 2026-12-24.','views':100,'account':{'name':'creator','host':HOST},'channel':{'name':'creator_media','host':HOST,'isLocal':True,'ownerAccount':{'name':'creator','host':HOST}},'url':'https://'+HOST+'/videos/watch/'+UID,'isLocal':True,'downloadEnabled':True,'streamingPlaylists':[{'type':1,'segmentsSha256Url':HASHURL,'files':[FILE]}]}
APP={(HOST,'creator','creator_media'):{'categories':['creators'],'ownership_evidence':'https://creator.example.com/about'}}
HASHES={FNAME:{f'{x}-{x+99}':'c'*64 for x in (10,110,210)}}
MANIFEST='\n'.join(['#EXTM3U','#EXT-X-MAP:URI="'+FNAME+'",BYTERANGE="10@0"']+sum([['#EXTINF:4,','#EXT-X-BYTERANGE:100@'+str(x),FNAME] for x in (10,110,210)],[])+['#EXT-X-ENDLIST'])
class TestRoute(unittest.TestCase):
    def fake(self,d=None,approved=APP,manifest=MANIFEST,hashes=HASHES,excluded=None):
        d=copy.deepcopy(BASE if d is None else d);calls=[]
        def index(*a,**kw):calls.append(('index',a[0]));self.assertEqual(a[1],p.INDEX);return {'data':[d]}
        def details(url,host,*a,**kw):calls.append(('details',url));self.assertEqual(host,HOST);self.assertTrue(url.endswith(UID) or url==HASHURL);return hashes if url==HASHURL else d
        def raw(url,host,*a):calls.append(('manifest',url));self.assertEqual(url,FILE['playlistUrl']);return manifest.encode()
        r=p.discover(now=NOW,approved=approved,excluded=excluded,index_get=index,detail_get=details,raw_get=raw)
        self.assertEqual(r['render_eligible_count'],0);self.assertFalse(any(x[1].endswith('.mp4') for x in calls));return r,calls
    def test_good_metadata_not_render(self):
        r,c=self.fake();self.assertEqual(len(r['sources']),1);self.assertEqual(r['sources'][0]['sha256_declared_segments'],3);self.assertFalse(r['sources'][0]['render_eligible'])
    def test_unverified_publisher(self):
        r,c=self.fake(approved={});self.assertFalse(r['sources']);self.assertTrue(all(x[0]=='index' for x in c))
    def test_stale_original(self):
        d=copy.deepcopy(BASE);d['originallyPublishedAt']='2025-01-01T00:00:00Z';r,c=self.fake(d);self.assertFalse(r['sources']);self.assertTrue(all(x[0]=='index' for x in c))
    def test_no_original(self):
        d=copy.deepcopy(BASE);d['originallyPublishedAt']=None;r,c=self.fake(d);self.assertFalse(r['sources']);self.assertFalse(any(x[0]=='manifest' for x in c))
    def test_no_audio_or_mixed(self):
        d=copy.deepcopy(BASE);d['streamingPlaylists'][0]['files'][0]['hasAudio']=True;r,c=self.fake(d);self.assertFalse(r['sources']);self.assertFalse(any(x[0]=='manifest' for x in c))
    def test_no_recording_date(self):
        d=copy.deepcopy(BASE);d['description']='Original interview with streamer';self.assertFalse(self.fake(d)[0]['sources'])
    def test_missing_sha(self):self.assertFalse(self.fake(hashes={FNAME:{}})[0]['sources'])
    def test_cross_origin_manifest(self):self.assertFalse(self.fake(manifest=MANIFEST.replace(FNAME,'https://malicious.example/video.mp4'))[0]['sources'])
    def test_cross_origin_representation(self):
        d=copy.deepcopy(BASE);d['streamingPlaylists'][0]['files'][0]['playlistUrl']='https://127.0.0.1/x';self.assertFalse(self.fake(d)[0]['sources'])
    def test_private_dns(self):
        with patch.object(p.socket,'getaddrinfo',return_value=[(2,1,6,'',('127.0.0.1',443))]):
            with self.assertRaises(p.Reject):p.PinnedHTTPS(HOST).connect()
    def test_redirect(self):
        with self.assertRaises(p.Reject):p.NoRedirect().redirect_request(None,None,None,None,None,None)
    def test_cap(self):
        class Body(io.BytesIO):headers={'Content-Type':'application/json','Content-Length':'20'}
        with self.assertRaises(p.Reject):p.read_cap(Body(b'x'*20),10,('application/json',))
    def test_repost(self):
        d=copy.deepcopy(BASE);d['name']='Streamer reupload reaction';r,c=self.fake(d);self.assertFalse(r['sources']);self.assertTrue(all(x[0]=='index' for x in c))
    def test_exclude_previous_reject(self):
        r,c=self.fake(excluded=[UID]);self.assertFalse(r['sources']);self.assertTrue(all(x[0]=='index' for x in c));self.assertFalse(r['rejected'])
if __name__=='__main__':unittest.main()
