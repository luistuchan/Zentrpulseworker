"""Exact official current-release Vibralizer demos; prove zero audio before retrieval."""
import re, html, urllib.request
from pathlib import Path
from urllib.parse import urlsplit
import video_track_ranges as v

PRESS='https://vibralizer.com/press/'
HOME='https://vibralizer.com/'
RELEASE='https://vibralizer.com/blog/2026/12/14/new-record-videos-in-vibralizer/'
STORY='https://vibralizer.com/blog/2026/12/19/best-music-visualizer-2026/'
MOBILE='https://vibralizer.com/blog/2026/12/10/vibralizer-is-now-on-iphone-and-ipad/'
POLICY='You are welcome to publish videos, streams, screenshots, and articles featuring Vibralizer on any platform, monetized ones included.'
VERSION='0.7.3'
BUILD='ae56cd4a'
def safe_url(url):
    p=urlsplit(url)
    return p.scheme=='https' and p.netloc=='vibralizer.com' and not p.fragment and p.query=='v='+BUILD and bool(re.fullmatch(r'/assets/loops/0\.7\.3/(spectrogram|waveform|galaxy|fire|kaleidoscope|corona|stargate|peaks)-1600\.h264\.mp4',p.path))
def words(raw):
    return ' '.join(html.unescape(re.sub(r'<[^>]*>',' ',raw.decode())).split())
def require(ok,msg='Invalid exact Vibralizer asset or story'):
    if not ok:raise ValueError(msg)
def validate(r):
    require(r['curated_category']=='music' and r['has_audio'] is False and r['attribution_url']==PRESS and r['license_url']==PRESS and r['metadata_url']==HOME)
    require(r['context_label']=='VIBRALIZER • OFFICIAL APP DEMO' and r['source_url']==r['assets'][0]['url'])
    require(r['recorded_on']=='2026-12-14' and r['source_date_basis']=='conservative earliest demonstrable version 0.7.3 release; exact asset modification dates December 17–24')
    require(len({a['url'] for a in r['assets']})==len(r['assets']))
    for a in r['assets']:
        require(safe_url(a['url']) and a['source_audio']=='single video track only; no audio bytes' and a['geometry']==[1600,900] and a['duration_seconds']==8)
        require(re.fullmatch('[a-f0-9]{64}',a['sha256']) and re.fullmatch('[a-f0-9]{64}',a['metadata_sha256']))
        require(re.fullmatch(r'"[A-Za-z0-9._-]{1,100}"',a['etag']) and 0<a['size_bytes']<=25_000_000)
        require(a['last_modified'] in ('Thu, 17 Dec 2026 23:02:32 GMT','Thu, 24 Dec 2026 22:40:06 GMT'))
def confirm(r,api):
    validate(r)
    def get(url):
        raw,end,mime=api.http(url,limit=2_000_000,retries=0)
        require(end==url and isinstance(raw,bytes) and 'text/html' in mime)
        return raw
    press=words(get(PRESS));home=get(HOME).decode();release=words(get(RELEASE));story=words(get(STORY));mobile=words(get(MOBILE))
    require(POLICY in press and "dir: '/assets/loops/0.7.3/', v: 'ae56cd4a'" in home)
    require('December 14, 2026' in release and 'v0.7.3 Release Notes' in release and 'Record' in release)
    require('December 19, 2026' in story and 'birds' in story.lower())
    require('December 10, 2026' in mobile and 'iPhone or iPad' in mobile)
    require('lost a lot of her hearing' in words(home.encode()))
    for a in r['assets']:
        name=urlsplit(a['url']).path.split('/')[-1].split('-')[0]
        require("'"+name.title()+"'" in home and "name.toLowerCase() + '-' + kind.w + '.' + kind.codec + '.mp4?v='" in home)
    return r
class ExactRange(v.HttpRange):
    def __init__(self,url,api,asset):
        require(safe_url(url));api.public_url(url)
        self.url=url;self.etag=asset['etag'];self.total=asset['size_bytes'];self.asset=asset
        self.opener=urllib.request.build_opener(v.NoRedirect())
    def __call__(self,start,end):
        require(0<=start<=end<self.total and end-start+1<=400_000)
        q=urllib.request.Request(self.url,headers={'Range':f'bytes={start}-{end}','Accept-Encoding':'identity','If-Match':self.etag,'User-Agent':'ZENTR Pulse source provenance check'})
        with self.opener.open(q,timeout=25) as r:
            require(r.status==206 and r.geturl()==self.url)
            v.validate_headers(r.headers,start,end,self.etag,self.total)
            require(r.headers.get('Last-Modified')==self.asset['last_modified'])
            data=r.read(end-start+2)
        require(len(data)==end-start+1)
        return data
