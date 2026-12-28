"""Exact source-reviewed dialogue exchange: reaction cuts, continuous original audio."""
import base64
import hashlib
import json
import math
from pathlib import Path

import clipper
import public_media
import speech_integrity

CONTENT_TYPE='verified_exchange'

def recipe_hash(record):
    return hashlib.sha256(json.dumps(record,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()

def validate(media,api):
    record=next((r for r in public_media.dvids_catalog() if r.get('format')=='speech_exchange' and all(media.get(k)==v for k,v in r.items())),None)
    if not record or record.get('editorial_veto') or not public_media.verified_commons_exchange(record):
        raise api.Hold('Exchange requires exact reviewed official source and approved recipe')
    try:
        start,end=record['source_range']['start'],record['source_range']['end']
        if not 16<=end-start<=30 or not 0<=start<end<=record['duration_seconds']:
            raise ValueError()
        if not all(len(record['story_arc'][k].split())>=5 for k in ('setup','development','resolution')):
            raise ValueError()
        words=record['transcript_words']
        if len(words)<20 or not all(start<=w['start']<=w['end']<=end and w['word'] for w in words):
            raise ValueError()
        if words[0]['start']-start<.10 or end-words[-1]['end']<.10:
            raise ValueError()
        shots=record['shots']
        if not 4<=len(shots)<=7 or abs(shots[0]['start']-start)>.001 or abs(shots[-1]['end']-end)>.001:
            raise ValueError()
        for i,s in enumerate(shots):
            w,h,x,y=s['crop']
            if not (1.3<=s['end']-s['start']<=5.5 and 800<=w<=1920 and 720<=h<=1080 and x>=0 and y>=0 and x+w<=1920 and y+h<=880
                    and len(s['focus'])==2 and all(0<=n<=1 for n in s['focus']) and s['subject']):
                raise ValueError()
            if i and (abs(shots[i-1]['end']-s['start'])>.001 or shots[i-1]['crop']==s['crop']):
                raise ValueError()
    except (KeyError,TypeError,ValueError):
        raise api.Hold('Exchange lacks complete continuous dialogue, genuine reaction changes or checked overlay-free crop') from None
    return record

def audio_similarity(source, rendered, *, minimum_seconds=16):
    """Compare every half-second of actual PCM; don't replace poorly recognized words."""
    import numpy as np
    if abs(len(source)-len(rendered))>1600 or len(source)<16000*minimum_seconds:
        return {'pass':False}
    count=0; scores=[]
    for offset in range(0,min(len(source),len(rendered)),8000):
        a=source[offset:offset+8000]; b=rendered[offset:offset+len(a)]
        n=min(len(a),len(b));a,b=a[:n],b[:n]
        if n<800:continue
        count+=1
        if float(np.std(a))<.0006:
            if float(np.std(b))>.015:return {'pass':False}
            continue
        denominator=float(np.linalg.norm(a)*np.linalg.norm(b))
        scores.append(float(np.dot(a,b))/max(1e-10,denominator))
    return {'pass':count>=math.ceil(minimum_seconds*2) and len(scores)>=math.ceil(minimum_seconds*1.25) and min(scores,default=0)>=.90,
            'windows':count,'active_windows':len(scores),'minimum_similarity':round(min(scores,default=0),4),
            'sample_difference':len(rendered)-len(source)}


def verified_source_audio(source,out,start,end,api,*,minimum_seconds=16):
    import numpy as np
    def pcm(args):
        return np.frombuffer(api.run(['ffmpeg','-v','error',*args,'-vn','-ac','1','-ar','16000','-f','f32le','-']),dtype='<f4')
    a=pcm(['-ss',f'{start:.3f}','-i',str(source),'-t',f'{end-start:.3f}'])
    b=pcm(['-i',str(out)])
    proof=audio_similarity(a,b,minimum_seconds=minimum_seconds)
    if not proof['pass']:
        raise api.Hold('Exchange final audio does not match the uninterrupted original source waveform')
    return {**proof,'video_sha256':api.digest(out),'source_start':start,'source_end':end}


def render(entry,target,*,api):
    if entry.get('media',{}).get('bounded_source') is True:
        import official_range
        return official_range.render(entry,target,api=api)
    record=validate(entry.get('media',{}),api)
    folder=api.WORK/entry['id'];folder.mkdir(parents=True,exist_ok=True)
    source=folder/'exchange-source.webm'
    if not source.is_file() or api.digest(source)!=record['source_sha256']:
        if not public_media.reverify_commons_exchange(record,api):
            raise api.Wait('Official exchange provenance could not be reverified')
        raw,final,mime=api.http(record['source_url'],limit=250_000_000,retries=0)
        if final!=record['source_url'] or len(raw)!=record['size_bytes'] or hashlib.sha256(raw).hexdigest()!=record['source_sha256']:
            raise api.Hold('Official exchange media differs from independently reviewed bytes')
        source.write_bytes(raw)
    return render_verified(entry,record,source,folder,target,api=api)

def render_verified(entry,record,source,folder,target,*,api):
    record=validate(record,api)
    if api.digest(source)!=record['source_sha256'] or abs(api.duration(source)-record['duration_seconds'])>.25:
        raise api.Hold('Exchange source changed')
    streams=api.probe(source)['streams']
    video=next((s for s in streams if s['codec_type']=='video'),{})
    if (video.get('width'),video.get('height'))!=(1920,1080) or not any(s['codec_type']=='audio' for s in streams):
        raise api.Hold('Exchange source geometry or audio changed')
    start,end=record['source_range']['start'],record['source_range']['end']; duration=end-start
    if not 16<=duration<=min(30,target*1.25):
        raise api.Hold('Exchange duration outside target')
    watermark=folder/'pulse-watermark.png'
    watermark.write_bytes(base64.b64decode((Path(__file__).parent/'assets'/'pulse-watermark.png.b64').read_text().strip(),validate=True))
    parts=[];frames=[]
    for i,s in enumerate(record['shots']):
        seconds=s['end']-s['start'];part=folder/f'exchange-{i:02}.mp4';subs=folder/f'exchange-{i:02}.ass'
        clipper.caption_file(record['transcript_words'],s['start'],s['end'],subs,api,margin_v=420)
        if i==0:
            with subs.open('a') as f:
                f.write(f'Dialogue: 1,0:00:00.00,{api.ass_time(min(3.,seconds))},Default,,0,0,0,,{{\\an8\\pos(540,285)\\fs48\\bord3}}{record["context"]}\n')
        graph,meta=api.adaptive_framing(video,s['focus'],tuple(s['crop']),label='v',illustrative=True)
        graph+=(';[1:v]scale=112:-1,format=rgba,colorchannelmixer=aa=0.30[brand];'
                '[v][brand]overlay=72:130:repeatlast=1[marked];'
                f'[marked]fps=30,setsar=1,subtitles={subs.as_posix()},format=yuv420p[out]')
        api.run(['ffmpeg','-v','error','-y','-ss',f'{s["start"]:.3f}','-i',str(source),'-i',str(watermark),'-t',f'{seconds:.3f}',
                 '-filter_complex_threads','2','-filter_complex',graph,'-map','[out]','-an','-c:v','libx264','-preset','veryfast','-crf','21',str(part)],timeout=300)
        api.framing_quality(part);parts.append(part);frames.append(meta)
    if min(f['foreground_height_fraction'] for f in frames)<.65:
        raise api.Hold('Exchange active subject foreground too small')
    # Verify the actual rendered reaction framing differs, not fake subtitle cuts.
    pixels=[api.run(['ffmpeg','-v','error','-ss','0.6','-i',str(p),'-frames:v','1','-vf','scale=48:84,format=gray','-f','rawvideo','-']) for p in parts]
    diffs=[round(sum(abs(a-b) for a,b in zip(x,y))/len(x),2) for x,y in zip(pixels,pixels[1:])]
    if len(diffs)!=len(parts)-1 or sum(d>=12 for d in diffs)<3:
        raise api.Hold('Exchange reaction cuts lack actual visible changes')
    manifest=folder/'exchange-list.txt';manifest.write_text(''.join(f"file '{p.resolve()}'\n" for p in parts))
    out=api.OUTPUT/entry['id']/'video.mp4';out.parent.mkdir(parents=True,exist_ok=True)
    partial=out.with_name('video.partial.mp4')
    api.run(['ffmpeg','-v','error','-y','-f','concat','-safe','0','-i',str(manifest),'-ss',f'{start:.3f}','-i',str(source),
             '-map','0:v:0','-map','1:a:0','-t',f'{duration:.3f}','-c:v','copy','-c:a','aac','-ar','48000','-ac','2',
             '-af','asetpts=PTS-STARTPTS,loudnorm=I=-16:TP=-1.5:LRA=11','-movflags','+faststart',str(partial)],timeout=300)
    q=api.media_quality(partial,duration)
    if abs(q['duration_seconds']-duration)>.18:
        raise api.Hold('Exchange video and uninterrupted source speech duration differ')
    q.update(scene_framing=frames,source_pixel_differences=diffs,audio_edit='one uninterrupted original source interval; no AI voice or music',
             caption_timing=record['transcript_method'],brand_watermark='ZENTR Pulse supplied logo, 112px, 30% opacity',source_overlay_removed='checked crop above original promotional banner')
    partial.replace(out)
    q['source_audio_proof']=verified_source_audio(source,out,start,end,api)
    review={'schema_version':3,'job_id':entry['id'],'status':'REVIEW_REQUIRED','content_type':CONTENT_TYPE,'editorial_category':record['curated_category'],
            'video_sha256':api.digest(out),'source_media_sha256':record['source_sha256'],'source_recipe_sha256':recipe_hash(record),
            'editorial_gate_version':api.EDITORIAL_GATE_VERSION,'generated_at':api.now(),'source_range':record['source_range'],
            'transcript_words':record['transcript_words'],'story_arc':record['story_arc'],'shots':record['shots'],
            'plan':{'title':record['title'],'description':record['description']},'quality':q,
            'soundtrack':{'mode':'none','embedded':False,'reason':'preserve actual original dialogue and reaction'},
            'attribution':{'creator':record['creator'],'url':record['attribution_url'],'license':record['license'],'license_url':record['license_url'],'official_url':record['official_url']},
            'publishing':'disabled; human review required'}
    speech_integrity.ensure(review,out,api)
    if not verify_delivery_manifest(review,api):
        raise api.Hold('Exchange delivery contract did not validate after render')
    api.atomic_json(out.parent/'review.json',review)
    (out.parent/'caption.txt').write_text(record['title']+'\n\n'+record['description']+'\n\nCredit: '+record['creator']+'\nOfficial: '+record['official_url']+'\nSource: '+record['attribution_url']+'\nLicense: '+record['license'])
    entry.update(status='REVIEW_REQUIRED',video_sha256=review['video_sha256'],completed_at=api.now());entry.pop('blocker',None)
    return out

def verify_delivery_manifest(review,api):
    if review.get('bounded_source') is True:
        import official_range
        return official_range.verify(review,api)
    try:
        record=next(r for r in public_media.dvids_catalog() if r.get('format')=='speech_exchange' and recipe_hash(r)==review.get('source_recipe_sha256'))
        validate(record,api)
        q=review['quality'];frames=q['scene_framing'];diff=q['source_pixel_differences'];proof=q['source_audio_proof']
        return bool(review['editorial_gate_version']==api.EDITORIAL_GATE_VERSION and review['source_media_sha256']==record['source_sha256']
                    and all(review[k]==record[k] for k in ('story_arc','shots','source_range','transcript_words'))
                    and review['plan']=={'title':record['title'],'description':record['description']}
                    and review['attribution']['official_url']==record['official_url'] and review['editorial_category']==record['curated_category']
                    and q['decode']=='passed' and q['dimensions']==[1080,1920] and len(frames)==len(record['shots'])
                    and len(diff)==len(frames)-1 and sum(d>=12 for d in diff)>=3 and min(f['foreground_height_fraction'] for f in frames)>=.65
                    and abs(q['duration_seconds']-(record['source_range']['end']-record['source_range']['start']))<=.18
                    and proof['pass'] is True and proof['video_sha256']==review['video_sha256']
                    and proof['source_start']==record['source_range']['start'] and proof['source_end']==record['source_range']['end']
                    and proof['windows']>=32 and proof['active_windows']>=20 and proof['minimum_similarity']>=.90
                    and not review['soundtrack']['embedded'] and speech_integrity.verified(review))
    except (StopIteration,KeyError,TypeError,ValueError,api.Hold):
        return False
