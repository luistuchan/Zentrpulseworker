"""DVIDS sports source inbox: bounded official metadata only, never media bytes.

Discovery does not confer publication or music rights. Only an independently
reviewed action-story catalog recipe may be passed to the existing renderer.
"""
from datetime import datetime, timezone, timedelta
from html import unescape
from html.parser import HTMLParser
import os
import re
import time
from urllib.parse import urlencode, urlsplit
import xml.etree.ElementTree as ET

RSS = 'https://www.dvidshub.net/rss/video'
SEARCH = 'https://api.dvidshub.net/search'
# Recent actual sports event pages inspected on Dec 28. They are metadata
# bootstrap leads, NOT pre-cleared media or approved editorial recipes.
SEED_PAGES = (
    'https://www.dvidshub.net/video/1033325/127th-army-navy-game-b-roll',
    'https://www.dvidshub.net/video/1033494/army-navy-game-2026-b-roll-package',
    'https://www.dvidshub.net/video/1032969/army-navy-week-boxing-match-b-roll',
    'https://www.dvidshub.net/video/1032258/marne-week-2026-basketball-tournament-b-roll',
)
SPORT = re.compile(r'\b(?:football|basketball|baseball|softball|soccer|volleyball|hockey|boxing|wrestling|rugby|tennis|swimming|skating|skiing|surfing|marathon|track and field)\b', re.I)
# Do not confuse a shout-out or promotional package with footage of competition.
FILLER = re.compile(r'\b(?:shout[- ]?out|greetings?|promo(?:tional)?|pep rally|flyover|fly over|static displays?|fitness test|physical training|practice|workout|drill|rehearsal)\b', re.I)
ACTION = re.compile(r'\b(?:game|match|tournament|finals?|championship|race|compete[ds]?|competition|wins?|won|victory|scores?|scored|touchdown|goal|buzzer[- ]beater|knockout)\b', re.I)
# Require an affirmative *source-level* statement, not “no audio?” player UI.
SILENCE = re.compile(r'\b(?:no audio|no sound|no soundtrack|silent footage|silent b[- ]roll|no music|music[- ]free)\b(?!\s*\?)', re.I)
MUSIC = re.compile(r'\b(?:music by|soundtrack by|background music|live music|performance by|music video|band performs?|anthem|concert|music added)\b', re.I)


def item_id(url):
    try:
        p = urlsplit(str(url))
        m = re.fullmatch(r'/video/(\d{1,10})/[a-z0-9-]+', p.path)
        if p.scheme == 'https' and p.netloc == 'www.dvidshub.net' and not p.query and not p.fragment and m:
            return m[1]
    except ValueError:
        pass
    return None


class ItemPage(HTMLParser):
    def __init__(self):
        super().__init__(); self.meta = {}; self.cells = []; self._cell = None; self._rights = None; self.public_domain = False; self.source_links = []
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'meta' and attrs.get('property','').startswith('og:'):
            self.meta[attrs['property']] = attrs.get('content','')
        if tag == 'td': self._cell = []
        if tag == 'h4' and 'public-domain' in attrs.get('class','').split(): self._rights = []
        if tag == 'source' and attrs.get('type','').startswith('video/mp4'):
            self.source_links.append(attrs.get('src',''))
    def handle_data(self, data):
        if self._cell is not None: self._cell.append(data)
        if self._rights is not None: self._rights.append(data)
    def handle_endtag(self, tag):
        if tag == 'td' and self._cell is not None:
            self.cells.append(' '.join(''.join(self._cell).split())); self._cell = None
        if tag == 'h4' and self._rights is not None:
            self.public_domain |= ''.join(self._rights).strip().upper() == 'PUBLIC DOMAIN'
            self._rights = None


def sport_action(title, description=''):
    return bool((SPORT.search(title) or re.search(r'\bArmy[- ]Navy\s+Game\b',title,re.I)) and ACTION.search(title+' '+description) and not FILLER.search(title))


