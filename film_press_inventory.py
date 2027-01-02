"""First-party Film Independent/Blender official metadata inventory only.
No media bytes, no asset links followed, no accounts/authorization, no render queue.
"""
from datetime import datetime,timezone,timedelta
from html.parser import HTMLParser
from urllib.parse import urljoin,urlsplit
from urllib.robotparser import RobotFileParser
import re,time
import urllib.request
from urllib.error import HTTPError

VERSION=1
TTL=6*3600
UA='ZentrPulseMetadata/1.0'
FI='https://www.filmindependent.org'
FI_INDEX=FI+'/press/film-independent-press-releases/'
BLENDER='https://studio.blender.org'
BLENDER_BLOG=BLENDER+'/blog/'
BLENDER_TERMS=BLENDER+'/terms-and-conditions/'
ALLOWED_FIXED={FI+'/robots.txt',BLENDER+'/robots.txt',FI_INDEX,BLENDER_BLOG,BLENDER_TERMS}
MEDIA_EXT=re.compile(r'\.(?:mp4|mov|m4v|webm|m3u8|mpd|mp3|wav|aac|flac|zip|pdf)(?:$|[?#])',re.I)
class Hold(ValueError):pass
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*a,**kw):raise Hold('redirect forbidden')

def permitted_url(url):
    if not isinstance(url,str) or len(url)>1000:return False
    p=urlsplit(url)
    if p.query or p.fragment or p.scheme!='https':return False
    return url in ALLOWED_FIXED or (p.netloc=='www.filmindependent.org' and bool(re.fullmatch(r'/press-releases/[a-z0-9-]{5,220}/',p.path)))

def read_http(url,limit=750_000):
    if not permitted_url(url):raise Hold('not a permitted official metadata URL')
    opener=urllib.request.build_opener(NoRedirect())
    with opener.open(urllib.request.Request(url,headers={'User-Agent':UA,'Accept':'text/plain' if url.endswith('/robots.txt') else 'text/html','Accept-Encoding':'identity'}),timeout=6) as response:
        mime=response.headers.get('Content-Type','').split(';')[0].lower()
        expected='text/plain' if url.endswith('/robots.txt') else 'text/html'
        if response.status!=200 or response.geturl()!=url or mime!=expected or response.headers.get('Content-Encoding','identity')!='identity':raise Hold('unexpected status/origin/MIME')
        n=response.headers.get('Content-Length')
        if n and (not n.isdigit() or int(n)>limit):raise Hold('metadata too large')
        raw=response.read(limit+1)
        if len(raw)>limit:raise Hold('metadata too large')
        return raw

def robots(fetch,origin):
    url=origin+'/robots.txt'
    try:raw=fetch(url,limit=128_000).decode('utf8','strict')
    except Exception as e:raise Hold('robots unavailable; fail closed') from e
    if not raw.strip() or '<html' in raw.lower() or not re.search(r'^\s*user-agent\s*:',raw,re.I|re.M):raise Hold('robots ambiguous; fail closed')
    parser=RobotFileParser(url);parser.parse(raw.splitlines())
    return parser

def get(fetch,r,url):
    if not permitted_url(url) or not r.can_fetch(UA,url):raise Hold('robots disallow metadata URL')
    # Explicit crawl delay/rate limit greater than our bounded one-shot poll:
    # do not poll rather than ignore publisher constraints.
    if r.crawl_delay(UA) or r.request_rate(UA):raise Hold('publisher rate constraint requires manual review')
    return fetch(url)

class Page(HTMLParser):
    """Limited structural HTML metadata. Never evaluate scripts or follow links."""
    def __init__(self):
        super().__init__(convert_charrefs=True);self.tokens=[];self.anchors=[];self.headings=[];self.suppressed=0;self.h=None;self.a=None
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag in ('script','style','noscript'):self.suppressed+=1;return
        if self.suppressed:return
        if tag in ('h1','h2','h3','h4'):
            self.h={'tag':tag,'index':len(self.tokens),'text':[]}
        if tag=='a':self.a={'href':a.get('href',''),'index':len(self.tokens),'text':[]}
    def handle_endtag(self,tag):
        if tag in ('script','style','noscript'):
            self.suppressed=max(0,self.suppressed-1);return
        if self.suppressed:return
        if self.h and tag==self.h['tag']:
            self.h['text']=' '.join(self.h['text']);self.headings.append(self.h);self.h=None
        if tag=='a' and self.a:
            self.a['text']=' '.join(self.a['text']);self.anchors.append(self.a);self.a=None
    def handle_data(self,data):
        if self.suppressed:return
        s=' '.join(data.split())
        if not s:return
        self.tokens.append(s)
        if self.h:self.h['text'].append(s)
        if self.a:self.a['text'].append(s)

def parse(raw):
    if not isinstance(raw,bytes) or len(raw)>750_000:raise Hold('metadata invalid')
    p=Page();p.feed(raw.decode('utf8','strict'));return p

