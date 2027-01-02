"""Read ONLY independently identified unencrypted video samples from a public MOV.

This does not download audio or mute mixed media. Validate the full sample
tables, reject any overlapping/ambiguous bytes, and reconstruct a sparse
video-track-only container before decoding the bounded source time range.
Callers must independently verify reuse, exact publisher URL and content
provenance; this module grants no rights.
"""
import hashlib
from pathlib import Path
import struct
import urllib.request
import urllib.error
import re
from fractions import Fraction
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor

MAX_FILE=1_000_000_000
MAX_METADATA=4_000_000
MAX_RANGES=180
SPORT_MAX_RANGES=384
MAX_BYTES=100_000_000

class RangeError(ValueError): pass

def require(test,message='Invalid or ambiguous MOV sample table'):
    if not test:raise RangeError(message)
def u32(b,offset=0):
    require(len(b)>=offset+4)
    return struct.unpack_from('>I',b,offset)[0]
def u64(b,offset=0):
    require(len(b)>=offset+8)
    return struct.unpack_from('>Q',b,offset)[0]
def sha(b):return hashlib.sha256(b).hexdigest()

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise RangeError('Range redirect not permitted')

def safe_sports_mp4(url):
    return re.fullmatch(r'https://d34w7g4gy10iej\.cloudfront\.net/video/2612/(?:DOD_112219090/DOD_112219090|DOD_112187038/DOD_112187038)\.mp4',url) is not None

class HttpRange:
    """Exact 206 identity response, stable strong ETag and total size."""
    def __init__(self,url,api):
        import publisher_press
        require(publisher_press.safe_direct_mov(url) or safe_sports_mp4(url),'Unapproved publisher MOV URL')
        api.public_url(url)
        self.url=url;self.etag=None;self.total=None
        self.opener=urllib.request.build_opener(NoRedirect())
    def multi(self, groups):
        require(safe_sports_mp4(self.url) and self.etag and self.total and 1<=len(groups)<=32)
        require(all(0<=a<b<=self.total for a,b in groups) and all(b<=c for (a,b),(c,d) in zip(groups,groups[1:])))
        headers={'Range':'bytes='+','.join(f'{a}-{b-1}' for a,b in groups),'Accept-Encoding':'identity','If-Match':self.etag,'User-Agent':'ZENTR Pulse verified source provenance'}
        req=urllib.request.Request(self.url,headers=headers)
        if len(groups)==1:
            a,b=groups[0];return [(a,b,self(a,b-1))]
        with self.opener.open(req,timeout=35) as res:
            require(res.status==206 and res.geturl()==self.url and res.headers.get('ETag')==self.etag and res.headers.get('Content-Encoding','identity')=='identity')
            m=re.fullmatch(r'multipart/byteranges;\s*boundary="?([A-Za-z0-9._:-]{1,100})"?',res.headers.get('Content-Type',''),re.I)
            require(m is not None,'No strict multipart response')
            boundary=b'--'+m.group(1).encode()
            out=[];line=res.readline(256)
            if line==b'\r\n': line=res.readline(256)
            for a,b in groups:
                require(line.rstrip(b'\r\n')==boundary,'Missing exact multipart delimiter')
                h={}
                for _ in range(12):
                    line=res.readline(512)
                    if line==b'\r\n':break
                    require(b':' in line and line.endswith(b'\r\n'))
                    k,val=line.decode('ascii').strip().split(':',1);require(k.lower() not in h);h[k.lower()]=val.strip()
                else:raise RangeError('Multipart headers exceeded bound')
                require(h.get('content-range')==f'bytes {a}-{b-1}/{self.total}' and h.get('content-type','').split(';')[0] in ('video/mp4','application/octet-stream','binary/octet-stream') and h.get('content-encoding','identity')=='identity','Unexpected multipart range')
                raw=res.read(b-a);require(len(raw)==b-a)
                out.append((a,b,raw));require(res.read(2)==b'\r\n')
                line=res.readline(256)
            require(line.rstrip(b'\r\n')==boundary+b'--','Unexpected multipart tail')
            return out
    def __call__(self,start,end):
        require(0<=start<=end<MAX_FILE and end-start+1<=MAX_BYTES)
        h={'Range':f'bytes={start}-{end}','Accept-Encoding':'identity','User-Agent':'ZENTR Pulse source provenance check'}
        if self.etag:h['If-Match']=self.etag
        req=urllib.request.Request(self.url,headers=h)
        with self.opener.open(req,timeout=25) as res:
            require(res.status==206 and res.geturl()==self.url,'Publisher did not return exact 206 range')
            total,etag=validate_headers(res.headers,start,end,self.etag,self.total)
            self.etag=etag;self.total=total
            payload=res.read(end-start+2)
        require(len(payload)==end-start+1,'Range response size mismatch')
        return payload

