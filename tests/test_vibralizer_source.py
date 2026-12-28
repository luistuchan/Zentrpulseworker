import copy
import json
from pathlib import Path
import unittest
import struct
from unittest import mock
import vibralizer_source as s
import video_track_ranges as v

ROOT=Path(__file__).resolve().parents[1]
recipe_path=ROOT/'vibralizer_recipe.json'
RECIPE=(json.loads(recipe_path.read_text()) if recipe_path.exists() else next(r for r in json.loads((ROOT/'assets'/'press_stories.json').read_text()) if r.get('visualizer_source')))
def fixture(kind=b'vide',second=False,orphan=False):
    def p(*x):return struct.pack('>'+('I'*len(x)),*x)
    def mk_track(offset):
        desc=bytearray(78);desc[7]=1
        desc=bytes(desc)+v.atom(b'avcC',b'1234567')
        stsd=v.atom(b'stsd',p(0,1)+v.atom(b'avc1',desc))
        stco=v.atom(b'stco',p(0,1,offset))
        stsc=v.atom(b'stsc',p(0,1,1,1,1))
        stsz=v.atom(b'stsz',p(0,40,1))
        stbl=v.atom(b'stbl',stsd+stco+stsc+stsz)
        dref=v.atom(b'dref',p(0,1)+v.atom(b'url ',p(1)))
        minf=v.atom(b'minf',v.atom(b'dinf',dref)+stbl)
        return v.atom(b'trak',v.atom(b'mdia',v.atom(b'hdlr',b'\0'*8+kind)+minf))
    def mk_moov(offset):
        tr=mk_track(offset)
        return v.atom(b'moov',v.atom(b'mvhd',b'')+tr+(tr if second else b''))
    ftyp=v.atom(b'ftyp',b'1234')
    moov=mk_moov(len(ftyp)+len(mk_moov(0))+8)
    f=ftyp+moov+v.atom(b'mdat',b'XX'*20+(b'UNKNOWN' if orphan else b''))
    class Fetch:
        total=len(f);etag='"abc"'
        def __init__(self):self.reads=[]
        def __call__(self,a,b):
            self.reads.append((a,b));return f[a:b+1]
    return Fetch(),{'metadata_sha256':v.sha(moov),'last_modified':'date'},len(f)-40-(7 if orphan else 0)
class TestVibralizer(unittest.TestCase):
    def test_recipe(self):
        s.validate(RECIPE)
        r=copy.deepcopy(RECIPE);r['assets'][0]['url']='https://evil.test/a.mp4'
        with self.assertRaises(ValueError):s.validate(r)
    def test_no_audio_media_read_before_proof(self):
        f,a,start=fixture()
        self.assertTrue(s.inspect(f,a)['video_only'])
        self.assertTrue(all(y<start for x,y in f.reads))
    def test_audio_track_rejected(self):
        for kind,second in [(b'soun',False),(b'vide',True)]:
            f,a,start=fixture(kind,second)
            with self.assertRaises(ValueError):s.inspect(f,a)
            self.assertTrue(all(y<start for x,y in f.reads))
    def test_orphan_mdat_payload_rejected(self):
        f,a,start=fixture(orphan=True)
        with self.assertRaises(ValueError):s.inspect(f,a)
        self.assertTrue(all(y<start for x,y in f.reads))
    def test_changed_metadata_rejected(self):
        f,a,start=fixture();a['metadata_sha256']='0'*64
        with self.assertRaises(ValueError):s.inspect(f,a)
        self.assertTrue(all(y<start for x,y in f.reads))
    def test_proof_needs_exact_silent_source(self):
        a=RECIPE['assets'][0]; p={'video_only':True,'audio_bytes_fetched':False,'source_etag':a['etag'],'source_total_bytes':a['size_bytes'],'source_metadata_sha256':a['metadata_sha256'],'source_last_modified':a['last_modified'],'output_sha256':a['sha256']}
        self.assertTrue(s.proof_valid(a,p)); p['audio_bytes_fetched']=True
        self.assertFalse(s.proof_valid(a,p))
    def test_no_asset_fetch_if_metadata_fails(self):
        from types import SimpleNamespace
        a=RECIPE['assets'][0];f,_,_=fixture(b'soun')
        with mock.patch.object(s,'ExactRange',return_value=f):
            with self.assertRaises(ValueError):s.stage(a,'never.mp4',SimpleNamespace())
        self.assertFalse(Path('never.mp4').exists())
if __name__=='__main__':unittest.main()

class TestMusicWorkerIntegration(unittest.TestCase):
    def test_reviewed_music_route_enters_correct_category(self):
        import press_story as p
        from test_worker import w
        self.assertTrue(p.eligible(RECIPE))
        self.assertTrue(p.staged(RECIPE))
        self.assertEqual(w.local_editorial_category('',RECIPE),'music')
        self.assertIsNone(w.local_fallback_rejection_reason(RECIPE))

    def test_confirm_and_stage_use_verified_silent_source(self):
        import press_story as p
        from types import SimpleNamespace
        from test_worker import w
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(w,'WORK',Path(tmp)), mock.patch.object(s,'confirm',return_value=RECIPE) as confirm, \
                 mock.patch.object(s,'stage',side_effect=lambda a,path,api: {
                     'video_only':True,'audio_bytes_fetched':False,'source_etag':a['etag'],
                     'source_total_bytes':a['size_bytes'],'source_metadata_sha256':a['metadata_sha256'],
                     'source_last_modified':a['last_modified'],'output_sha256':a['sha256']}) as stage, \
                 mock.patch.object(p,'render_verified',return_value='verified') as render, \
                 mock.patch.object(w,'http',side_effect=AssertionError('No generic full-media download')):
                self.assertEqual(p.render({'media':RECIPE,'id':'music-fixture'},30,api=w),'verified')
                confirm.assert_called_once()
                self.assertEqual(stage.call_count,len(RECIPE['assets']))
                self.assertEqual(len(render.call_args.kwargs['proofs']),len(RECIPE['assets']))
