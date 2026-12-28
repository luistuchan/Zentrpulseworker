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
from caption_policy import public_text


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
        if (job.get('content_type')!='verified_exchange' or media.get('bounded_source') is not True
                or job.get('attempts',0)>=5 or not public_media.fresh_source(media)):
            continue
        blocker=job.get('blocker')
        # Transport refused to yield frames on the runner, but the approved
        # original public-domain speech interval was captured independently.
        # Migrate only the same exact reviewed recipe with its new hashed asset.
        if (job.get('status')=='WAITING' and blocker=='Approved official speech range: empty media response; no bypass or rapid retry'
                and not job.get('official_range_staged_recovery')):
            candidate=next((r for r in public_media.dvids_catalog() if r.get('staged_source')
                            and all(media.get(k)==v for k,v in r.items() if k!='staged_source')),None)
            if candidate:
                try:
                    validate(candidate,api)
                except api.Hold:
                    continue
                job.update(media={**media,**candidate},official_range_staged_recovery=True,
                           editorial_recheck_pending=True)
                count+=1
                continue
        if job.get('status')!='HOLD':
            continue
        marker=(
            'official_range_diagnostic_retry'
            if blocker=='Local media command failed; check dependencies or asset integrity'
            else 'official_range_capture_repair'
            if blocker=='Official range source duration probe: Local media command failed: ffprobe: invalid input'
            else 'official_range_luma_repair'
            if blocker=='Official range differs from reviewed event frames' and media.get('staged_source')
            # Exact artifact #457 had the preserved final ordinal independently
            # recognized; the 100ms tail guard included the known prior word.
            # Revalidate only this actual reviewed mission, never generic speech holds.
            else 'official_range_verified_tail_repair'
            if (blocker=='Final speech integrity: missing or mismatched words at 0.00s; reject draft rather than deliver'
                and media.get('official_video_id')=='HTJjdMPllkQ'
                and media.get('staged_source',{}).get('sha256')=='0a680226c5149345b03c9b83ee6341cf1e8d738cec8652c786ff97b82f6e6947')
            else None)
        if not marker or job.get(marker):
            continue
        try:
            validate(media,api)
        except api.Hold:
            continue
        job.update(status='WAITING',editorial_recheck_pending=True)
        job[marker]=True
        count+=1
    return count


def minimum_reviewed_span(r):
    # A complete independently reviewed joke may be shorter than an exchange.
    # Keep natural speech and the complete payoff rather than adding filler.
    # Only exact staged catalog recipes qualify; all other cases stay at 16s.
    return 13 if r.get('complete_joke') is True and r.get('staged_source') else 16


def opening_review(r,api):
    # A title and a crop are not proof of a hook. A speech-first excerpt
    # needs independently reviewed plain context and a complete payoff.
    # Unclear scenic/technical commentary belongs in a separately authored
    # story with a contextual spoken intro, not this continuous-audio lane.
    opening=r.get('opening_review',{})
    context=opening.get('context','')
    payoff=opening.get('payoff','')
    if (opening.get('mode') not in ('dialogue','action')
            or context!=r.get('context') or not 4<=len(context.split())<=11
            or len(context)>66 or not 7<=len(payoff.split())<=24
            or any(c in context+payoff for c in '{}\n\r')
            or re.match(r'^(?:watch this|you won.t believe|have you ever wondered|what happens next)\b',context,re.I)):
        raise api.Hold('Editorial gate: no specific self-contained opening context and payoff')
    # A scenic excerpt cannot lean on an unexplained running commentary.
    if opening['mode']=='action':
        first=' '.join(w['word'] for w in r['transcript_words'][:8])
        if re.match(r'^(?:and|but|so|there|this|that|it|he|she|they|again|uh|um)\b',first,re.I):
            raise api.Hold('Editorial gate: visual action needs a plain-language narrated setup before original commentary')
    return opening


