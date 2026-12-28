"""Bounded, independently reviewed official speech interval.

Only a cataloged exact government speech interval is fetched, never an entire
long recording or arbitrary newly discovered link. Existing exchange validation
remains unchanged for all non-range recipes.
"""
import base64
import hashlib
import json
import math
import os
from contextlib import contextmanager
from pathlib import Path
import re
import subprocess

import clipper
import exchange_story
import official_media
import public_media
import speech_integrity


@contextmanager
def stage(api, name):
    print('Official range stage: '+name,flush=True)
    previous=os.environ.get('PULSE_RANGE_DIAGNOSTICS')
    os.environ['PULSE_RANGE_DIAGNOSTICS']='1'
    try:
        yield
    except api.Hold as exc:
        # Preserve exact quality vetoes. Label only opaque local command
        # failures so the next repair has actual stage evidence.
        if str(exc).startswith('Local media command failed'):
            raise api.Hold(f'Official range {name}: {exc}') from None
        raise
    finally:
        if previous is None:
            os.environ.pop('PULSE_RANGE_DIAGNOSTICS',None)
        else:
            os.environ['PULSE_RANGE_DIAGNOSTICS']=previous


def requeue_opaque_failure(state,api):
    count=0
    for job in state.get('jobs',{}).values():
        media=job.get('media',{})
        if (job.get('status')!='HOLD' or job.get('content_type')!='verified_exchange'
                or media.get('bounded_source') is not True
                or job.get('blocker')!='Local media command failed; check dependencies or asset integrity'
                or job.get('official_range_diagnostic_retry') or job.get('attempts',0)>=5
                or not public_media.fresh_source(media)):
            continue
        try:
            validate(media,api)
        except api.Hold:
            continue
        job.update(status='WAITING',official_range_diagnostic_retry=True,editorial_recheck_pending=True)
        count+=1
    return count


def validate(media, api):
    r = next((x for x in public_media.dvids_catalog() if x.get('bounded_source') is True
              and all(media.get(k)==v for k,v in x.items())),None)
    if not r or not public_media.verified_commons_exchange(r) or r.get('editorial_veto'):
        raise api.Hold('Official range requires exact reviewed catalog record')
    try:
        a,b=r['absolute_source_range']['start'],r['absolute_source_range']['end']
        span=r['source_range']['end']
        if not (0<=a<b<=r['duration_seconds'] and 16<=span<=30 and abs(b-a-span)<.01
                and r['source_range']['start']==0):
            raise ValueError()
        words=r['transcript_words']
        if len(words)<20 or not all(0<=w['start']<=w['end']<=span and w['word'] for w in words):
            raise ValueError()
        if not .10<=words[0]['start']<=.35 or span-words[-1]['end']<.10:
            raise ValueError()
        if not all(len(r['story_arc'][k].split())>=5 for k in ('setup','development','resolution')):
            raise ValueError()
        shots=r['shots']
        if not 4<=len(shots)<=7 or abs(shots[0]['start'])>.001 or abs(shots[-1]['end']-span)>.001:
            raise ValueError()
        for i,s in enumerate(shots):
            w,h,x,y=s['crop']
            if not (1.3<=s['end']-s['start']<=5.5 and 430<=w<=600 and 768<=h<=864
                    and abs(w/h-9/16)<.005 and x>=0 and y>=0 and x+w<=1920 and y+h<=880
                    and s['subject']):
                raise ValueError()
            if i and (abs(shots[i-1]['end']-s['start'])>.001 or s['crop']==shots[i-1]['crop']):
                raise ValueError()
        if len(r['frame_references'])<3 or not all(0<x['at']<span and len(base64.b64decode(x['pixels_b64'],validate=True))==576 for x in r['frame_references']):
            raise ValueError()
    except (KeyError,ValueError,TypeError):
        raise api.Hold('Official range lacks independently reviewed complete speech and framing') from None
    return r


def reverify(r,api):
    validate(r,api)
    # Independent official VideoObject ID / public domain / source date / exact
    # original byte identifier must still match. No headline-only approval.
    return any(all(x.get(k)==r[k] for k in ('official_video_id','official_url','source_url','attribution_url',
                  'recorded_on','upstream_sha1'))
               and x['source_size_bytes']==r['size_bytes']
               and abs(x['duration_seconds']-r['duration_seconds'])<.25
               for x in official_media.discover(api))


def fetch(r,path,api):
    if not reverify(r,api):
        raise api.Wait('Official range rights or exact original file identity no longer verified')
    api.public_url(r['source_url'])
    # Only a known speech-only reviewed excerpt; the rest of the lengthy
    # recording is not retrieved or used as a source. No retry on HTTP 429.
    start=r['absolute_source_range']['start']
    try:
        subprocess.run(['ffmpeg','-v','error','-rw_timeout','20000000','-ss',str(start),'-i',r['source_url'],
                        '-t',str(r['source_range']['end']),'-map','0:v:0','-map','0:a:0','-c:v','libx264','-threads:v','2',
                        '-preset','veryfast','-crf','18','-c:a','pcm_s16le','-y',str(path)],
                       check=True,capture_output=True,timeout=180)
    except (OSError,subprocess.SubprocessError) as exc:
        path.unlink(missing_ok=True)
        raise api.Wait('Approved official speech range temporarily unavailable; no bypass or rapid retry') from exc


