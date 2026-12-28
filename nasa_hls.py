"""First-party NASA+ recorded mission streams, public metadata only.

A NASA+ page must explicitly link a NASA television VOD manifest and original
event ID. Parsing playlists never downloads segments or approves a source.
Only an exact reviewed staged mission excerpt may be admitted to production.
"""
import hashlib
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit, urljoin, urlencode
from datetime import datetime, timezone

NASA_PLUS='https://plus.nasa.gov/'
EVENTS=NASA_PLUS+'scheduled-events/'
GUIDELINES='https://www.nasa.gov/nasa-brand-center/images-and-media/'
HOST='ntv1.akamaized.net'
MASTER=r'/hls/live/\d+/[a-zA-Z0-9_-]+/master[.]m3u8'


class EventPage(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.streams=[]
        self.meta={}
        self.links=[]

    def handle_starttag(self,tag,attrs):
        d=dict(attrs)
        if tag=='meta' and d.get('property') and d.get('content'):
            self.meta[d['property']]=d['content']
        if tag=='a' and d.get('href'):
            self.links.append(urljoin(NASA_PLUS,d['href']))
        if d.get('data-fallback-url') and d.get('data-video-url'):
            self.streams.append((d['data-fallback-url'],d['data-video-url']))


def safe_master(url):
    p=urlsplit(url)
    return p.scheme=='https' and p.netloc==HOST and not p.query and not p.fragment and bool(re.fullmatch(MASTER,p.path))


def event_metadata(raw, url):
    p=urlsplit(url)
    if p.scheme!='https' or p.netloc!='plus.nasa.gov' or p.query or p.fragment or not re.fullmatch(r'/scheduled-video/[a-z0-9-]+/',p.path):
        return None
    doc=EventPage();doc.feed(raw.decode(errors='replace') if isinstance(raw,bytes) else raw)
    title=doc.meta.get('og:title','')
    if not re.search(r'\b(?:spacewalk|docking|undocking|launch|spacecraft|rocket rollout)\b',title,re.I):
        return None
    for master,video in doc.streams:
        v=urlsplit(video)
        if not safe_master(master) or v.scheme!='https' or v.netloc!='www.youtube.com' or not re.fullmatch(r'/live/[A-Za-z0-9_-]{11}',v.path):
            continue
        return {'official_url':url,'official_video_id':v.path.split('/')[-1],
                'title':title,'stream_master':master,'description':doc.meta.get('og:description',''),
                'updated':doc.meta.get('og:updated_time','')}
    return None


def vod_variant(master, raw):
    if not safe_master(master):return None
    text=raw.decode(errors='strict') if isinstance(raw,bytes) else raw
    if not text.startswith('#EXTM3U'):return None
    lines=text.splitlines()
    for i,line in enumerate(lines[:-1]):
        if line.startswith('#EXT-X-STREAM-INF:') and 'RESOLUTION=1920x1080' in line and lines[i+1]=='master_1080.m3u8':
            return urljoin(master,lines[i+1])
    return None


def parse_vod(url, raw):
    p=urlsplit(url)
    if p.scheme!='https' or p.netloc!=HOST or p.query or p.fragment or not re.fullmatch(MASTER.replace('master[.]','master_1080[.]'),p.path):
        return None
    text=raw.decode(errors='strict') if isinstance(raw,bytes) else raw
    if not (text.startswith('#EXTM3U') and '#EXT-X-PLAYLIST-TYPE:VOD' in text and '#EXT-X-ENDLIST' in text):
        return None
    segs=[];seen=set();start=0.
    for d,name in re.findall(r'#EXTINF:([0-9.]+),\s*\n(master_1080_[0-9]+[.]ts)\s*(?=\n|$)',text):
        d=float(d)
        if not 0<d<=15 or name in seen:return None
        seen.add(name)
        segs.append({'name':name,'start':round(start,5),'duration':d});start+=d
    # Reject any missing, remotely referenced, encrypted or malformed segment.
    if len(segs)!=text.count('#EXTINF:') or not segs or len(segs)>5000 or '#EXT-X-KEY:' in text:return None
    if not all(int(re.search(r'(\d+)[.]ts$',seg['name']).group(1))==i+1 for i,seg in enumerate(segs)):return None
    return {'duration_seconds':round(start,5),'manifest_sha256':hashlib.sha256(raw if isinstance(raw,bytes) else raw.encode()).hexdigest(),'segments':segs}


def matching_segments(vod, a, b):
    if not 0<=a<b<=vod['duration_seconds'] or b-a>30:return []
    return [x['name'] for x in vod['segments'] if x['start']<b and x['start']+x['duration']>a]


def reverify(record,api):
    raw,final,_=api.http(record['official_url'],limit=1_000_000,retries=0)
    page=event_metadata(raw,final)
    if not page or final!=record['official_url'] or any(page[k]!=record[k] for k in ('official_video_id','stream_master')):return False
    # A completed mission has a separate dated authoritative report about the
    # same event; updated time alone never proves a recording date.
    raw,final,_=api.http(record['facts_source'],limit=1_000_000,retries=0)
    if final!=record['facts_source'] or record['recorded_on'].replace('-','/') not in final or record['event_title'].lower() not in raw.decode(errors='replace').lower():return False
    raw,final,_=api.http(record['stream_master'],limit=128_000,retries=0)
    variant=vod_variant(final,raw)
    if final!=record['stream_master'] or variant!=record['source_url']:return False
    raw,final,_=api.http(variant,limit=1_000_000,retries=0)
    vod=parse_vod(final,raw)
    if final!=variant or not vod:return False
    a,b=record['absolute_source_range']['start'],record['absolute_source_range']['end']
    return (vod['manifest_sha256']==record['upstream_manifest_sha256'] and abs(vod['duration_seconds']-record['duration_seconds'])<.01 and matching_segments(vod,a,b)==record['source_segments']
        and all(matching_segments(vod,x['absolute_source_range']['start'],x['absolute_source_range']['end'])==x['source_segments'] for x in record.get('visual_cutaways',[])))


def recent_event_links(items,*,today=None):
    today=today or datetime.now(timezone.utc).date()
    urls=[]
    for item in items if isinstance(items,list) else []:
        if not isinstance(item,dict):continue
        url=item.get('link','')
        title=item.get('title',{}).get('rendered','')
        try:age=(today-datetime.fromisoformat(item['modified']).date()).days
        except (ValueError,KeyError,TypeError):continue
        if not 0<=age<=14:continue  # updated date is a discovery hint only
        if re.fullmatch(r'https://plus[.]nasa[.]gov/scheduled-video/[a-z0-9-]+/',url) and re.search(r'\b(?:spacewalk|docking|undocking|launch|spacecraft|rocket rollout)\b',title,re.I):
            urls.append(url)
    return list(dict.fromkeys(urls))[:5]


def discover(api):
    # Official WordPress REST collection is public, explicitly advertised by
    # NASA+'s /wp-json index. The HTML calendar omits completed events.
    url=NASA_PLUS+'wp-json/wp/v2/scheduled_video?'+urlencode({'per_page':12,'orderby':'modified','order':'desc','_fields':'link,modified,date,title,slug'})
    try:
        urls=recent_event_links(api.json_http(url,retries=0,limit=500_000))
    except (api.Hold,api.Wait,ValueError,TypeError):
        urls=[]
    matches=[]
    for url in urls:
        try:
            raw,final,_=api.http(url,limit=1_000_000,retries=0)
            event=event_metadata(raw,final)
            if final!=url or not event:continue
            raw,final,_=api.http(event['stream_master'],limit=128_000,retries=0)
            variant=vod_variant(final,raw)
            if final!=event['stream_master'] or not variant:continue
            raw,final,_=api.http(variant,limit=1_000_000,retries=0)
            vod=parse_vod(final,raw)
            if final!=variant or not vod:continue
            matches.append({**event,'source_url':variant,'duration_seconds':vod['duration_seconds'],'upstream_manifest_sha256':vod['manifest_sha256'],'segment_count':len(vod['segments']),'research_only':True,'status':'REVIEW_PENDING','reason':'Match dated official report and independently review exact original speech/action range.'})
        except (api.Hold,api.Wait,ValueError,TypeError):
            continue
    return matches