def native_action_progress(source, shots, cutaways, api):
    """Measure uncropped underlying imagery, never artificial crop/zoom changes."""
    frames=[]
    duration=float(shots[-1]['end'])
    samples=[min(i*2.,duration-.15) for i in range(math.ceil(duration/2))]
    for t in samples:
        shot=next(s for s in shots if s['start']<=t<s['end'])
        path=source
        offset=t
        if 'cutaway' in shot:
            path=cutaways[shot['cutaway']][0]
            offset=t-shot['start']
        frame=api.run(['ffmpeg','-v','error','-ss',f'{offset:.3f}','-i',str(path),
                       '-frames:v','1','-vf','scale=96:54,format=gray','-threads:v','1','-f','rawvideo','-'],timeout=30)
        if len(frame)!=96*54:
            raise api.Hold('Editorial gate: native visual progress could not be measured')
        frames.append(frame)
    diffs=[round(sum(abs(a-b) for a,b in zip(x,y))/len(x),2)
           for x,y in zip(frames,frames[1:])]
    times=[0.]+[t for t,d in zip(samples[1:],diffs) if d>=12.]+[duration]
    longest=round(max(b-a for a,b in zip(times,times[1:])),3)
    result={'native_luma_differences':diffs,'sample_times':samples,'longest_unchanged_seconds':longest,
            'pass':longest<=8. and sum(d>=12. for d in diffs)>=2}
    if not result['pass']:
        raise api.Hold('Editorial gate: visually stagnant original footage; crop changes do not count as action')
    return result


def validate(media, api):
    r = next((x for x in public_media.dvids_catalog() if x.get('bounded_source') is True
              and all(media.get(k)==v for k,v in x.items())),None)
    if not r or not public_media.verified_editorial_exchange(r) or r.get('editorial_veto'):
        raise api.Hold('Official range requires exact reviewed catalog record')
    try:
        a,b=r['absolute_source_range']['start'],r['absolute_source_range']['end']
        span=r['source_range']['end']
        min_span=minimum_reviewed_span(r)
        if not (0<=a<b<=r['duration_seconds'] and min_span<=span<=30 and abs(b-a-span)<.01
                and r['source_range']['start']==0):
            raise ValueError()
        words=r['transcript_words']
        if len(words)<20 or not all(0<=w['start']<=w['end']<=span and w['word'] for w in words):
            raise ValueError()
        nasa=public_media.verified_nasa_hls(r)
        opening_review(r,api)
        if not .10<=words[0]['start']<=(.70 if nasa else .35) or span-words[-1]['end']<.10:
            raise ValueError()
        if not all(len(r['story_arc'][k].split())>=5 for k in ('setup','development','resolution')):
            raise ValueError()
        shots=r['shots']
        if not 4<=len(shots)<=7 or abs(shots[0]['start'])>.001 or abs(shots[-1]['end']-span)>.001:
            raise ValueError()
        cutaways=r.get('visual_cutaways',[])
        if cutaways and not nasa:raise ValueError()
        for c in cutaways:
            ca,cb=c['absolute_source_range']['start'],c['absolute_source_range']['end']
            if not (0<=ca<cb<=r['duration_seconds'] and 1.3<=cb-ca<=5.5 and len(c['source_segments'])<=2 and
                    all(re.fullmatch(r'master_1080_[0-9]+[.]ts',x) for x in c['source_segments']) and
                    len(c['frame_references'])>=2 and all(0<x['at']<cb-ca and len(base64.b64decode(x['pixels_b64'],validate=True))==576 for x in c['frame_references'])):
                raise ValueError()
            staged=c['staged_source']
            if not re.fullmatch(r'assets/official-reviewed/[A-Za-z0-9_-]+[.]mp4',staged['path']) or not re.fullmatch(r'[a-f0-9]{64}',staged['sha256']) or not 32768<=staged['size_bytes']<=10_000_000:
                raise ValueError()
        for i,s in enumerate(shots):
            w,h,x,y=s['crop']
            wide=nasa and s.get('mode')=='wide_context'
            if wide:
                # Keep both astronaut and pump visible; 60%+ foreground height.
                crop_ok=850<=w<=1000 and 1000<=h<=1080 and h/w>=1.06
            elif nasa:
                crop_ok=430<=w<=608 and 768<=h<=1080 and abs(w/h-9/16)<.005
            else:
                crop_ok=430<=w<=600 and 768<=h<=864 and abs(w/h-9/16)<.005
            if not (1.3<=s['end']-s['start']<=5.5 and crop_ok
                    and x>=0 and y>=0 and x+w<=1920 and y+h<=(1080 if nasa else 880)
                    and s['subject']):
                raise ValueError()
            if 'cutaway' in s:
                c=cutaways[s['cutaway']]
                if abs(c['absolute_source_range']['end']-c['absolute_source_range']['start']-(s['end']-s['start']))>.05 or not s.get('time_label'):
                    raise ValueError()
            if i and (abs(shots[i-1]['end']-s['start'])>.001 or s['crop']==shots[i-1]['crop']):
                raise ValueError()
        if r.get('staged_source'):
            staged=r['staged_source']
            if (not re.fullmatch(r'assets/official-reviewed/[A-Za-z0-9_-]+[.]mp4', staged['path'])
                    or not re.fullmatch(r'[a-f0-9]{64}',staged['sha256'])
                    or not 32_768<=staged['size_bytes']<=10_000_000):
                raise ValueError()
        if len(r['frame_references'])<3 or not all(0<x['at']<span and len(base64.b64decode(x['pixels_b64'],validate=True))==576 for x in r['frame_references']):
            raise ValueError()
    except (KeyError,ValueError,TypeError,IndexError):
        raise api.Hold('Official range lacks independently reviewed complete speech and framing') from None
    return r