def inspect(fetch,asset):
    # MP4 top-level headers and complete moov only; never retrieve mdat samples before all tracks and identity established.
    pos=0;moov=None;mdat=[]
    while pos<fetch.total:
        h=fetch(pos,pos+7)
        if v.u32(h)==1:h+=fetch(pos+8,pos+15)
        n,t,hlen=v.atom_header(h)
        require(pos+n<=fetch.total)
        if t==b'moov':
            require(moov is None and n<=400_000)
            moov=fetch(pos,pos+n-1)
        elif t==b'mdat':mdat.append((pos+hlen,pos+n))
        else:require(t in (b'ftyp',b'free') and n<=128)
        pos+=n
    require(pos==fetch.total and len(mdat)==1 and moov and v.sha(moov)==asset['metadata_sha256'])
    movie=v.one(moov,b'moov')
    require(all(t in (b'mvhd',b'trak',b'udta') for t,_ in v.boxes(movie)))
    tracks=[p for t,p in v.boxes(movie) if t==b'trak']
    require(len(tracks)==1)
    mdia=v.one(tracks[0],b'mdia')
    require(v.one(mdia,b'hdlr')[8:12]==b'vide')
    # Every mdat byte must be covered by unencrypted self-contained AVC samples.
    minf=v.one(mdia,b'minf');dref=v.one(v.one(minf,b'dinf'),b'dref')
    refs=v.boxes(dref[8:]);require(v.u32(dref,4)==1 and len(refs)==1)
    require(refs[0][0]==b'url ' and v.u32(refs[0][1])&1==1)
    stbl=v.one(minf,b'stbl')
    stsd=v.one(stbl,b'stsd');desc=v.boxes(stsd[8:])
    require(v.u32(stsd,4)==1 and len(desc)==1 and desc[0][0]==b'avc1')
    require(v.u32(desc[0][1],4)&65535==1 and len(v.one(desc[0][1][78:],b'avcC'))>=7)
    offsets=[x[0] for x in v.table(v.one(stbl,b'stco'),4)]
    defs=v.table(v.one(stbl,b'stsc'),12)
    require(defs[0][0]==1 and all(1<=x[0]<=len(offsets) and x[1]>0 and x[2]==1 for x in defs))
    require(all(a[0]<b[0] for a,b in zip(defs,defs[1:])))
    sz=v.one(stbl,b'stsz');const,n=v.u32(sz,4),v.u32(sz,8)
    require(0<n<=100000 and len(sz)==12+(0 if const else 4*n))
    sizes=[const]*n if const else [v.u32(sz,12+4*i) for i in range(n)]
    require(all(x>0 for x in sizes))
    cursor=mdat[0][0];i=j=0
    for k,offset in enumerate(offsets,1):
        if j+1<len(defs) and defs[j+1][0]==k:j+=1
        count=defs[j][1];require(offset==cursor and i+count<=n)
        cursor+=sum(sizes[i:i+count]);i+=count
    require(i==n and cursor==mdat[0][1])
    return {'video_only':True,'audio_bytes_fetched':False,'source_etag':fetch.etag,'source_total_bytes':fetch.total,'source_metadata_sha256':v.sha(moov),'source_last_modified':asset['last_modified']}
def proof_valid(a,p):
    return p=={'video_only':True,'audio_bytes_fetched':False,'source_etag':a['etag'],'source_total_bytes':a['size_bytes'],'source_metadata_sha256':a['metadata_sha256'],'source_last_modified':a['last_modified'],'output_sha256':a['sha256']}
def stage(a,path,api):
    fetch=ExactRange(a['url'],api,a)
    proof=inspect(fetch,a)
    q=urllib.request.Request(fetch.url,headers={'If-Match':fetch.etag,'Accept-Encoding':'identity','User-Agent':'ZENTR Pulse source provenance check'})
    with fetch.opener.open(q,timeout=30) as r:
        require(r.status==200 and r.geturl()==fetch.url and r.headers.get('ETag')==fetch.etag and r.headers.get('Last-Modified')==a['last_modified'])
        require(r.headers.get('Content-Encoding','identity')=='identity' and r.headers.get('Content-Length')==str(fetch.total))
        raw=r.read(fetch.total+1)
    require(len(raw)==fetch.total and v.sha(raw)==a['sha256'])
    path=Path(path);path.write_bytes(raw)
    proof['output_sha256']=a['sha256']
    require(proof_valid(a,proof))
    return proof