def validate_headers(headers,start,end,prior_etag=None,prior_total=None):
    match=re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)',headers.get('Content-Range',''))
    etag=headers.get('ETag','')
    require(match is not None and tuple(map(int,match.groups()[:2]))==(start,end),'Content-Range mismatch')
    total=int(match.group(3))
    require(0<total<=MAX_FILE and end<total)
    require(re.fullmatch(r'"[A-Za-z0-9._-]{1,100}"',etag) is not None and (not prior_etag or etag==prior_etag),'Missing or changed strong ETag')
    require(prior_total is None or total==prior_total,'Source length changed')
    require(headers.get('Content-Encoding','identity')=='identity' and headers.get('Content-Length')==str(end-start+1),'Range response encoded or length mismatch')
    return total,etag

def atom_header(data):
    require(len(data)>=8)
    n,t=struct.unpack_from('>I4s',data);header=8
    if n==1:
        n=u64(data,8);header=16
    require(n>=header)
    return n,t,header

def atom(t,payload):
    return struct.pack('>I4s',len(payload)+8,t)+payload

def boxes(data):
    out=[]
    while data:
        n,t,h=atom_header(data)
        require(n<=len(data))
        out.append((t,data[h:n]))
        data=data[n:]
    return out

def one(data,tag):
    found=[p for t,p in boxes(data) if t==tag]
    require(len(found)==1)
    return found[0]