def reverify(r,api):
    validate(r,api)
    # Independent official VideoObject ID / public domain / source date / exact
    # original byte identifier must still match. No headline-only approval.
    if public_media.verified_nasa_hls(r):
        import nasa_hls
        return nasa_hls.reverify(r,api)
    return any(all(x.get(k)==r[k] for k in ('official_video_id','official_url','source_url','attribution_url',
                  'recorded_on','upstream_sha1'))
               and x['source_size_bytes']==r['size_bytes']
               and abs(x['duration_seconds']-r['duration_seconds'])<.25
               for x in official_media.discover(api))


def capture_preflight(r,path,api):
    """A successful FFmpeg exit does not prove that the capture has media."""
    if not path.is_file() or path.stat().st_size<32_768:
        raise api.Wait('Official range transfer yielded an empty or incomplete media file')
    try:
        data=api.probe(path)
        streams=data.get('streams',[])
        v=next((x for x in streams if x.get('codec_type')=='video'),{})
        duration=float(data['format']['duration'])
        if ((v.get('width'),v.get('height'))!=(1920,1080)
                or not any(x.get('codec_type')=='audio' for x in streams)
                or abs(duration-r['source_range']['end'])>.25):
            raise api.Wait('Official range capture has incomplete streams or wrong duration')
        api.run(['ffmpeg','-v','error','-xerror','-i',str(path),'-map','0:v:0','-map','0:a:0','-f','null','-'])
    except (api.Hold,OSError,KeyError,ValueError,TypeError):
        raise api.Wait('Official range transfer did not produce a fully decodable media file') from None


def fetch(r,path,api):
    if not reverify(r,api):
        raise api.Wait('Official range rights or exact original file identity no longer verified')
    api.public_url(r['source_url'])
    start=r['absolute_source_range']['start']
    temporary=path.with_name(path.stem+'.partial.mkv')
    temporary.unlink(missing_ok=True)
    try:
        # Abort on a zero-frame or partial source instead of caching it. Limit
        # transfer to the already reviewed speech interval, never the full file.
        subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-abort_on','empty_output+empty_output_stream',
                        '-rw_timeout','20000000','-ss',str(start),'-i',r['source_url'],
                        '-t',str(r['source_range']['end']),'-map','0:v:0','-map','0:a:0','-c:v','libx264','-threads:v','2',
                        '-preset','veryfast','-crf','18','-c:a','pcm_s16le','-y',str(temporary)],
                       check=True,capture_output=True,timeout=180)
        capture_preflight(r,temporary,api)
        frame_proof(r,temporary,api)
        temporary.replace(path)
    except (OSError,subprocess.SubprocessError) as exc:
        detail=(getattr(exc,'stderr',b'') or b'')
        if isinstance(detail,bytes):
            detail=detail.decode(errors='replace')
        reason=next((label for label,pat in (
            ('HTTP 429 rate limited',r'429|too many requests'),
            ('HTTP 403 access refused',r'403|forbidden'),
            ('empty media response',r'empty output|nothing was encoded|no filtered frames'),
            ('incomplete media response',r'end of file|file ended prematurely|invalid data'),
            ('resource exhaustion',r'no space left|cannot allocate memory|resource temporarily unavailable'))
            if re.search(pat,detail,re.I)), 'source transport or encoder unavailable')
        raise api.Wait('Approved official speech range: '+reason+'; no bypass or rapid retry') from None
    finally:
        temporary.unlink(missing_ok=True)


