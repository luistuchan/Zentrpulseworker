"""Independently reviewed exact JBLM December 2 sports source. No audio fetching."""
import re
from datetime import date
from html.parser import HTMLParser
import dvids_sports

PAGE='https://www.dvidshub.net/video/1031598/2026-jblm-holiday-bowl'
FACT='https://www.dvidshub.net/image/10130569/2026-joint-base-lewis-mcchord-holiday-bowl'
LICENSE='https://www.dvidshub.net/about/copyright'
SOURCE='https://d34w7g4gy10iej.cloudfront.net/video/2612/DOD_112187038/DOD_112187038.mp4'
TITLE='2026 JBLM Holiday Bowl'
RECORDED='2026-12-02'
META_SHA='868c4ddf5d2ad2cb8968ee99c012a55837b8a0a7ff91d4074cb60c74a16618a2'
ETAG='"d681637f49622eceb9a91e32edcf27e8-43"'
SIZE=352607707

def matches(record):
    return record.get('attribution_url')==PAGE

def validate(record):
    if not (record['attribution_url']==record['metadata_url']==PAGE): raise ValueError('Exact reviewed JBLM recipe changed')
    if not (record['fact_url']==FACT and record['license_url']==LICENSE): raise ValueError('Exact reviewed JBLM recipe changed')
    if not (record['source_url']==SOURCE and record['publisher_asset_title']==TITLE): raise ValueError('Exact reviewed JBLM recipe changed')
    if not (record['recorded_on']==record['publisher_item_date']==RECORDED): raise ValueError('Exact reviewed JBLM recipe changed')
    if not (record['source_metadata_sha256']==META_SHA and record['source_etag']==ETAG and record['source_total_bytes']==SIZE): raise ValueError('Exact reviewed JBLM recipe changed')

def parse(page,fact,*,today=None):
    today=today or date.today()
    if not 0 <= (today-date.fromisoformat(RECORDED)).days <= 30: raise ValueError('JBLM event expired')
    p=dvids_sports.ItemPage();p.feed(page.decode('utf-8'))
    f=dvids_sports.ItemPage();f.feed(fact.decode('utf-8'))
    fields=dict(zip(p.cells,p.cells[1:]))
    if p.meta.get('og:url')!=PAGE or p.meta.get('og:title')!=TITLE or fields.get('Date Taken:')!='12.02.2026' or fields.get('Video ID:')!='1031598' or fields.get('Filename:')!='DOD_112187038' or SOURCE not in p.source_links or not p.public_domain:
        raise ValueError('Exact JBLM source metadata/rights changed')
    story=p.meta.get('og:description','')
    outcome=f.meta.get('og:description','')
    if f.meta.get('og:url')!=FACT or not all(x in story for x in ('17th Long Range Fires and Effects Brigade, coached by former Seattle Seahawks cornerback Marcus Trufant','62nd Medical Brigade, coached by former Seattle Seahawks running back Randall Morris','Dec. 2, 2026')) or not all(x in outcome for x in ('17th Long Range Fires and Effects Brigade celebrate after their victory over the 62nd Medical Brigade','2026 Holiday Bowl championship game','Dec. 2, 2026')):
        raise ValueError('Official JBLM coach and championship outcome changed')
    return {'source_page':PAGE,'fact_url':FACT,'source_url':SOURCE,'recorded_on':RECORDED,'public_domain_item':True,'title':TITLE,'coach':'Marcus Trufant','winning_team':'17th Long Range Fires and Effects Brigade','opponent':'62nd Medical Brigade','audio_status':'audio-unverified; only exact video sample byte ranges permitted'}

def confirm(record,api):
    try:
        validate(record)
        page,end,mime=api.http(PAGE,limit=1_000_000,retries=0)
        fact,fact_end,fact_mime=api.http(FACT,limit=1_000_000,retries=0)
        if end!=PAGE or fact_end!=FACT or 'html' not in mime.lower() or 'html' not in fact_mime.lower(): raise ValueError('JBLM metadata response changed')
        parse(page,fact)
    except (AssertionError,KeyError,ValueError,UnicodeError,TypeError,OSError):
        raise api.Hold('Reviewed JBLM rights, event date, exact media or official outcome changed') from None
    return record
