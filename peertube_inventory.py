"""Bounded PeerTube metadata discovery; NEVER fetches audio/video or enqueues production.
Federated index records are leads, not proof of ownership or rights.
"""
from collections import Counter
from datetime import datetime, timezone, timedelta
import ipaddress
import json
import re
import socket
import ssl
import time
import urllib.request
import urllib.parse
import http.client

VERSION=2
INDEX='sepiasearch.org'
QUERIES={'creators':('streamer interview','streamer reaction','twitch streamer','creator livestream'),
         'movies':('film director interview','filmmaker behind the scenes','actor interview','short film making of')}
LICENSES={1:'CC BY',2:'CC BY-SA',7:'CC0'}
UUID=r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
# Exact publisher/channel identity verified through evidence by a human reviewer.
# Empty intentionally: no creator/film owner has passed that requirement yet.
APPROVED_CHANNELS={}
BAD=re.compile(r'\b(?:reupload|re-upload|repost|fan edit|compilation|trailer reaction|music video|full movie|full stream|walkthrough|let.s play|speedrun|gambling|casino|crypto|porn|nsfw)\b',re.I)
CATEGORY={'creators':re.compile(r'\b(?:streamer|livestream|live stream|twitch|kick)\b',re.I),
          'movies':re.compile(r'\b(?:filmmaker|film director|film producer|actor|actress|cinematographer|behind the scenes|making of)\b',re.I)}
STORY=re.compile(r'\b(?:interview|explains?|reveals?|discuss(?:es|ion)?|why|how|react(?:s|ion)?|behind the scenes|making of|unexpected|challenge|first time|surpris(?:e|ed|ing))\b',re.I)
class Reject(ValueError):pass

def checked_url(url,host,regex,query=False):
    if not isinstance(url,str) or len(url)>2000:raise Reject('bad URL')
    u=urllib.parse.urlsplit(url)
    if (u.scheme!='https' or u.netloc!=host or u.fragment or (u.query and not query)
        or not re.fullmatch(regex,u.path) or not re.fullmatch(r'[a-z0-9.-]+',host)
        or '..' in host or '.' not in host):raise Reject('URL outside exact origin/path')
    return u

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*a,**kw):raise Reject('redirect forbidden')