def frame_proof(r,source,api):
    # FFmpeg 8 on ubuntu-latest may emit limited-range grayscale, while
    # FFmpeg 7 emitted full-range grayscale with the same scale filter.
    # Compare the native luma plane using fixed 60x60 area averages and
    # explicit studio-to-full conversion; preserve independent refs and
    # the exact same maximum mean absolute error (8).
    import numpy as np
    scores=[]
    for ref in r['frame_references']:
        raw=api.run(['ffmpeg','-v','error','-ss',str(ref['at']),'-i',str(source),'-frames:v','1',
                     '-vf','extractplanes=y','-threads:v','1','-f','rawvideo','-'])
        expected=base64.b64decode(ref['pixels_b64'])
        if len(raw)!=1920*1080 or len(expected)!=576:
            raise api.Hold('Official range could not decode reference frame')
        # The independently reviewed catalog is 1920x1080, limited-range
        # BT.709. No scaler or platform color-range inference is involved.
        y=np.frombuffer(raw,dtype=np.uint8).reshape(18,60,32,60).mean(axis=(1,3))
        actual=np.clip(np.rint((y-16)*255/219),0,255).astype(np.uint8).ravel()
        want=np.frombuffer(expected,dtype=np.uint8)
        scores.append(round(float(np.mean(np.abs(actual.astype(float)-want))),3))
    print('Official range frame proof: '+json.dumps(scores),flush=True)
    if max(scores)>8:
        raise api.Hold('Official range differs from reviewed event frames')
    return {'pass':True,'mean_absolute_errors':scores,'source_sha256':api.digest(source)}


def staged_capture(r,api):
    spec=r['staged_source']
    root=Path(__file__).resolve().parent
    base=root/'assets'/'official-reviewed'
    path=root/spec['path']
    if (path.parent!=base or path.is_symlink() or not path.is_file()
            or path.stat().st_size!=spec['size_bytes'] or api.digest(path)!=spec['sha256']):
        raise api.Hold('Official reviewed source asset is absent or hash mismatch')
    # The file is only the previously reviewed, music-free government speech.
    # Its source identity and recency still must be independently verified.
    if not reverify(r,api):
        raise api.Wait('Official staged source identity no longer verified')
    capture_preflight(r,path,api)
    frame_proof(r,path,api)
    return path


def verified_cutaway(c,api):
    root=Path(__file__).resolve().parent;spec=c['staged_source'];path=root/spec['path']
    if path.parent!=root/'assets'/'official-reviewed' or path.is_symlink() or not path.is_file() or path.stat().st_size!=spec['size_bytes'] or api.digest(path)!=spec['sha256']:
        raise api.Hold('NASA cutaway asset absent or hash mismatch')
    streams=api.probe(path)['streams']
    if not any(x.get('codec_type')=='video' and (x.get('width'),x.get('height'))==(1920,1080) for x in streams) or any(x.get('codec_type')=='audio' for x in streams):
        raise api.Hold('NASA cutaway must be exact original video only')
    span=c['absolute_source_range']['end']-c['absolute_source_range']['start']
    if abs(api.duration(path)-span)>.18:
        raise api.Hold('NASA cutaway duration changed')
    api.run(['ffmpeg','-v','error','-xerror','-i',str(path),'-map','0:v:0','-f','null','-'])
    return path,frame_proof(c,path,api)


def render(entry,target,*,api):
    r=validate(entry['media'],api)
    folder=api.WORK/entry['id'];folder.mkdir(parents=True,exist_ok=True)
    if r.get('staged_source'):
        with stage(api,'verified staged original capture'):
            source=staged_capture(r,api)
        return render_local(entry,r,source,folder,target,api=api)
    source=folder/'official-range.mkv'
    if source.is_file():
        try:
            with stage(api,'cached source capture preflight'):
                capture_preflight(r,source,api)
        except api.Wait:
            # Repair the concrete production failure: an invalid MKV was
            # retained from the first capture and skipped on subsequent runs.
            source.unlink(missing_ok=True)
            print('Official range: discarded an invalid cached source capture',flush=True)
    if not source.is_file():
        with stage(api,'bounded source retrieval'):
            fetch(r,source,api)
    else:
        with stage(api,'cached source provenance'):
            if not reverify(r,api):
                raise api.Wait('Official range rights or original file identity changed')
    return render_local(entry,r,source,folder,target,api=api)