def frame_proof(r,source,api):
    scores=[]
    for ref in r['frame_references']:
        actual=api.run(['ffmpeg','-v','error','-ss',str(ref['at']),'-i',str(source),'-frames:v','1',
                        '-vf','scale=32:18,format=gray','-threads:v','1','-f','rawvideo','-'])
        expected=base64.b64decode(ref['pixels_b64'])
        if len(actual)!=len(expected):
            raise api.Hold('Official range could not decode reference frame')
        scores.append(round(sum(abs(a-b) for a,b in zip(actual,expected))/len(expected),3))
    if max(scores)>8:
        raise api.Hold('Official range differs from reviewed event frames')
    return {'pass':True,'mean_absolute_errors':scores,'source_sha256':api.digest(source)}


def render(entry,target,*,api):
    r=validate(entry['media'],api)
    folder=api.WORK/entry['id'];folder.mkdir(parents=True,exist_ok=True)
    source=folder/'official-range.mkv'
    if not source.is_file():
        with stage(api,'bounded source retrieval'):
            fetch(r,source,api)
    return render_local(entry,r,source,folder,target,api=api)


def render_local(entry,r,source,folder,target,*,api):
    r=validate(r,api);span=r['source_range']['end']
    with stage(api,'source duration probe'):
        duration=api.duration(source)
    if not 16<=span<=min(30,target*1.25) or abs(duration-span)>.25:
        raise api.Hold('Official range has wrong length')
    with stage(api,'source stream probe'):
        raw=api.probe(source)['streams']
    v=next((x for x in raw if x['codec_type']=='video'),{})
    if (v.get('width'),v.get('height'))!=(1920,1080) or not any(x['codec_type']=='audio' for x in raw):
        raise api.Hold('Reviewed original speech geometry or audio changed')
    with stage(api,'source frame fingerprint'):
        source_proof=frame_proof(r,source,api)
    watermark=folder/'pulse-watermark.png'
    watermark.write_bytes(base64.b64decode((Path(__file__).parent/'assets'/'pulse-watermark.png.b64').read_text().strip(),validate=True))
    subs=folder/'range.ass'
    clipper.caption_file(r['transcript_words'],0,span,subs,api,margin_v=340)
    with subs.open('a') as f:
        f.write(r'Dialogue: 1,0:00:00.00,0:00:04.25,Default,,0,0,0,,{\an8\pos(540,240)\fs56\bord4}'+r['context']+'\n')
        f.write(r'Dialogue: 1,0:00:00.00,0:00:04.25,Default,,0,0,0,,{\an8\pos(540,315)\fs42\bord3}'+r['date_context']+'\n')
        f.write(f'Dialogue: 1,{api.ass_time(span-4.18)},{api.ass_time(span)},Default,,0,0,0,,'
                +r'{\an8\pos(540,240)\fs42\bord3}'+r['end_context']+'\n')
    parts=[];pixel=[]
    for i,s in enumerate(r['shots']):
        w,h,x,y=s['crop'];part=folder/f'range-{i}.mp4'
        with stage(api,f'shot {i+1} encode'):
            api.run(['ffmpeg','-v','error','-y','-ss',str(s['start']),'-i',str(source),
                     '-t',str(s['end']-s['start']),'-an','-vf',
                     f'crop={w}:{h}:{x}:{y},scale=1080:1920:flags=lanczos,setsar=1,fps=30',
                     '-c:v','libx264','-threads:v','2','-preset','veryfast','-crf','19','-pix_fmt','yuv420p',str(part)],timeout=180)
        with stage(api,f'shot {i+1} framing'):
            api.framing_quality(part)
        with stage(api,f'shot {i+1} reaction fingerprint'):
            pixels=api.run(['ffmpeg','-v','error','-ss','0.5','-i',str(part),'-frames:v','1','-vf','scale=48:84,format=gray','-threads:v','1','-f','rawvideo','-'])
        pixel.append(pixels);parts.append(part)
    diffs=[round(sum(abs(a-b) for a,b in zip(x,y))/len(x),2) for x,y in zip(pixel,pixel[1:])]
    if len(diffs)!=len(parts)-1 or sum(d>=12 for d in diffs)<2:
        raise api.Hold('Reviewed press exchange lacks actual visible reaction change')
    listing=folder/'parts.txt';listing.write_text(''.join(f"file '{p.resolve()}'\n" for p in parts))
    out=api.OUTPUT/entry['id']/'video.mp4';out.parent.mkdir(parents=True,exist_ok=True)
    partial=out.with_name('video.partial.mp4')
    graph=('[2:v]scale=112:-1,format=rgba,colorchannelmixer=aa=0.30[logo];'
            '[0:v][logo]overlay=72:130:repeatlast=1[brand];[brand]subtitles='+subs.as_posix()+'[out]')
    with stage(api,'final composite encode'):
        api.run(['ffmpeg','-v','error','-y','-f','concat','-safe','0','-i',str(listing),'-i',str(source),
                 '-i',str(watermark),'-filter_complex_threads','2','-filter_complex',graph,'-map','[out]','-map','1:a:0',
                 '-t',str(span),'-c:v','libx264','-threads:v','2','-preset','veryfast','-crf','21','-pix_fmt','yuv420p',
                 '-c:a','aac','-b:a','160k','-ar','48000','-ac','2','-af','asetpts=PTS-STARTPTS,loudnorm=I=-16:TP=-1.5:LRA=11',
                 '-movflags','+faststart',str(partial)],timeout=300)
    with stage(api,'final geometry and decode'):
        q=api.media_quality(partial,span)
    if abs(q['duration_seconds']-span)>.18:
        raise api.Hold('Official range output duration changed')
    partial.replace(out)
    with stage(api,'continuous original audio waveform'):
        audio_proof=exchange_story.verified_source_audio(source,out,0,span,api)
    q.update(source_frame_proof=source_proof,source_pixel_differences=diffs,source_audio_proof=audio_proof,
             audio_edit='original continuous public-domain speech; no narration/music',caption_timing='reviewed word timestamps',
             source_overlay_removed='reviewed source crops above promotional QR',brand_watermark='ZENTR logo at 30%')
    review={'schema_version':3,'job_id':entry['id'],'status':'REVIEW_REQUIRED','content_type':'verified_exchange',
            'bounded_source':True,'editorial_category':r['curated_category'],'video_sha256':api.digest(out),
            'source_media_sha256':api.digest(source),'source_upstream_sha1':r['upstream_sha1'],
            'source_recipe_sha256':exchange_story.recipe_hash(r),'editorial_gate_version':api.EDITORIAL_GATE_VERSION,
            'generated_at':api.now(),'source_range':r['source_range'],'absolute_source_range':r['absolute_source_range'],
            'transcript_words':r['transcript_words'],'story_arc':r['story_arc'],'shots':r['shots'],
            'plan':{'title':r['title'],'description':r['description']},'quality':q,
            'soundtrack':{'mode':'none','embedded':False,'reason':'keep the original speech'},
            'attribution':{'creator':r['creator'],'url':r['attribution_url'],'license':r['license'],'license_url':r['license_url'],'official_url':r['official_url']},
            'publishing':'disabled; human review required'}
    with stage(api,'final encoded speech verification'):
        speech_integrity.ensure(review,out,api)
    if not verify(review,api):
        raise api.Hold('Bounded official source delivery proof failed')
    api.atomic_json(out.parent/'review.json',review)
    (out.parent/'caption.txt').write_text(r['title']+'\n\n'+r['description']+'\n\nSource: '+r['official_url']+'\nContext: '+r['facts_source']+'\nCredit: '+r['creator'])
    entry.update(status='REVIEW_REQUIRED',video_sha256=review['video_sha256'],completed_at=api.now());entry.pop('blocker',None)
    return out


