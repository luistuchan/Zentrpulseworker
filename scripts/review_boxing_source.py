"""Read-only footage research: verified DVIDS public-domain sports B-roll.
Only video samples, never source audio. No production, voice, queue or delivery.
"""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import dvids_sports as d
import video_track_ranges as v
import worker as w

PAGE='https://www.dvidshub.net/video/1033664/us-naval-academy-midshipmen-and-us-military-academy-cadets-compete-during-annual-army-navy-boxing-competition-terminal-5'
ASSET='https://d34w7g4gy10iej.cloudfront.net/video/2612/DOD_112224624/DOD_112224624.mp4'
SIZE=149161181
ETAG='"9b5cd167921ec125fbe1b92111642de2-18"'
EVENT_DATE='2026-12-10'
ITEM='1033664'
STARTS=(5,25,45,65,85,106,117)

def metadata(raw):
    item=d.parse_item(PAGE,raw)
    if not item or item['video_id']!=ITEM or item['event_date']!=EVENT_DATE or not item['public_domain_item'] or item['source_urls']!=[ASSET]:
        raise w.Hold('Exact public-domain video item/identity/date not corroborated')
    return item

def main():
    out=Path('source-research');out.mkdir(exist_ok=True)
    raw,end,mime=w.http(PAGE,limit=500_000,retries=0)
    if end!=PAGE or 'text/html' not in mime.lower():raise w.Hold('Unexpected source HTML')
    item=metadata(raw)
    # This exact metadata-verified item only inside this nonproduction process.
    # The ordinary production URL allowlist remains unchanged.
    old=v.safe_sports_mp4
    v.safe_sports_mp4=lambda url: url==ASSET or old(url)
    try:
        fetch=v.HttpRange(ASSET,w)
        source=v.inspect(fetch,expected_etag=ETAG,expected_size=SIZE)
        info={'metadata':item,'metadata_sha256':source['moov_sha256'],'duration':source['duration'],
              'original_tracks':source['original_tracks'],'video_only':True,'render_eligible':False,'samples':[]}
        w.atomic_json(out/'source.json',info)
        for i,start in enumerate(STARTS):
            stop=min(start+3,source['duration']-.1)
            if stop-start<2:continue
            path=out/f'sample-{i}.mp4'
            proof=v.stage(source,fetch,float(start),float(stop),path,w)
            w.run(['ffmpeg','-v','error','-y','-i',str(path),'-vf','fps=1,scale=240:135,tile=3x1','-frames:v','1',str(out/f'sample-{i}.jpg')],timeout=30)
            info['samples'].append({'start':start,'end':stop,'file':path.name,'proof':proof})
            w.atomic_json(out/'source.json',info)
        print('Video-only source samples for manual verification; not production-eligible.')
    finally:
        v.safe_sports_mp4=old

if __name__=='__main__': main()