def render_local(entry,r,source,folder,target,*,api):
    r=validate(r,api);span=r['source_range']['end']
    with stage(api,'source duration probe'):
        duration=api.duration(source)
    if not minimum_reviewed_span(r)<=span<=min(30,target*1.25) or abs(duration-span)>.25:
        raise api.Hold('Official range has wrong length')
    with stage(api,'source stream probe'):
        raw=api.probe(source)['streams']
    v=next((x for x in raw if x['codec_type']=='video'),{})
    if (v.get('width'),v.get('height'))!=(1920,1080) or not any(x['codec_type']=='audio' for x in raw):
        raise api.Hold('Reviewed original speech geometry or audio changed')
    with stage(api,'source frame fingerprint'):
        source_proof=frame_proof(r,source,api)
    nasa=public_media.verified_nasa_hls(r)
    cutaways=[verified_cutaway(c,api) for c in r.get('visual_cutaways',[])]
    opening=opening_review(r,api)
    progress=native_action_progress(source,r['shots'],cutaways,api) if opening['mode']=='action' else None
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
        video_source,start=source,s['start']
        if 'cutaway' in s:video_source,start=cutaways[s['cutaway']][0],0
        if s.get('mode')=='wide_context' and nasa:
            render_filter=(f'crop={w}:{h}:{x}:{y},split=2[fg][bg];'
                '[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=32:4[blur];'
                '[fg]scale=1080:-2[front];[blur][front]overlay=(W-w)/2:(H-h)/2,setsar=1,fps=30')
            filter_args=['-filter_complex_threads','2','-filter_complex',render_filter]
        else:
            filter_args=['-vf',f'crop={w}:{h}:{x}:{y},scale=1080:1920:flags=lanczos,setsar=1,fps=30']
        with stage(api,f'shot {i+1} encode'):
            api.run(['ffmpeg','-v','error','-y','-ss',str(start),'-i',str(video_source),
                     '-t',str(s['end']-s['start']),'-an',*filter_args,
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
        audio_proof=exchange_story.verified_source_audio(source,out,0,span,api,minimum_seconds=minimum_reviewed_span(r))
    q.update(opening_review=opening,native_action_progress=progress,source_frame_proof=source_proof,source_pixel_differences=diffs,source_audio_proof=audio_proof,
             audio_edit='original continuous public-domain speech; no narration/music',caption_timing='reviewed word timestamps',
             source_overlay_removed='NASA editorial crop with credit retained' if nasa else 'reviewed source crops above promotional QR',
             cutaway_frame_proofs=[proof for _,proof in cutaways],brand_watermark='ZENTR logo at 30%')
    review={'schema_version':3,'job_id':entry['id'],'status':'REVIEW_REQUIRED','content_type':'verified_exchange',
            'bounded_source':True,'editorial_category':r['curated_category'],'video_sha256':api.digest(out),
            'source_media_sha256':api.digest(source),'source_upstream_sha1':r.get('upstream_sha1'),
            'source_upstream_sha256':r.get('upstream_manifest_sha256'),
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
    (out.parent/'caption.txt').write_text(public_text(r['title'])+'\n\n'+public_text(r['description'])+'\n\nSource: '+r['official_url']+'\nContext: '+r['facts_source']+'\nCredit: '+r['creator'])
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
                    and review.get('source_upstream_sha1')==r.get('upstream_sha1')
                    and review.get('source_upstream_sha256')==r.get('upstream_manifest_sha256')
                    and (not r.get('staged_source') or review['source_media_sha256']==r['staged_source']['sha256'])
                    and all(review[k]==r[k] for k in ('story_arc','shots','source_range','absolute_source_range','transcript_words'))
                    and review['plan']=={'title':r['title'],'description':r['description']}
                    and review['attribution']['official_url']==r['official_url']
                    and review['editorial_category']==r['curated_category']
                    and q['decode']=='passed' and q['dimensions']==[1080,1920] and abs(q['duration_seconds']-span)<=.18
                    and source['pass'] is True and source['source_sha256']==review['source_media_sha256']
                    and len(source['mean_absolute_errors'])==len(r['frame_references'])
                    and max(source['mean_absolute_errors'])<=8
                    and len(q.get('cutaway_frame_proofs',[]))==len(r.get('visual_cutaways',[]))
                    and all(proof['pass'] is True and proof['source_sha256']==c['staged_source']['sha256']
                            and len(proof['mean_absolute_errors'])==len(c['frame_references']) and max(proof['mean_absolute_errors'])<=8
                            for proof,c in zip(q.get('cutaway_frame_proofs',[]),r.get('visual_cutaways',[])))
                    and q.get('opening_review')==opening_review(r,api)
                    and (r['opening_review']['mode']=='dialogue' or (q.get('native_action_progress',{}).get('pass') is True and q['native_action_progress']['longest_unchanged_seconds']<=8 and sum(d>=12 for d in q['native_action_progress']['native_luma_differences'])>=2))
                    and len(diff)==len(r['shots'])-1 and sum(d>=12 for d in diff)>=2
                    and audio['pass'] is True and audio['video_sha256']==review['video_sha256']
                    and audio['source_start']==0 and audio['source_end']==span
                    and audio['windows']>=math.ceil(minimum_reviewed_span(r)*2)
                    and audio['active_windows']>=math.ceil(minimum_reviewed_span(r)*1.25) and audio['minimum_similarity']>=.90
                    and not review['soundtrack']['embedded'] and speech_integrity.verified(review))
    except (StopIteration,KeyError,TypeError,ValueError,api.Hold):
        return False