def verify(review,api):
    try:
        r=next(r for r in public_media.dvids_catalog() if r.get('bounded_source') is True
               and exchange_story.recipe_hash(r)==review.get('source_recipe_sha256'))
        validate(r,api)
        q=review['quality'];source=q['source_frame_proof'];audio=q['source_audio_proof'];diff=q['source_pixel_differences']
        span=r['source_range']['end']
        return bool(review['editorial_gate_version']==api.EDITORIAL_GATE_VERSION
                    and review['source_upstream_sha1']==r['upstream_sha1']
                    and all(review[k]==r[k] for k in ('story_arc','shots','source_range','absolute_source_range','transcript_words'))
                    and review['plan']=={'title':r['title'],'description':r['description']}
                    and review['attribution']['official_url']==r['official_url']
                    and review['editorial_category']==r['curated_category']
                    and q['decode']=='passed' and q['dimensions']==[1080,1920] and abs(q['duration_seconds']-span)<=.18
                    and source['pass'] is True and source['source_sha256']==review['source_media_sha256']
                    and len(source['mean_absolute_errors'])==len(r['frame_references'])
                    and max(source['mean_absolute_errors'])<=8
                    and len(diff)==len(r['shots'])-1 and sum(d>=12 for d in diff)>=2
                    and audio['pass'] is True and audio['video_sha256']==review['video_sha256']
                    and audio['source_start']==0 and audio['source_end']==span
                    and audio['windows']>=32 and audio['active_windows']>=20 and audio['minimum_similarity']>=.90
                    and not review['soundtrack']['embedded'] and speech_integrity.verified(review))
    except (StopIteration,KeyError,TypeError,ValueError,api.Hold):
        return False