class PinnedHTTPS(http.client.HTTPSConnection):
    def connect(self):
        addresses=socket.getaddrinfo(self.host,443,type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
            raise Reject('non-public DNS answer')
        for family,kind,proto,_,address in addresses:
            sock=socket.socket(family,kind,proto)
            try:
                sock.settimeout(self.timeout);sock.connect(address)
                self.sock=self._context.wrap_socket(sock,server_hostname=self.host);return
            except OSError:sock.close()
        raise Reject('trusted host connection failed')

def read_cap(resp,limit,mimes):
    if resp.headers.get('Content-Type','').split(';')[0].lower() not in mimes or resp.headers.get('Content-Encoding','identity')!='identity':
        raise Reject('unexpected metadata MIME/encoding')
    n=resp.headers.get('Content-Length')
    if n and (not n.isdigit() or int(n)>limit):raise Reject('metadata exceeds byte cap')
    deadline=time.monotonic()+10;parts=[];total=0
    while True:
        if time.monotonic()>deadline:raise Reject('metadata time budget exceeded')
        part=resp.read(min(32768,limit+1-total))
        if not part:break
        total+=len(part)
        if total>limit:raise Reject('metadata exceeds byte cap')
        parts.append(part)
    return b''.join(parts)

def fetch(url,host,regex,limit,mimes,query=False):
    u=checked_url(url,host,regex,query=query)
    headers={'Accept':', '.join(mimes),'Accept-Encoding':'identity','User-Agent':'Pulse-Metadata/2'}
    # Trusted fixed index can use configured egress proxy; untrusted instance never can.
    if host==INDEX:
        opener=urllib.request.build_opener(NoRedirect())
        with opener.open(urllib.request.Request(url,headers=headers),timeout=7) as r:
            if r.status!=200 or r.geturl()!=url:raise Reject('unexpected HTTP response')
            return read_cap(r,limit,mimes)
    conn=PinnedHTTPS(host,timeout=7,context=ssl.create_default_context())
    try:
        conn.request('GET',u.path+('?' + u.query if u.query else ''),headers=headers)
        r=conn.getresponse()
        if r.status!=200:raise Reject('non-200/redirect forbidden')
        return read_cap(r,limit,mimes)
    finally:conn.close()

def fetch_json(url,host,regex,limit,query=False):
    return json.loads(fetch(url,host,regex,limit,('application/json',),query=query))

def stamp(x):
    if not isinstance(x,str):raise Reject('missing date')
    try:
        d=datetime.fromisoformat(x.replace('Z','+00:00'))
        if d.tzinfo is None:raise ValueError()
        return d.astimezone(timezone.utc)
    except ValueError as e:raise Reject('invalid date') from e

def fresh(d,now):return now-timedelta(days=30)<=d<=now+timedelta(minutes=10)
def field(d,k):return d[k].get('id') if isinstance(d.get(k),dict) else None

def prelim(d,category,now):
    if not isinstance(d,dict) or not isinstance(d.get('uuid'),str) or not re.fullmatch(UUID,d['uuid']):
        raise Reject('malformed record/UUID')
    if (type(field(d,'licence')) is not int or field(d,'licence') not in LICENSES
        or field(d,'privacy')!=1 or field(d,'language')!='en' or d.get('nsfw') is not False or d.get('isLive') is not False):
        raise Reject('license/privacy/language/live/nsfw gate')
    if not fresh(stamp(d.get('publishedAt')),now):raise Reject('stale publication')
    if d.get('originallyPublishedAt') is not None and not fresh(stamp(d['originallyPublishedAt']),now):raise Reject('stale original')
    if type(d.get('duration')) is not int or not 15<=d['duration']<=900:raise Reject('duration unsuitable')
    name,desc=d.get('name'),d.get('description')
    if not isinstance(name,str) or not isinstance(desc,str):raise Reject('missing context')
    if BAD.search(name+' '+desc):raise Reject('reupload/filler/unsafe topic')
    if not CATEGORY[category].search(name+' '+desc) or not STORY.search(name+' '+desc):raise Reject('missing category/story signal')
    if type(d.get('views')) is not int or d['views']<30:raise Reject('low interest')
    a,c=d.get('account'),d.get('channel')
    if not isinstance(a,dict) or not isinstance(c,dict):raise Reject('missing uploader')
    host=a.get('host')
    if not isinstance(host,str) or c.get('host')!=host:raise Reject('origin mismatch')
    for n in (a.get('name'),c.get('name')):
        if not isinstance(n,str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}',n):raise Reject('bad uploader ID')
    checked_url(d.get('url'),host,r'/(?:videos/watch|w)/[A-Za-z0-9-]{10,50}')
    return host,a['name'],c['name']

def representation(d,host,uid):
    candidates=[]; root=r'/static/streaming-playlists/hls/'+uid+r'/'
    for p in d.get('streamingPlaylists',[]):
        if not isinstance(p,dict) or p.get('type')!=1:continue
        h=p.get('segmentsSha256Url')
        try:checked_url(h,host,root+UUID+r'-segments-sha256\.json')
        except (Reject,ValueError,TypeError):continue
        for f in p.get('files',[]):
            if not isinstance(f,dict) or f.get('hasAudio') is not False or f.get('hasVideo') is not True:continue
            if type(f.get('width')) is not int or type(f.get('height')) is not int or not 720<=min(f['width'],f['height'])<=2160:continue
            if type(f.get('size')) is not int or not 0<f['size']<=1_000_000_000 or f.get('storage')!=0:continue
            try:
                checked_url(f.get('playlistUrl'),host,root+UUID+r'-[0-9]+\.m3u8')
                checked_url(f.get('fileUrl'),host,root+UUID+r'-[0-9]+-fragmented\.mp4')
            except (Reject,ValueError,TypeError):continue
            candidates.append((min(f['width'],f['height']),f,h))
    if not candidates:raise Reject('no explicit local video-only representation/hash metadata')
    _,f,h=max(candidates,key=lambda x:x[0]);return f,h

def verify_manifest(manifest,hashes,f):
    if not isinstance(hashes,dict):raise Reject('bad SHA metadata')
    basename=urllib.parse.urlsplit(f['fileUrl']).path.rsplit('/',1)[1]
    entries=hashes.get(basename)
    if not isinstance(entries,dict):raise Reject('no hashes for exact representation')
    lines=manifest.strip().splitlines()
    if not lines or lines[0]!='#EXTM3U' or '#EXT-X-ENDLIST' not in lines:raise Reject('not finalized VOD')
    if any(x.startswith(('#EXT-X-KEY','#EXT-X-SESSION-KEY','#EXT-X-STREAM-INF','#EXT-X-MEDIA:','#EXT-X-DISCONTINUITY')) for x in lines):raise Reject('unsupported manifest')
    end=0;pending=None;ranges=0;mapped=False
    for line in lines[1:]:
        if line.startswith('#EXT-X-MAP:'):
            m=re.fullmatch(r'#EXT-X-MAP:URI="([^"]+)",BYTERANGE="([0-9]+)@0"',line)
            if mapped or not m or m[1]!=basename:raise Reject('bad initialization metadata')
            end=int(m[2]);mapped=True
            if not 0<end<1_000_000:raise Reject('bad init size')
        elif line.startswith('#EXT-X-BYTERANGE:'):
            m=re.fullmatch(r'#EXT-X-BYTERANGE:([0-9]+)@([0-9]+)',line)
            if not m or pending is not None or not mapped:raise Reject('implicit/bad byte range')
            n,start=map(int,m.groups())
            if start!=end or not 0<n<=20_000_000:raise Reject('range gap/overlap/size')
            pending=(start,start+n-1)
        elif line and not line.startswith('#'):
            if line!=basename or pending is None:raise Reject('unexpected media object')
            x,y=pending
            if not re.fullmatch(r'[a-f0-9]{64}',str(entries.get(f'{x}-{y}',''))):raise Reject('missing segment SHA256')
            end=y+1;pending=None;ranges+=1
    if not mapped or pending is not None or ranges<3 or end!=f['size']:raise Reject('incomplete manifest')
    return ranges

def discover(*,now=None,approved=None,excluded=None,index_get=fetch_json,detail_get=fetch_json,raw_get=fetch):
    now=now or datetime.now(timezone.utc); approved=APPROVED_CHANNELS if approved is None else approved
    excluded=set(excluded or []);counts=Counter();seen=set();rejected=[];inventory=[];query_results=[];calls=0
    for category,queries in QUERIES.items():
        for q in queries:
            params=[('search',q),('startDate',(now-timedelta(days=30)).isoformat()),('languageOneOf','en'),('count','12'),('sort','-publishedAt')]+[('licenceOneOf',str(i)) for i in LICENSES]
            url='https://'+INDEX+'/api/v1/search/videos?'+urllib.parse.urlencode(params)
            try:d=index_get(url,INDEX,r'/api/v1/search/videos',800_000,query=True)
            except Exception:
                counts[category+':query unavailable']+=1;query_results.append({'category':category,'query':q,'status':'unavailable','endpoint':url});continue
            rows=d.get('data') if isinstance(d,dict) else None
            if not isinstance(rows,list) or len(rows)>12:counts[category+':malformed query']+=1;continue
            counts[category+':indexed']+=len(rows);query_results.append({'category':category,'query':q,'status':'indexed','rows':len(rows),'endpoint':url})
            for item in rows:
                uid=item.get('uuid') if isinstance(item,dict) else None
                if isinstance(uid,str) and ((category,uid) in seen or uid in excluded):continue
                if isinstance(uid,str):seen.add((category,uid))
                try:
                    ident=prelim(item,category,now);host,account,channel=ident
                    ev=approved.get(ident)
                    if not isinstance(ev,dict) or category not in ev.get('categories',[]) or not isinstance(ev.get('ownership_evidence'),str) or not ev['ownership_evidence'].startswith('https://'):
                        raise Reject('uploader not independently verified')
                    if calls>=8:raise Reject('detail budget exhausted')
                    calls+=1
                    detail_url='https://'+host+'/api/v1/videos/'+uid
                    detail=detail_get(detail_url,host,r'/api/v1/videos/'+UUID,500_000)
                    if detail.get('uuid')!=uid or prelim(detail,category,now)!=ident or detail.get('isLocal') is not True or detail.get('downloadEnabled') is not True:
                        raise Reject('authoritative origin mismatch/download disabled')
                    ch=detail.get('channel',{});owner=ch.get('ownerAccount',{})
                    if ch.get('isLocal') is not True or owner.get('name')!=account or owner.get('host')!=host:raise Reject('channel owner mismatch')
                    original=detail.get('originallyPublishedAt')
                    if not original:raise Reject('original publication not declared')
                    dates=re.findall(r'(?i)\b(?:recorded|filmed|streamed|event date)\s*(?:on|:) ?\s*(\d{4}-\d{2}-\d{2})\b',detail['description'])
                    if len(set(dates))!=1 or not fresh(stamp(dates[0]+'T00:00:00Z'),now):raise Reject('missing/unconfirmed fresh recording date')
                    f,h=representation(detail,host,uid);root=r'/static/streaming-playlists/hls/'+uid+r'/'
                    m=raw_get(f['playlistUrl'],host,root+UUID+r'-[0-9]+\.m3u8',200_000,('application/vnd.apple.mpegurl','application/x-mpegurl')).decode('utf8','strict')
                    hashes=detail_get(h,host,root+UUID+r'-segments-sha256\.json',1_000_000)
                    ranges=verify_manifest(m,hashes,f)
                    inventory.append({'category':category,'uuid':uid,'title':detail['name'][:160],'source_page':detail['url'],'source_api':detail_url,
                      'publisher':account,'license':LICENSES[field(detail,'licence')],'ownership_evidence':ev['ownership_evidence'],
                      'original_publication':original,'publisher_recording_date':dates[0],'height':f['height'],'sha256_declared_segments':ranges,
                      'discovery_only':True,'render_eligible':False,'blocker':'Independently review exact rights, recording date, content, story, and source bytes before accessing media.'})
                    counts[category+':metadata_ready']+=1
                except Reject as e:
                    counts[category+':'+str(e)]+=1
                    if len(rejected)<96 and isinstance(item,dict):rejected.append({'category':category,'uuid':str(uid)[:50],'title':str(item.get('name',''))[:160],'reason':str(e)})
                except (ValueError,TypeError,KeyError,AttributeError,OSError,http.client.HTTPException,UnicodeError):
                    counts[category+':metadata malformed/unavailable']+=1
    return {'research_only':True,'render_eligible_count':0,'sources':inventory,'counts':dict(counts),
      'queries':query_results,'rejected':rejected,'approved_channel_count':len(approved),'detail_calls':calls}

def refresh(state,api,warnings):
    cache=state.get('peertube_inventory',{})
    if cache.get('version')!=VERSION or time.time()-cache.get('checked_at',0)>=3600:
        # Suppress previously rejected item IDs from this discovery route.
        excluded=list(dict.fromkeys([x for x in cache.get('rejected_ids',[]) if isinstance(x,str)]+[r['uuid'] for r in cache.get('rejected',[]) if isinstance(r,dict) and isinstance(r.get('uuid'),str)]))[-500:]
        cache={'version':VERSION,'checked_at':time.time(),**discover(excluded=excluded)}
        cache['rejected_ids']=list(dict.fromkeys(excluded+[r['uuid'] for r in cache['rejected'] if isinstance(r.get('uuid'),str)]))[-500:]
        state['peertube_inventory']=cache
    api.atomic_json(api.OUTPUT/'research'/'peertube-inventory.json',cache)
    return cache

if __name__=='__main__':print(json.dumps(discover(),indent=2))