def parse_item(url, raw, *, today=None):
    """Return metadata for a real, recent sports event only; no audio acquisition."""
    today = today or datetime.now(timezone.utc).date()
    ident = item_id(url)
    if not ident: return None
    page = ItemPage(); page.feed(raw.decode('utf-8',errors='replace'))
    title = page.meta.get('og:title',''); desc = page.meta.get('og:description','')
    fields = {}
    for i, k in enumerate(page.cells[:-1]):
        if k in ('Date Taken:','Video ID:','Filename:','Category:','Length:'):
            fields[k] = page.cells[i+1]
    if page.meta.get('og:url') != url or fields.get('Video ID:') != ident or not sport_action(title,desc): return None
    try:
        recorded = datetime.strptime(fields['Date Taken:'],'%m.%d.%Y').date()
        age = (today-recorded).days
    except (ValueError,KeyError): return None
    if not 0 <= age <= 30: return None
    file_id = fields.get('Filename:','')
    expected = f'/video/{recorded:%y%m}/{file_id}/{file_id}'
    sources = []
    for link in page.source_links:
        p = urlsplit(link)
        if (re.fullmatch(r'DOD_\d+',file_id) and p.scheme == 'https' and p.netloc == 'd34w7g4gy10iej.cloudfront.net'
            and re.fullmatch(re.escape(expected)+r'(?:-\d+x\d+-\d+k)?\.mp4',p.path) and not p.query and not p.fragment):
            sources.append(link)
    if not sources or not page.public_domain: status = 'rights_or_source_unverified'
    elif not SILENCE.search(title+' '+desc) or MUSIC.search(title+' '+desc): status = 'audio_unverified_do_not_fetch'
    else: status = 'source_silent_metadata_review_required'
    return {'video_id':ident,'title':title[:180],'event_date':recorded.isoformat(),'source_page':url,
            'source_urls':sources[:2], 'public_domain_item':page.public_domain,
            'audio_status':status,'production_eligible':False}


def rss_pages(raw):
    root = ET.fromstring(raw)
    for item in root.findall('./channel/item')[:20]:
        url = (item.findtext('link') or '').strip()
        title = item.findtext('title') or ''
        description = re.sub(r'<[^>]*>',' ',item.findtext('description') or '')
        if item_id(url) and sport_action(title,description): yield url


def api_pages(api, key, today):
    # A future user-owned DVIDS public API key may increase reach. No signup,
    # credentials discovery, third-party scraping or endpoint bypass occurs.
    # Query parameters documented on https://api.dvidshub.net/docs/search_api.
    for term in ('football','basketball','boxing'):
        params={'api_key':key,'q':term,'type':'video','category':'B-Roll','hd':1,'max_results':8,
                'sort':'date','sortdir':'desc','from_date':(today-timedelta(days=30)).isoformat()+'T00:00:00Z'}
        data=api.json_http(SEARCH+'?'+urlencode(params),limit=300_000,retries=0)
        for item in data.get('results',[])[:8]:
            if not isinstance(item,dict): continue
            url=item.get('url',''); title=item.get('title',''); desc=item.get('short_description','')
            if item_id(url) and sport_action(title,desc): yield url


def scan(api, *, deadline=None, today=None, seed_pages=SEED_PAGES):
    """Source inventory only; bounded retries, current event date, exact page rights.

    Returns verified *metadata* status and URLs. Even affirmative audio metadata
    does not make a clip editorially adequate. No source MP4 is ever requested.
    """
    today=today or datetime.now(timezone.utc).date()
    report={'feed_status':'not_checked','api_status':'api_key_not_configured','items':[]}
    paths=[]
    def allowed(): return deadline is None or time.monotonic() < deadline
    if not allowed(): return report
    try:
        raw,final,kind=api.http(RSS,limit=200_000,retries=0)
        if final!=RSS: raise ValueError('unexpected RSS redirect')
        paths.extend(rss_pages(raw)); report['feed_status']='checked'
    except (api.Hold,api.Wait,ET.ParseError,ValueError,TypeError,OSError): report['feed_status']='unavailable'
    key=os.getenv('DVIDS_API_KEY','')
    if key.startswith('key-') and allowed():
        # At most 3 supported API calls; exact item pages reverify everything.
        try: paths.extend(api_pages(api,key,today)); report['api_status']='checked'
        except (api.Hold,api.Wait,ValueError,TypeError,OSError): report['api_status']='unavailable'
    # Reserve known event pages for bootstrap when feed has no sports. New
    # metadata always gets first place. Stale seeds are retired by item date.
    paths.extend(seed_pages)
    unique=list(dict.fromkeys(url for url in paths if item_id(url)))[:6]
    report['discovered_pages']=len(unique)
    for url in unique:
        if not allowed(): break
        try:
            raw,final,kind=api.http(url,limit=250_000,retries=0)
            if final!=url or 'html' not in kind.lower(): continue
            result=parse_item(url,raw,today=today)
            if result: report['items'].append(result)
        except (api.Hold,api.Wait,ValueError,TypeError,OSError): continue
    return report
