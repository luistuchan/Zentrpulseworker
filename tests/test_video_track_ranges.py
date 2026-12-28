import shutil
import tempfile
import unittest
from pathlib import Path
from subprocess import run
from unittest.mock import patch

import video_track_ranges as v
from test_worker import w

class MemoryRange:
    def __init__(self,data):
        self.data=data;self.total=len(data);self.etag='"test-source"';self.requests=[]
    def __call__(self,a,b):
        assert 0<=a<=b<self.total
        self.requests.append((a,b+1))
        return self.data[a:b+1]

class VideoTrackTests(unittest.TestCase):
    def test_exact_206_response_headers(self):
        headers={'Content-Range':'bytes 100-199/1000','Content-Length':'100','ETag':'"stable"'}
        self.assertEqual(v.validate_headers(headers,100,199), (1000,'"stable"'))
        for wrong in ({'Content-Range':'bytes 99-199/1000'},{'ETag':'W/"stable"'},{'Content-Length':'101'},{'Content-Encoding':'gzip'}):
            with self.assertRaises(v.RangeError):
                v.validate_headers({**headers,**wrong},100,199)
        with self.assertRaises(v.RangeError):
            v.validate_headers(headers,100,199,prior_etag='"other"')

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg required')
    def test_video_only_ranges_never_read_audio_sample_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)/'fixture.mov'
            run(['ffmpeg','-v','error','-y','-f','lavfi','-i','testsrc2=size=160x90:rate=30',
                 '-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-t','5','-c:v','libx264','-g','15','-threads:v','1',
                 '-c:a','aac',str(src)],check=True)
            raw=src.read_bytes();mem=MemoryRange(raw);source=v.inspect(mem)
            # Parse actual original audio offsets separately and compare every
            # requested range (headers, metadata and video bytes).
            start=0;moov=None;mdat=None
            while start<len(raw):
                n,k,h=v.atom_header(raw[start:start+16])
                if k==b'mdat':mdat=(start+h,start+n)
                if k==b'moov':moov=raw[start+h:start+n]
                start+=n
            audio=[]
            for t,p in v.boxes(moov):
                if t==b'trak':
                    typ,samples,*_=v.sample_map(p,*mdat)
                    if typ==b'soun':audio.extend(samples)
            self.assertTrue(audio)
            out=Path(tmp)/'output.mp4'
            proof=v.stage(source,mem,1.5,3.5,out,w)
            self.assertTrue(proof['video_only'])
            self.assertFalse(proof['audio_bytes_fetched'])
            self.assertEqual([s['codec_type'] for s in w.probe(out)['streams']],['video'])
            self.assertTrue(all(a>=e or b<=s for a,b in mem.requests for s,e in audio))
            self.assertAlmostEqual(w.duration(out),2,delta=.14)
            with self.assertRaises(v.RangeError):
                v.inspect(mem,expected_sha='0'*64)
