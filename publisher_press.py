"""Bounded, research-only publisher source inventory.

A publisher's public asset directory and permission can locate the original
footage; they cannot establish the presence or absence of copyrighted music.
Never pass any result here to the renderer or download a media object. Exact
independently reviewed press, audio and scene recipes remain mandatory.
"""
import html
import json
from html.parser import HTMLParser
import re
import time
from urllib.parse import urlsplit, parse_qs, unquote

import public_media

VERSION = 1
PRESS = 'https://onetimessquare.com/new-years-eve-ball/press'
BROLL = PRESS + '/b-roll'
RIGHTS = "Permission to use all content is granted for news coverage of Times Square New Year's Eve."
OWNER = 'All content is owned and licensed by One Times Square.'
BERLINALE = 'https://www.berlinale.de/en/press/press-material/video-audio.html'
GRIEF_FEST = 'https://grieffest.com/press'

class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.payload=[]; self.active=False; self.in_script=False; self.text=[]
        self.exact_links=set()
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='script':
            self.in_script=True
            self.active=a.get('id')=='__NUXT_DATA__' and a.get('type')=='application/json'
        if tag=='a' and a.get('data-analytics-context')=='ball-press-videos':
            url=a.get('data-analytics-target','')
            parsed=urlsplit(a.get('href',''))
            query=parse_qs(parsed.query)
            if (not parsed.scheme and not parsed.netloc and parsed.path=='/new-years-eve-ball/press/preview'
                    and query.get('asset')==[url] and query.get('returnTo')==['/new-years-eve-ball/press/b-roll']):
                self.exact_links.add(url)
    def handle_data(self,data):
        if self.active:self.payload.append(data)
        elif not self.in_script:self.text.append(data)
    def handle_endtag(self,tag):
        if tag=='script':
            self.active=False;self.in_script=False
    def words(self):
        return ' '.join(' '.join(self.text).split())

def parse(raw):
    page=Page();page.feed(raw.decode('utf-8',errors='strict'));return page

def safe_direct_mov(url):
    try:
        u=urlsplit(url);path=unquote(u.path)
        return (u.scheme=='https' and u.netloc=='assets.platform.onetimessquare.com'
                and not u.query and not u.fragment
                and re.fullmatch(r'/ots/public/[A-Za-z0-9][A-Za-z0-9 _().-]{1,140}\.mov',path,re.I)
                and '..' not in path)
    except (ValueError,TypeError): return False

def times_square(press_raw,broll_raw,*,today=None):
    if RIGHTS not in parse(press_raw).words() or OWNER not in parse(press_raw).words():
        raise ValueError('News coverage rights absent from current official press hub')
    page=parse(broll_raw)
    data=json.loads(''.join(page.payload))
    if not isinstance(data,list) or len(data)>12000:
        raise ValueError('Unsupported press directory metadata')
    # Nuxt/devalue payload stores indexed scalar fields. Read only flat exact
    # asset records rather than evaluating arbitrary JavaScript or URLs.
    def scalar(item,key):
        index=item.get(key)
        if type(index) is int and 0<=index<len(data) and isinstance(data[index],str):return data[index]
        return ''
    result=[]; seen=set()
    for item in data:
        if not isinstance(item,dict) or not {'title','description','date','url','format','size'}<=set(item):continue
        title=scalar(item,'title').strip();description=scalar(item,'description').strip();date=scalar(item,'date')
        url=scalar(item,'url');fmt=scalar(item,'format');size=scalar(item,'size')
        age=public_media.date_age(date,today=today)
        if (url in seen or url not in page.exact_links or not safe_direct_mov(url) or fmt!='MOV'
                or not re.fullmatch(r'[0-9]{1,4} MB',size) or not 0<int(size.split()[0])<=1000
                or age is None or age>30 or not title or not description):continue
        # Only behind-the-scenes New Year's Eve preparations: no archive
        # midnight compilations, musical performances, concerts or broadcasts.
        if not re.search(r'\b(?:numerals?|crystals?|confetti|ball test|balloon|wishing wall|good riddance)\b',title,re.I): continue
        if re.search(r'\b(?:midnight moment|concert|performance|music|DJ|trailer|reel|montage)\b',title,re.I):continue
        seen.add(url)
        result.append({'category':'culture','publisher':'One Times Square','title':title[:160],
                       'description':description[:700],'publisher_item_date':date,'date_basis':'publisher press asset date (actual recording date still needs independent corroboration)',
                       'direct_asset_url':url,'reported_size':size,'official_index':BROLL,'rights_url':PRESS,
                       'rights_scope':'NYE news coverage only; no generic reuse',
                       'audio_clearance':'not established; no media download', 'discovery_only':True,
                       'render_eligible':False,'blocker':'Exact recording date, independently verified music-free footage, story ranges and bytes needed'})
    return sorted(result,key=lambda x:x['publisher_item_date'],reverse=True)[:12]

def movie_access(berlinale_raw,grief_raw):
    result=[]
    b=parse(berlinale_raw).words()
    if 'late January 2027' in b and 'request access data' in b and 'Rough cuts' in b:
        result.append({'category':'movies','publisher':'Berlinale','official_index':BERLINALE,
                       'status':'future press access / authorization required','availability':'late January 2027',
                       'discovery_only':True,'render_eligible':False,'blocker':'No public free direct file, fixed-use conditions and music clearance not established'})
    g=parse(grief_raw).words()
    if 'Grief Fest 2026' in g and 'December 24, 2026 through January 3, 2027' in g and 'official video announcement' in g:
        result.append({'category':'movies','publisher':'Grief Fest','official_index':GRIEF_FEST,
                       'status':'current festival; press announcement listed','availability':'December 24, 2026–January 3, 2027',
                       'discovery_only':True,'render_eligible':False,'blocker':'No dated independently music-free public film footage or editable video rights established'})
    return result

def discover(api,*,today=None):
    def get(url):
        raw,final,mime=api.http(url,limit=1_000_000,retries=0)
        if final!=url or 'text/html' not in mime or not isinstance(raw,bytes):
            raise ValueError('Unexpected publisher HTML response')
        return raw
    items=[];blockers=[]
    for name,crawl in (
            ('One Times Square',lambda:times_square(get(PRESS),get(BROLL),today=today)),
            ('Film festival press access',lambda:movie_access(get(BERLINALE),get(GRIEF_FEST)))):
        try:items.extend(crawl())
        except (api.Hold,api.Wait,ValueError,TypeError,UnicodeError):
            blockers.append({'source':name,'reason':'Official press metadata temporarily unavailable or changed'})
    return {'sources':items,'blockers':blockers,'research_only':True,'render_eligible_count':0}

def refresh(state,api,warnings):
    cache=state.get('publisher_press_inventory',{})
    if cache.get('version')!=VERSION or time.time()-cache.get('checked_at',0)>=1800:
        result=discover(api)
        cache={'version':VERSION,'checked_at':time.time(),**result}
        state['publisher_press_inventory']=cache
    api.atomic_json(api.OUTPUT/'research'/'publisher-press-inventory.json',cache)
    if cache.get('blockers'):warnings.append('One or more publisher press inventories unavailable')
    return cache