def fresh(value,now):return now.date()-timedelta(days=30)<=value.date()<=now.date()
def fi_rows(raw,now):
    p=parse(raw);rows=[]
    if not any(h['tag']=='h1' and h['text']=='Press Releases' for h in p.headings):raise Hold('press index structure changed')
    heads=[h for h in p.headings if h['tag']=='h2']
    for i,h in enumerate(heads):
        end=heads[i+1]['index'] if i+1<len(heads) else len(p.tokens)
        segment=' '.join(p.tokens[h['index']:end]);m=re.search(r'Posted On:\s*([A-Za-z]+ \d{1,2}, \d{4})',segment)
        if not m:continue
        try:d=datetime.strptime(m[1],'%B %d, %Y')
        except ValueError:continue
        if not fresh(d,now):continue
        a=[x for x in p.anchors if h['index']<=x['index']<end]
        articles=[urljoin(FI,x['href']) for x in a if x['text'].strip().lower()=='read more' and permitted_url(urljoin(FI,x['href'])) and '/press-releases/' in urljoin(FI,x['href'])]
        if len(set(articles))!=1:continue
        assets=[]
        for x in a:
            if x['text'].strip().lower()!='download':continue
            u=urlsplit(urljoin(FI,x['href']))
            if u.scheme!='https' or u.username or u.password:continue
            if u.path.lower().endswith('.pdf'):assets.append('PDF')
            elif MEDIA_EXT.search(u.path):assets.append('media/archive type unverified')
            else:assets.append('unknown download type')
        rows.append({'category':'movies','publisher':'Film Independent','title':h['text'][:170],
            'official_index':FI_INDEX,'source_page':articles[0],'publisher_item_date':d.date().isoformat(),
            'listed_assets':assets,'date_basis':'press announcement, not recording date',
            'discovery_only':True,'render_eligible':False,'blocker':'No exact authorized fresh video-only footage established'})
    return rows[:3]

def fi_article(row,raw):
    p=parse(raw)
    if not any(h['tag']=='h1' and h['text']==row['title'] for h in p.headings):raise Hold('exact article title mismatch')
    # Public external viewing metadata is a lead, not a license. Never resolve
    # frame.io redirects, social posts, S3 PDFs, video/media/download asset URLs.
    types=set()
    for a in p.anchors:
        u=urlsplit(urljoin(FI,a['href']));host=u.hostname or ''
        if host=='f.io' or host in ('frame.io','app.frame.io'):types.add('Frame.io viewing link')
        if host in ('youtube.com','www.youtube.com','youtu.be','www.instagram.com','instagram.com','tiktok.com','www.tiktok.com'):types.add('social viewing link')
        if a['text'].strip().lower()=='download' and u.path.lower().endswith('.pdf'):types.add('PDF download')
    row['article_link_types']=sorted(types)
    return row

def blender_blog(raw,terms,now):
    p=parse(raw);t=' '.join(parse(terms).tokens)
    if not re.search(r'Creative Commons Attribution 4\.0',t,re.I):
        raise Hold('Blender blanket license wording not verified')
    # Intentionally conservative: only explicit dated title in public index,
    # no asset galleries, subscriber content, CDN links or embedded media.
    words=' '.join(p.tokens);result=[]
    for h in p.headings:
        if h['tag'] not in ('h2','h3') or not re.search(r'\b(?:Cowboi|Overgrown|Open Movie|Film|Animation)\b',h['text'],re.I):continue
        frag=' '.join(p.tokens[h['index']:h['index']+12])
        m=re.search(r'\b(\d{1,2} (?:January|February|March|April|May|June|July|August|September|October|November|December) 20\d{2})\b',frag)
        if not m:continue
        try:d=datetime.strptime(m[1],'%d %B %Y')
        except ValueError:continue
        if not fresh(d,now):continue
        result.append({'category':'movies','publisher':'Blender Studio','title':h['text'][:170],
          'official_index':BLENDER_BLOG,'publisher_item_date':d.date().isoformat(),'rights_url':BLENDER_TERMS,
          'rights_scope':'General CC BY 4.0 where not otherwise notified; exact asset still unverified',
          'discovery_only':True,'render_eligible':False,'blocker':'No confirmed dated free explicit video-only source, exact rights and recording unavailable'})
    return result[:4]

def discover(*,fetch=read_http,now=None):
    now=now or datetime.now(timezone.utc);items=[];checks=[]
    for name,origin in [('Film Independent',FI),('Blender Studio',BLENDER)]:
        try:
            r=robots(fetch,origin)
            if origin==FI:
                rows=fi_rows(get(fetch,r,FI_INDEX),now)
                for row in rows:
                    try:items.append(fi_article(row,get(fetch,r,row['source_page'])))
                    except Exception:row['blocker']='Article metadata unavailable/disallowed; no exact video rights established';items.append(row)
                checks.append({'publisher':name,'status':'metadata checked','current_records':len(rows)})
            else:
                rows=blender_blog(get(fetch,r,BLENDER_BLOG),get(fetch,r,BLENDER_TERMS),now);items.extend(rows)
                checks.append({'publisher':name,'status':'metadata checked','current_records':len(rows)})
        except (Hold,ValueError,TypeError,OSError,HTTPError,UnicodeError) as e:
            checks.append({'publisher':name,'status':'blocked','reason':str(e)[:180]})
    return {'research_only':True,'render_eligible_count':0,'sources':items,'checks':checks}
def refresh(state,api,warnings):
    cache=state.get('film_press_inventory',{})
    if cache.get('version')!=VERSION or time.time()-cache.get('checked_at',0)>=TTL:
        cache={'version':VERSION,'checked_at':time.time(),**discover()};state['film_press_inventory']=cache
    api.atomic_json(api.OUTPUT/'research'/'film-press-inventory.json',cache)
    return cache
if __name__=='__main__':
    import json;print(json.dumps(discover(),indent=2))
