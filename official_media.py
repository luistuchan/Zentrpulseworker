"""Original public-domain political source inventory; never download on metadata alone.

The White House library provides VideoObject identifiers; match them to the
Commons file metadata, NOT to a search result title alone. This discovers an
actual original-file URL and date while leaving audio and editorial approval
to the existing reviewed-exchange route.
"""
import html
import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urlsplit, urlunsplit, urlencode, parse_qs, unquote
import time

import public_media

LIBRARY = 'https://www.whitehouse.gov/videos/'
COMMONS_API = 'https://commons.wikimedia.org/w/api.php'
VERSION = 1
LIMIT = 12


class StructuredData(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.buffer = []
        self.documents = []

    def handle_starttag(self, tag, attrs):
        if tag == 'script' and dict(attrs).get('type') == 'application/ld+json':
            self.active = True
            self.buffer = []

    def handle_data(self, data):
        if self.active:
            self.buffer.append(data)

    def handle_endtag(self, tag):
        if tag == 'script' and self.active:
            self.active = False
            try:
                self.documents.append(json.loads(''.join(self.buffer)))
            except ValueError:
                pass


def objects(x):
    if isinstance(x, dict):
        if x.get('@type') == 'VideoObject':
            yield x
        for value in x.values():
            yield from objects(value)
    elif isinstance(x, list):
        for value in x:
            yield from objects(value)


def video_id(url):
    try:
        p = urlsplit(url)
        if p.scheme == 'https' and p.hostname in ('youtube.com', 'www.youtube.com'):
            value = parse_qs(p.query).get('v', [''])[0] if p.path == '/watch' else p.path.removeprefix('/embed/')
            if re.fullmatch(r'[A-Za-z0-9_-]{11}', value):
                return value
    except (ValueError, TypeError):
        pass
    return None


def official_events(raw, *, today=None):
    parsed = StructuredData()
    parsed.feed(raw.decode(errors='replace') if isinstance(raw, bytes) else raw)
    result, seen = [], set()
    for doc in parsed.documents:
        for item in objects(doc):
            title, page, uploaded = item.get('name'), item.get('url'), item.get('uploadDate')
            ident = video_id(item.get('contentUrl', ''))
            if not ident or ident in seen or not isinstance(title, str) or not isinstance(page, str):
                continue
            p = urlsplit(page)
            age = public_media.date_age(uploaded, today=today)
            if (p.scheme != 'https' or p.netloc != 'www.whitehouse.gov'
                    or not re.fullmatch(r'/videos/[a-z0-9-]+/', p.path)
                    or p.query or p.fragment or age is None or age > 30):
                continue
            # Raw remarks, exchanges, and briefings only; promotional montages,
            # entertainment performances, and music videos are not raw sources.
            if not re.search(r'\b(?:participates? in|remarks|press briefing|press conference|gaggle|roundtable|speaks|questions)\b', title, re.I):
                continue
            if public_media.known_soundtrack_or_repost(title, item.get('description', '')):
                continue
            if re.search(r'\b(?:concert|music|tribute|montage|highlight reel|yule log|dance|music video|ai.generated)\b',title,re.I):
                continue
            seen.add(ident)
            result.append({'official_video_id': ident, 'title': title, 'official_url': page, 'official_published_at': uploaded})
    return result[:LIMIT]


def text(meta, key):
    return html.unescape(re.sub(r'<[^>]*>', '', str(meta.get(key, {}).get('value','')))).strip()


def match_file(event, page, *, today=None):
    infos = page.get('imageinfo', [])
    if not infos:
        return None
    info = infos[0]
    meta = info.get('extmetadata', {})
    credit = html.unescape(str(meta.get('Credit', {}).get('value', '')))
    ids = {video_id(x) for x in re.findall(r'https://[^"\s<>]+', credit)}
    if event['official_video_id'] not in ids:
        return None
    date = text(meta, 'DateTimeOriginal')
    age = public_media.date_age(date, today=today)
    pubage = public_media.date_age(event['official_published_at'], today=today)
    if (age is None or pubage is None or age > 30 or abs(age-pubage)>1
            or text(meta, 'Artist').lower() != 'the white house'
            or text(meta, 'LicenseShortName').lower() != 'public domain'
            or 'Executive Office of the President files' not in text(meta, 'Categories').split('|')
            or public_media.known_soundtrack_or_repost(event['title'], text(meta,'ImageDescription'))):
        return None
    url, attribution = urlsplit(info.get('url','')), urlsplit(info.get('descriptionurl',''))
    if (url.scheme != 'https' or url.netloc != 'upload.wikimedia.org'
            or not re.fullmatch(r'/wikipedia/commons/[a-f0-9]/[a-f0-9]{2}/[^/]+\.webm', url.path)
            or attribution.scheme != 'https' or attribution.netloc != 'commons.wikimedia.org'
            or not attribution.path.startswith('/wiki/File:')
            or unquote(attribution.path.removeprefix('/wiki/File:')) != unquote(url.path.rsplit('/',1)[-1])
            or info.get('mime') != 'video/webm' or not 0 < info.get('size',0) <= 2_000_000_000):
        return None
    return {**event, 'recorded_on':date, 'source_url':urlunsplit((url.scheme,url.netloc,url.path,'','')),
            'attribution_url':urlunsplit((attribution.scheme,attribution.netloc,attribution.path,'','')),
            'provider':'White House original file discovery', 'source_size_bytes':info['size'],
            'duration_seconds':info.get('duration'), 'upstream_sha1':info.get('sha1'),
            'source_content_verified':'official video ID, creator, original date, and public-domain metadata match',
            'status':'REVIEW_PENDING', 'reason':'Review exact audio and editorial excerpt before approved ingestion',
            'research_only':True, 'curated_category':'president'}


def discover(api, *, today=None):
    raw, final, _ = api.http(LIBRARY, limit=1_000_000, retries=0)
    if final != LIBRARY:
        return []
    events = official_events(raw, today=today)
    if not events:
        return []
    titles = []
    for e in events:
        titles.append('File:'+e['title']+'.webm')
        d = datetime.fromisoformat(e['official_published_at'].replace('Z','+00:00'))
        titles.append('File:'+e['title']+', '+d.strftime('%b.')+' '+str(d.day)+', '+str(d.year)+'.webm')
    query = urlencode({'action':'query','titles':'|'.join(dict.fromkeys(titles)),'prop':'imageinfo',
                      'iiprop':'url|mime|size|sha1|extmetadata','format':'json','formatversion':2})
    data = api.json_http(COMMONS_API+'?'+query,retries=0,limit=2_000_000)
    matched = []
    for event in events:
        for page in data.get('query',{}).get('pages',[]):
            candidate = match_file(event,page,today=today)
            if candidate:
                matched.append(candidate)
                break
    return matched


def refresh(state, api, warnings):
    cache = state.get('official_media_inventory', {})
    if cache.get('version') != VERSION or time.time()-cache.get('checked_at',0)>=1800:
        try:
            items = discover(api)
            cache = {'version':VERSION,'checked_at':time.time(),'items':items}
        except (api.Hold,api.Wait,ValueError,TypeError):
            warnings.append('Official source inventory temporarily unavailable')
            # Keep recent verified matches during a metadata outage.
            cache = {'version':VERSION,'checked_at':time.time()-1200,'items':cache.get('items',[])}
        state['official_media_inventory'] = cache
    used = {j.get('media',{}).get('official_video_id') for j in state.get('jobs',{}).values()}
    used_urls = {j.get('media',{}).get('source_url') for j in state.get('jobs',{}).values()}
    leads = [x for x in cache['items'] if public_media.date_age(x.get('recorded_on')) is not None
             and public_media.date_age(x['recorded_on'])<=30
             and x['official_video_id'] not in used and x['source_url'] not in used_urls]
    api.atomic_json(api.OUTPUT/'research'/'official-media-inventory.json',
                    {'checked_at':cache['checked_at'],'review_pending':len(leads),'sources':leads})
    print('Official original footage inventory: '+json.dumps({'review_pending':len(leads),'research_only':True}))
    return leads
