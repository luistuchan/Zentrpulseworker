"""Research only. Inspect an official current event via verified video-only ranges.
No credentials, narration, queue changes, delivery, or production.
"""
import json
import urllib.request
import re
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import worker as w
import publisher_press as p
import video_track_ranges as ranges

URL='https://assets.platform.onetimessquare.com/ots/public/TS2027_Good%20Riddance%20Day_B-Roll.mov'
SIZE=587523889
ETAG='"83e760dcd3f61d5502b31b6f659abd40"'
DATE='2026-12-28'
TITLE='Good Riddance Day'
EVENTS='https://timessquarenyc.org/nye/nye-media-and-press'
LAST_MODIFIED='Mon, 28 Dec 2026 20:12:45 GMT'

def exact_source(press,index,events):
    # This specific asset has no date scalar in the B-roll directory.
    # Corroborate the same event using the official 2027 press schedule.
    # Do not relax the general inventory's missing-date rejection.
    words=p.parse(press).words()
    if p.RIGHTS not in words or p.OWNER not in words:
        raise w.Hold('Official press usage permission absent')
    schedule=p.parse(events).words()
    if 'NYE 2027 Press Events' not in schedule or 'Dec 28 Good Riddance Day' not in schedule:
        raise w.Hold('Independent official date evidence missing')
    page=p.parse(index)
    if URL not in page.exact_links or not p.safe_direct_mov(URL):
        raise w.Hold('Exact press asset link missing')
    data=json.loads(''.join(page.payload))
    if not isinstance(data,list) or len(data)>12000:
        raise w.Hold('Unexpected official directory metadata')
    def get(item,key):
        i=item.get(key)
        return data[i] if type(i) is int and 0<=i<len(data) and isinstance(data[i],str) else ''
    for item in data:
        if not isinstance(item,dict) or not {'title','description','date','url','format','size'}<=item.keys():
            continue
        if (get(item,'title')==TITLE and get(item,'url')==URL and get(item,'format')=='MOV'
                and get(item,'size')=='588 MB' and get(item,'date') in ('',DATE)
                and 'annual Good Riddance Day' in get(item,'description')
                and 'discard their unpleasant memories' in get(item,'description')):
            return {'title':TITLE,'publisher_item_date':DATE,'direct_asset_url':URL,
                    'source_date_basis':'official NYE 2027 press schedule December 28 plus source Last-Modified',
                    'rights_url':p.PRESS,'rights_scope':'NYE news coverage only','date_evidence':EVENTS,
                    'official_index':p.BROLL,'reported_size':'588 MB'}
    raise w.Hold('Exact reviewed Good Riddance asset descriptor mismatch')

def verify_head():
    w.public_url(URL)
    opener=urllib.request.build_opener(ranges.NoRedirect())
    req=urllib.request.Request(URL,method='HEAD',headers={'Accept-Encoding':'identity','User-Agent':'ZENTR Pulse verified source provenance'})
    with opener.open(req,timeout=20) as res:
        if (res.status!=200 or res.geturl()!=URL or res.headers.get('ETag')!=ETAG
            or res.headers.get('Content-Length')!=str(SIZE) or res.headers.get('Last-Modified')!=LAST_MODIFIED
            or res.headers.get('Content-Encoding','identity')!='identity'):
            raise w.Hold('Exact source identity or date changed')

def main():
    out=Path('source-research');out.mkdir(exist_ok=True)
    def get(url):
        raw,end,mime=w.http(url,limit=1_000_000,retries=0)
        if end!=url or 'text/html' not in mime.lower():raise w.Hold('Press metadata changed')
        return raw
    record=exact_source(get(p.PRESS),get(p.BROLL),get(EVENTS))
    verify_head()
    fetch=ranges.HttpRange(URL,w)
    source=ranges.inspect(fetch,expected_etag=ETAG,expected_size=SIZE)
    info={'publisher':record,'metadata_sha256':source['moov_sha256'],'duration':source['duration'],
          'original_tracks':source['original_tracks'],'video_only':True,'render_eligible':False,'samples':[]}
    w.atomic_json(out/'source.json',info)
    # Six widely spaced independent samples, only mapped video packets.
    # No full-file download and no audio requests. Tight overall sampling budget.
    starts=(132.0,142.0,187.0,197.0,257.0,278.0)
    if source['moov_sha256']!='33fb4f2ec54b5f3819736a50043030873e0d83e3b4586c3fea42ea8299a6f0c1': raise w.Hold('Mapped metadata changed since inspected samples')
    for i,start in enumerate(starts):
        end=start+5
        path=out/f'sample-{i}.mp4'
        proof=ranges.stage(source,fetch,start,end,path,w)
        w.run(['ffmpeg','-v','error','-y','-i',str(path),'-vf','fps=1,scale=240:135,tile=5x1','-frames:v','1',str(out/f'sample-{i}.jpg')],timeout=30)
        info['samples'].append({'start':start,'end':end,'file':path.name,'proof':proof})
        w.atomic_json(out/'source.json',info)
    print('Video-only samples for manual editorial inspection; not cleared for production.',flush=True)

if __name__=='__main__':main()
