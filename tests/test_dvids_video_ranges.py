import unittest
import tempfile
import shutil
import struct
from pathlib import Path
from subprocess import run
from test_video_track_ranges import MemoryRange
from test_worker import w
import video_track_ranges as v

class DvidsVideoRangesTests(unittest.TestCase):
    def test_dvids_allowlist_exact(self):
        url='https://d34w7g4gy10iej.cloudfront.net/video/2612/DOD_112219090/DOD_112219090.mp4'
        self.assertTrue(v.safe_sports_mp4(url))
        for candidate in (url+'?x=1',url.replace('https:','http:'),url.replace('112219090','112219091')):
            self.assertFalse(v.safe_sports_mp4(candidate))
    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg required')
    def test_faststart_with_trailing_uuid_excludes_audio_and_uuid_payload(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'fixture.mp4'
            run(['ffmpeg','-v','error','-y','-f','lavfi','-i','testsrc2=size=160x90:rate=24',
                 '-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-t','5','-c:v','libx264','-g','24','-threads:v','1',
                 '-c:a','aac','-movflags','+faststart',str(p)],check=True)
            raw=p.read_bytes();tail=len(raw);raw+=struct.pack('>I4s',32,b'uuid')+b'\0'*24
            mem=MemoryRange(raw);source=v.inspect(mem)
            pos=0
            while pos<len(raw):
                n,k,h=v.atom_header(raw[pos:pos+16])
                if k==b'mdat':mdat=(pos+h,pos+n)
                if k==b'moov':moov=raw[pos+h:pos+n]
                pos+=n
            audio=[]
            for k,payload in v.boxes(moov):
                if k==b'trak':
                    typ,samples,*_=v.sample_map(payload,*mdat)
                    if typ==b'soun':audio.extend(samples)
            self.assertTrue(audio)
            out=Path(temp)/'out.mp4';proof=v.stage(source,mem,1.5,3.5,out,w)
            self.assertFalse(proof['audio_bytes_fetched'])
            self.assertEqual([s['codec_type'] for s in w.probe(out)['streams']],['video'])
            self.assertTrue(all(a>=e or b<=s for a,b in mem.requests for s,e in audio))
            self.assertTrue(all(b<=tail+8 for a,b in mem.requests))

class MultipartTests(unittest.TestCase):
    def test_exact_multipart_and_no_payload_when_header_wrong(self):
        import io
        from types import SimpleNamespace
        url='https://d34w7g4gy10iej.cloudfront.net/video/2612/DOD_112219090/DOD_112219090.mp4'
        f=v.HttpRange(url,SimpleNamespace(public_url=lambda u:None))
        f.etag='"stable"';f.total=100
        boundary=b'CloudFront:ABC123'
        def part(first,last,payload):
            return b'--'+boundary+b'\r\nContent-Type: binary/octet-stream\r\nContent-Range: bytes '+str(first).encode()+b'-'+str(last).encode()+b'/100\r\n\r\n'+payload+b'\r\n'
        class Response(io.BytesIO):
            status=206
            headers={'ETag':'"stable"','Content-Type':'multipart/byteranges; boundary='+boundary.decode()}
            def geturl(self):return url
            def read(self,*args):
                self.payload_reads+=1;return super().read(*args)
        def make(raw):
            r=Response(raw);r.payload_reads=0;return r
        r=make(b'\r\n'+part(3,4,b'ab')+part(9,10,b'cd')+b'--'+boundary+b'--\r\n')
        f.opener=SimpleNamespace(open=lambda *a,**k:r)
        self.assertEqual(f.multi([(3,5),(9,11)]),[(3,5,b'ab'),(9,11,b'cd')])
        r=make(b'\r\n'+part(2,4,b'bad')+part(9,10,b'cd')+b'--'+boundary+b'--\r\n')
        f.opener=SimpleNamespace(open=lambda *a,**k:r)
        with self.assertRaises(v.RangeError):f.multi([(3,5),(9,11)])
        self.assertEqual(r.payload_reads,0)