def table(data,stride):
    n=u32(data,4)
    require(n>0 and n<=100_000 and len(data)==8+n*stride)
    return [struct.unpack_from('>'+('I'*(stride//4)),data,8+i*stride) for i in range(n)]

def sample_map(trak,mdat_start,mdat_end):
    mdia=one(trak,b'mdia');kind=one(mdia,b'hdlr')[8:12]
    require(kind in (b'vide',b'soun',b'tmcd',b'text',b'meta'))
    minf=one(mdia,b'minf');dref=one(one(minf,b'dinf'),b'dref')
    # Self-contained data reference only (url / alis with self-contained flag).
    refs=boxes(dref[8:]);require(u32(dref,4)==1 and len(refs)==1)
    require(refs[0][0] in (b'url ',b'alis') and u32(refs[0][1])&1==1)
    stbl=one(minf,b'stbl');tags={t for t,_ in boxes(stbl)}
    require(b'stsc' in tags and b'stsz' in tags and (b'stco' in tags) != (b'co64' in tags))
    if b'stco' in tags:
        offsets=[v[0] for v in table(one(stbl,b'stco'),4)]
    else:
        d=one(stbl,b'co64');n=u32(d,4);require(0<n<=100000 and len(d)==8+8*n)
        offsets=[u64(d,8+8*i) for i in range(n)]
    d=one(stbl,b'stsz');constant,count=u32(d,4),u32(d,8)
    require(0<count<=100000 and len(d)==12+(0 if constant else 4*count))
    sizes=[constant]*count if constant else [u32(d,12+4*i) for i in range(count)]
    require(all(x>0 for x in sizes))
    defs=table(one(stbl,b'stsc'),12)
    require(defs[0][0]==1 and all(1<=x[0]<=len(offsets) and x[1]>0 and x[2]==1 for x in defs))
    require(all(a[0]<b[0] for a,b in zip(defs,defs[1:])))
    stsd=one(stbl,b'stsd');descriptions=boxes(stsd[8:]);require(u32(stsd,4)==1 and len(descriptions)==1)
    codec,description=descriptions[0]
    if kind==b'vide':
        require(codec==b'avc1','Only unencrypted AVC video supported')
        require(len(description)>=78 and u32(description,4)&65535==1)
        extensions=description[78:]
        try: extensions_parsed=boxes(extensions)
        except RangeError:
            require(extensions.endswith(b'\x00'*4));extensions_parsed=boxes(extensions[:-4])
        configs=[p for t,p in extensions_parsed if t==b'avcC']
        require(len(configs)==1 and len(configs[0])>=7)
    out=[];i=0;definition=0
    for k,offset in enumerate(offsets,1):
        if definition+1<len(defs) and defs[definition+1][0]==k:definition+=1
        n=defs[definition][1]
        require(i+n<=count)
        for size in sizes[i:i+n]:
            require(mdat_start<=offset and offset+size<=mdat_end)
            out.append((offset,offset+size))
            offset+=size
        i+=n
    require(i==count)
    return kind,out,stbl,mdia,codec

def inspect(fetch,*,expected_sha=None,expected_etag=None,expected_size=None):
    # Every fetch is an atom header or the metadata-only moov/ftyp atom.
    pos=0;header_blobs=[];mdat=None;moov=None;metadata_offset=None
    for _ in range(20):
        require(fetch.total is None or pos+8<=fetch.total)
        h=fetch(pos,pos+7)
        if u32(h)==1:h+=fetch(pos+8,pos+15)
        n,t,hlen=atom_header(h)
        require(pos+n<=fetch.total)
        if t==b'ftyp':
            require(n<=128 and pos==0)
            header_blobs.append((pos,fetch(pos,pos+n-1)))
        elif t==b'mdat':
            require(mdat is None)
            mdat=(pos+hlen,pos+n);header_blobs.append((pos,h))
        elif t==b'moov':
            require(moov is None and n<=MAX_METADATA)
            moov=fetch(pos,pos+n-1);metadata_offset=pos
        else:
            require(t in (b'wide',b'free',b'skip',b'uuid'))
            if t==b'uuid':
                require(hlen==8 and n>=24);h=struct.pack('>I4s',n,b'free')
            header_blobs.append((pos,h))
        pos+=n
        if pos==fetch.total:break
    require(pos==fetch.total and mdat and moov and (metadata_offset>=mdat[1] or metadata_offset+len(moov)<=mdat[0]),'Unsupported MP4 layout')
    sports=bool(isinstance(fetch,HttpRange) and safe_sports_mp4(fetch.url))
    require(fetch.total<= (MAX_FILE if sports else 600_000_000),'Source exceeds publisher bound')
    if expected_sha:require(sha(moov)==expected_sha,'Source metadata changed')
    if expected_etag:require(fetch.etag==expected_etag,'Source ETag changed')
    if expected_size:require(fetch.total==expected_size,'Source length changed')
    movie=one(moov,b'moov'); tracks=[(t,p) for t,p in boxes(movie) if t==b'trak']
    require(1<=len(tracks)<=5)
    mapped=[sample_map(p,*mdat) for _,p in tracks]
    vids=[i for i,v in enumerate(mapped) if v[0]==b'vide'];require(len(vids)==1)
    v=mapped[vids[0]];all_samples=sorted((a,b,i) for i,(_,sp,*_) in enumerate(mapped) for a,b in sp)
    require(all(a[1]<=b[0] for a,b in zip(all_samples,all_samples[1:])),'Sample byte ranges overlap')
    # Preserve edit/timestamp structure, but remove timecode references and every
    # audio/non-video trak. Sparse mdat gaps are never requested or decoded.
    video_trak=atom(b'trak',b''.join(atom(t,p) for t,p in boxes(tracks[vids[0]][1]) if t in (b'tkhd',b'edts',b'mdia')))
    clean_moov=atom(b'moov',atom(b'mvhd',one(movie,b'mvhd'))+video_trak)
    stts=table(one(v[2],b'stts'),8);require(len(stts)==1 and stts[0][0]==len(v[1]))
    mdhd=one(v[3],b'mdhd');require(mdhd[0] in (0,1))
    scale=u32(mdhd,20 if mdhd[0] else 12);step=stts[0][1];require(scale>0 and step>0)
    fps=Fraction(scale,step);require(20<=fps<=60)
    keys=[k[0] for k in table(one(v[2],b'stss'),4)]
    require(keys[0]==1 and all(1<=x<=len(v[1]) for x in keys) and keys==sorted(set(keys)))
    return {'moov_sha256':sha(moov),'etag':fetch.etag,'total':fetch.total,'headers':header_blobs,
            'moov_offset':metadata_offset,'moov_size':len(moov),'video_only_moov':clean_moov,'samples':v[1],'keys':keys,'fps':fps,
            'duration':len(v[1])/float(fps),'max_ranges':SPORT_MAX_RANGES if sports else MAX_RANGES,'video_packets_only':True,'original_tracks':[x[0].decode() for x in mapped]}

def planned_ranges(source,start,end):
    require(0<=start<end<=source['duration'] and 1.5<=end-start<=8)
    fps=float(source['fps']);samples=source['samples'];keys=source['keys']
    # Conservative decode preroll and tail. Use actual sync-point sample
    # numbers. Decode using original MOV timebase and edit-list timestamps.
    first=max(k for k in keys if k<=max(1,int((start-1)*fps)))
    stop=min(len(samples),int((end+1)*fps)+2)
    selected=samples[first-1:stop]
    # Merge only byte-adjacent video samples; NEVER span an interleaved gap.
    groups=[]
    for a,b in sorted(selected):
        if groups and a==groups[-1][1]:groups[-1]=(groups[-1][0],b)
        else:groups.append((a,b))
    require(len(groups)<=source.get('max_ranges',MAX_RANGES) and sum(b-a for a,b in groups)<=MAX_BYTES)
    return groups

def stage(source,fetch,start,end,dest,api):
    groups=planned_ranges(source,start,end);dest=Path(dest)
    sparse=dest.with_suffix('.sparse.mov')
    proof=[]
    try:
        with sparse.open('wb') as f:
            for offset,blob in source['headers']:
                f.seek(offset);f.write(blob)
            f.seek(source['moov_offset']);f.write(source['video_only_moov'])
            if source['moov_offset']<source['samples'][0][0]:
                padding=source['moov_size']-len(source['video_only_moov'])
                require(padding>=8);f.write(struct.pack('>I4s',padding,b'free'))
            def receive(ab):
                a,b=ab;raw=fetch(a,b-1)
                require(len(raw)==b-a)
                return a,b,raw
            if isinstance(fetch,HttpRange) and safe_sports_mp4(fetch.url):
                require(len(groups)<=SPORT_MAX_RANGES)
                for i in range(0,len(groups),32):
                    for a,b,raw in fetch.multi(groups[i:i+32]):
                        f.seek(a);f.write(raw);proof.append({'start':a,'end_exclusive':b,'sha256':sha(raw)})
            else:
                with ThreadPoolExecutor(max_workers=4) as pool:
                    for a,b,raw in pool.map(receive,groups):
                        f.seek(a);f.write(raw);proof.append({'start':a,'end_exclusive':b,'sha256':sha(raw)})
            if source['moov_offset']<source['samples'][0][0]: f.truncate(source['total'])
        require(fetch.etag==source['etag'] and fetch.total==source['total'],'Source changed mid-extraction')
        # Frame-accurate seek using the original MOV's timing, no audio track.
        api.run(['ffmpeg','-v','error','-xerror','-y','-ss',f'{start:.6f}','-i',str(sparse),
                 '-t',f'{end-start:.6f}','-map','0:v:0','-an','-c:v','libx264','-preset','veryfast','-crf','19',
                 '-movflags','+faststart',str(dest)],timeout=120)
        streams=api.probe(dest)['streams'];require(len(streams)==1 and streams[0]['codec_type']=='video')
        require(abs(api.duration(dest)-(end-start))<=.14)
        api.run(['ffmpeg','-v','error','-xerror','-i',str(dest),'-map','0:v:0','-f','null','-'],timeout=60)
        return {'source_total_bytes':source['total'],'source_etag':source['etag'],'source_metadata_sha256':source['moov_sha256'],
                'source_start':start,'source_end':end,'video_sample_byte_ranges':proof,
                'source_tracks':source['original_tracks'],'audio_bytes_fetched':False,'video_only':True,
                'output_sha256':api.digest(dest),'output_duration_seconds':api.duration(dest)}
    finally:
        sparse.unlink(missing_ok=True)
