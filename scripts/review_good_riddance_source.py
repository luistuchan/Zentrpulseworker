"""Research only. Inspect an official current event via verified video-only ranges.
No credentials, narration, queue changes, delivery, or production.
"""
import json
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

def main():
    out=Path('source-research');out.mkdir(exist_ok=True)
    def get(url):
        raw,end,mime=w.http(url,limit=1_000_000,retries=0)
        if end!=url or 'text/html' not in mime.lower():raise w.Hold('Press metadata changed')
        return raw
    matches=p.times_square(get(p.PRESS),get(p.BROLL))
    record=next((r for r in matches if r['direct_asset_url']==URL and r['publisher_item_date']==DATE and r['title']==TITLE),None)
    if record is None:raise w.Hold('Exact verified current news coverage permission or source metadata absent')
    fetch=ranges.HttpRange(URL,w)
    source=ranges.inspect(fetch,expected_etag=ETAG,expected_size=SIZE)
    info={'publisher':record,'metadata_sha256':source['moov_sha256'],'duration':source['duration'],
          'original_tracks':source['original_tracks'],'video_only':True,'render_eligible':False,'samples':[]}
    w.atomic_json(out/'source.json',info)
    # Six widely spaced independent samples, only mapped video packets.
    # No full-file download and no audio requests. Tight overall sampling budget.
    starts=sorted({round(max(0,min(source['duration']-3,source['duration']*x)),3) for x in (0,.12,.27,.45,.63,.82)})
    for i,start in enumerate(starts):
        end=start+3
        path=out/f'sample-{i}.mp4'
        proof=ranges.stage(source,fetch,start,end,path,w)
        w.run(['ffmpeg','-v','error','-y','-i',str(path),'-vf','fps=1,scale=320:180,tile=3x1','-frames:v','1',str(out/f'sample-{i}.jpg')],timeout=30)
        info['samples'].append({'start':start,'end':end,'file':path.name,'proof':proof})
        w.atomic_json(out/'source.json',info)
    print('Video-only samples for manual editorial inspection; not cleared for production.',flush=True)

if __name__=='__main__':main()
