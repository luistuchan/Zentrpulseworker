"""Render a previously source-checked real action clip, without stock or paid AI.

Only the repository's bounded DVIDS editorial catalog can authorize this lane.
The narration and scene ranges are explicitly reviewed against the actual
original footage and official item. They are never invented by a fallback.
"""
import base64
import hashlib
import json
import math
import os
from pathlib import Path

import clipper
import public_media

CONTENT_TYPE = 'verified_action_story'
TIMING_HOLD = 'Action edit does not fit the requested duration without padding'


def recipe_hash(media):
    return hashlib.sha256(json.dumps(media, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode()).hexdigest()


def catalog_record(media):
    """Return the actual checked record rather than arbitrary job additions."""
    return next((record for record in public_media.dvids_catalog()
                 if record.get('format') == 'action_story'
                 and all(media.get(k) == v for k, v in record.items())
                 and (public_media.verified_dvids_source(record) or public_media.verified_commons_film(record))), None)


def validate_recipe(media, api):
    record = catalog_record(media)
    if not record:
        raise api.Hold('Action story requires an exact, currently checked first-party recipe')
    if record.get('editorial_veto'):
        raise api.Hold('Action story rejected in actual finished-video editorial review')
    scenes = record.get('scenes', [])
    # Explicit opening text is factual, bounded and rendered from frame one.
    title=record.get('opening_title')
    if title is not None and (not isinstance(title,str) or not 4<=len(title.split())<=10 or len(title)>60 or any(c in title for c in '{}\n\r')):
        raise api.Hold('Action opening needs a short, specific factual context title')
    arc=record.get('story_arc',{})
    phases=[arc.get(k) for k in ('setup','development','resolution')]
    if (not all(isinstance(part,list) and part for part in phases)
            or [sid for part in phases for sid in part]!=[scene.get('id') for scene in scenes]
            or not all(isinstance(arc.get(k),str) and len(arc[k].split())>=5
                       for k in ('visible_setup','visible_development','visible_resolution'))):
        raise api.Hold('Action story requires explicitly reviewed visible setup, developing action and resolution')
    facts = record.get('facts', {})
    window = record.get('duration_window')
    if (not isinstance(window,list) or len(window)!=2 or not all(type(x) in (int,float) for x in window)
            or not 16<=window[0]<window[1]<=30):
        raise api.Hold('Action story needs an explicit reviewed short-form duration window')
    if (not isinstance(scenes, list) or not 5 <= len(scenes) <= 8
            or not isinstance(facts, dict) or len(facts) < 3
            or len(record.get('source_sha256', '')) != 64
            or not any(k in record.get('source_audio_verified','') for k in ('effectively silent','original speech'))):
        raise api.Hold('Action story is missing checked evidence, source hash or scene plan')
    silent_film=public_media.verified_commons_film(record)
    if record.get('provider')==public_media.LOC_SILENT_FILM_PROVIDER:
        try:
            sw,sh=record['source_geometry']
            rw,rh,rx,ry=record['fixed_review_roi']
            if not 1.0<=record['archive_contrast']<=1.4:
                raise ValueError()
            if not all(type(n) is int and n>=0 for n in (sw,sh,rw,rh,rx,ry)) or not (.4*sw<=rw<=sw and .8*sh<=rh<=sh and rx+rw<=sw and ry+rh<=sh):
                raise ValueError()
        except (ValueError,KeyError,TypeError):
            raise api.Hold('Archival performance requires a single fixed source-pixel review region') from None
    last = -1.
    ids = set()
    source_modes=[]
    for scene in scenes:
        try:
            start, end = float(scene['start']), float(scene['end'])
            focus = scene['focus']
            sid = scene['id']
            mode=scene.get('audio_mode','narration')
            source_modes.append(mode)
            if (mode not in ('narration','original','silent_visual') or not math.isfinite(start) or not math.isfinite(end) or start < last
                    or not 0 <= start < end <= record['duration_seconds']
                    or not 1.5 <= end-start <= 6.5 or sid in ids
                    or scene['claim_id'] not in facts or not scene['visual'].strip()
                    or (mode=='narration' and not 4 <= len(scene['narration'].split()) <= 16)
                    or (mode=='original' and (scene.get('narration') or not 1.3 <= end-start <= 5.5))
                    or (mode=='silent_visual' and (not silent_film or scene.get('narration') or not 1.3 <= end-start <= 5.5))
                    or not isinstance(focus, list) or len(focus) != 2
                    or not all(isinstance(v, (int, float)) and math.isfinite(v) and 0 <= v <= 1 for v in focus)):
                raise ValueError()
            if 'editorial_crop' in scene:
                if record.get('provider')!=public_media.LOC_SILENT_FILM_PROVIDER:
                    raise ValueError()
                cw,ch,cx,cy=scene['editorial_crop'];vw,vh=record['source_geometry']
                if not all(type(n) is int and n>=0 for n in (cw,ch,cx,cy)) or not (.45*vw<=cw<=vw and .70*vh<=ch<=vh and cx+cw<=vw and cy+ch<=vh):
                    raise ValueError()
            if mode=='original':
                words=scene.get('caption_words')
                if not isinstance(words,list) or len(words)<2 or not scene.get('transcript_method'):
                    raise ValueError()
                previous=start
                for word in words:
                    a,b=float(word['start']),float(word['end'])
                    if not start<=a<=b<=end or a<previous or not str(word['word']).strip():
                        raise ValueError()
                    previous=a
        except (KeyError, TypeError, ValueError, AttributeError):
            raise api.Hold('Action story scene lacks bounded matching footage and a checked factual line') from None
        last = end
        ids.add(sid)
    if silent_film and (not isinstance(record.get('context_title'),str) or not 5<=len(record['context_title'])<=65 or any(c in record['context_title'] for c in '{}\n\r')):
        raise api.Hold('Silent film must carry factual on-screen film title and year')
    if silent_film and ('original' in source_modes or source_modes.count('narration')<2 or 'silent_visual' not in source_modes
                       or any(a==b=='silent_visual' for a,b in zip(source_modes,source_modes[1:]))):
        raise api.Hold('Silent film needs meaningful contextual narration and bounded individual visual payoff beats, not dead air')
    if ('original' in source_modes) != ('original speech' in record.get('source_audio_verified','')):
        raise api.Hold('Original speech review and planned audio modes disagree')
    return record


def requeue_corrected_timing(state, api):
    """Reopen only a timing-held, never delivered, same-source recipe once.

    The independently selected footage and every factual line must be
    unchanged; the sole correction is its intentional duration window.
    """
    count=0
    for job in state.get('jobs',{}).values():
        if (job.get('category')!='local_fallback' or job.get('content_type')!=CONTENT_TYPE
                or job.get('status')!='HOLD' or job.get('blocker')!=TIMING_HOLD
                or job.get('attempts',0)>=5 or job.get('completed_at') or job.get('video_sha256')
                or job.get('action_timing_reopened')):
            continue
        old=job.get('media',{})
        for record in public_media.dvids_catalog():
            if (record.get('format')!='action_story' or old.get('source_url')!=record.get('source_url')
                    or old.get('source_sha256')!=record.get('source_sha256')
                    or old.get('duration_window')==record.get('duration_window')
                    or any(old.get(k)!=v for k,v in record.items() if k!='duration_window')):
                continue
            try: validate_recipe(record,api)
            except api.Hold: continue
            job.update(media={**record,'rights_confirmed':True,'rights_note':old.get('rights_note','Verified DVIDS item; review before posting')},
                       status='WAITING',blocker='Action story timing plan corrected; use natural paced narration without padding',
                       action_timing_reopened=True,editorial_recheck_pending=True)
            count+=1
            break
    return count


def requeue_corrected_speech(state, api):
    """Reopen a specific, independently reviewed speech-held recipe once.

    The original evidence, visual timing ranges and all other source metadata
    must be identical. Only explicitly identified misrecognized narration lines
    can change. This does not alter the final speech-check threshold or retry
    an ordinary failed/previously delivered source.
    """
    count=0
    for job in state.get('jobs',{}).values():
        if (job.get('category')!='local_fallback' or job.get('content_type')!=CONTENT_TYPE
                or job.get('status')!='HOLD' or not str(job.get('blocker','')).startswith('Final speech integrity:')
                or job.get('attempts',0)>=5 or job.get('completed_at') or job.get('video_sha256')
                or job.get('action_speech_reopened')):
            continue
        old=job.get('media',{})
        for record in public_media.dvids_catalog():
            revision=record.get('speech_revision')
            if not isinstance(revision,dict) or record.get('format')!='action_story':
                continue
            if (old.get('source_url')!=record.get('source_url')
                    or old.get('source_sha256')!=record.get('source_sha256')
                    or revision.get('blocker')!=job.get('blocker')
                    or revision.get('previous_recipe_sha256')!=job.get('action_timing',{}).get('recipe_sha256')
                    or any(old.get(k)!=v for k,v in record.items() if k not in ('scenes','speech_revision'))):
                continue
            # Bind the old exact catalog hash, rather than relying on matching
            # names alone. Source bounds, visual descriptions and facts cannot change.
            old_scenes=old.get('scenes',[]);new_scenes=record.get('scenes',[])
            if len(old_scenes)!=len(new_scenes):
                continue
            changed=[]
            valid=True
            for before,after in zip(old_scenes,new_scenes):
                if ({k:v for k,v in before.items() if k!='narration'}!={k:v for k,v in after.items() if k!='narration'}):
                    valid=False;break
                if before.get('narration')!=after.get('narration'):
                    if after.get('audio_mode','narration')!='narration' or not before.get('narration') or not after.get('narration'):
                        valid=False;break
                    changed.append(after['id'])
            if not valid or not changed or changed!=revision.get('corrected_scene_ids'):
                continue
            # Preserve the catalog's canonical numeric types. Queue transport
            # may serialize 168.0 as 168 while leaving its value unchanged.
            old_recipe={k:v for k,v in record.items() if k!='speech_revision'}
            old_recipe['scenes']=[{**after,'narration':before.get('narration')} for before,after in zip(old_scenes,new_scenes)]
            if recipe_hash(old_recipe)!=revision.get('previous_recipe_sha256'):
                continue
            try: validate_recipe(record,api)
            except api.Hold: continue
            job.update(media={**record,'rights_confirmed':True,'rights_note':old.get('rights_note','Verified item; review before posting')},
                       status='WAITING',blocker='Corrected the exact speech-held narration lines; final MP4 speech must verify',
                       action_speech_reopened=True,editorial_recheck_pending=True)
            count+=1
            break
    return count


def signature(source, at, api, fixed_roi=None, archive_filter=''):
    # Compare actual source pixels, not filenames, subtitle changes or shot IDs.
    data = api.run(['ffmpeg','-v','error','-ss',f'{at:.3f}','-i',str(source),
                    '-map','0:v:0','-frames:v','1','-vf',(('crop=%d:%d:%d:%d,' % tuple(fixed_roi)) if fixed_roi else '')+archive_filter+'scale=48:27,format=gray',
                    '-f','rawvideo','-'], timeout=30)
    if len(data) != 48*27:
        raise api.Hold('Action scene source frame could not be decoded')
    return data


def variation(frames, api):
    differences = [round(sum(abs(a-b) for a,b in zip(x,y))/len(x),2)
                   for x,y in zip(frames,frames[1:])]
    if sum(d >= 12. for d in differences) < 3:
        raise api.Hold('Action edit lacks at least three visibly distinct source views')
    return differences


def dense_motion_pairs(frames, times):
    # A rapid stunt can happen between start/middle/end probes. Require two
    # separate real decoded frame pairs with the SAME 12-point threshold,
    # instead of treating a single flash or defective frame as movement.
    candidates=[]
    for i,x in enumerate(frames):
        for j,y in enumerate(frames):
            if .5<=times[j]-times[i]<=2.0:
                d=round(sum(abs(a-b) for a,b in zip(x,y))/len(x),2)
                if d>=12:
                    candidates.append((d,times[i],times[j]))
    candidates.sort(reverse=True)
    for a in candidates:
        for b in candidates:
            if len({a[1],a[2],b[1],b[2]})==4:
                return [{'difference':d,'start':round(lo,3),'end':round(hi,3)} for d,lo,hi in (a,b)]
    return []


def verified_dense_motion(pairs, seconds):
    try:
        return (len(pairs)==2 and all(12<=p['difference']<=255 and .5<=p['end']-p['start']<=2.001
                and .1<=p['start']<p['end']<=seconds-.1 for p in pairs)
                and len({p[k] for p in pairs for k in ('start','end')})==4)
    except (KeyError,TypeError):
        return False


def verify_archival_silence(source,record,streams,api):
    import numpy as np
    audios=[x for x in streams if x['codec_type']=='audio']
    if len(audios)!=1:
        raise api.Hold('Archival source audio layout changed')
    channels=int(audios[0].get('channels',0));rate=int(audios[0].get('sample_rate',0))
    if not 1<=channels<=2 or not 8000<=rate<=48000:
        raise api.Hold('Archival source audio rate or channels changed')
    # No downmix: opposite-phase nonzero channels must never count as silence.
    pcm=api.run(['ffmpeg','-v','error','-i',str(source),'-map','0:a:0','-f','f32le','-'],timeout=120)
    samples=np.frombuffer(pcm,dtype='<f4')
    if len(samples)<(record['duration_seconds']-.25)*rate*channels or not np.isfinite(samples).all() or np.any(samples!=0):
        raise api.Hold('Archival source is not digitally silent; reject any soundtrack')
    return {'exact_zero':True,'decoded_samples':len(samples),'rate':rate,'channels':channels,'source_sha256':record['source_sha256']}


def get_source(record, folder, api):
    path = folder/'action-source.mp4'
    if path.is_file() and api.digest(path) != record['source_sha256']:
        path.unlink()
    if not path.is_file():
        # Reconfirm the exact URL in the official public embed before using it.
        other_urls={r.get('source_url') for r in public_media.dvids_catalog() if r != record}
        if not any(x == record for x in public_media.verified_dvids_candidates(api, excluded_urls=other_urls)):
            raise api.Wait('Official action source embed could not be reverified; retry later')
        raw, final, mime = api.http(record['source_url'],limit=250_000_000,retries=0)
        if (final != record['source_url'] or len(raw) != record['size_bytes']
                or not (mime.startswith('video/') or 'octet-stream' in mime)
                or hashlib.sha256(raw).hexdigest() != record['source_sha256']):
            raise api.Hold('Action source bytes no longer match reviewed footage')
        path.write_bytes(raw)
    if api.digest(path) != record['source_sha256']:
        raise api.Hold('Action source hash does not match reviewed footage')
    return path


def render(entry, target, *, api, budget=None):
    record = validate_recipe(entry.get('media', {}),api)
    folder=api.WORK/entry['id']; folder.mkdir(parents=True,exist_ok=True)
    source = get_source(record,folder,api)
    return render_verified(entry, record, source, folder, target, api=api, budget=budget)


def scene_audio_filter(mode):
    # EBU normalization of exact zero samples can emit NaN in AAC. Preserve
    # intentionally silent, visually verified film beats without gain.
    return 'anull' if mode=='silent_visual' else 'loudnorm=I=-16:TP=-1.5:LRA=11'


def render_verified(entry, record, source, folder, target, *, api, budget=None):
    return api.with_consistent_narrator(lambda: _render_verified(entry,record,source,folder,target,api=api,budget=budget))

def _render_verified(entry, record, source, folder, target, *, api, budget=None):
    """Common renderer, usable for an offline smoke test of the exact source."""
    record = validate_recipe(record,api)
    if api.digest(source) != record['source_sha256']:
        raise api.Hold('Action source hash does not match reviewed footage')
    if abs(api.duration(source)-record['duration_seconds']) > .25:
        raise api.Hold('Action source duration changed')
    streams=api.probe(source)['streams']
    video=next((x for x in streams if x['codec_type']=='video'),None)
    if not video:
        raise api.Hold('Action source has no video')
    scenes=record['scenes']
    silent_film=public_media.verified_commons_film(record)
    disclaimer='' if silent_film else public_media.DVIDS_DISCLAIMER
    archival=record.get('provider')==public_media.LOC_SILENT_FILM_PROVIDER
    fixed_roi=record['fixed_review_roi'] if archival else None
    archive_filter=f"eq=contrast={record['archive_contrast']:.2f}:brightness=-0.02," if archival else ''
    silent_proof=None
    if archival:
        if [video.get('width'),video.get('height')]!=record['source_geometry']:
            raise api.Hold('Archival source geometry changed')
        # The authoritative preservation file may have a digitally empty AAC
        # track. Verify every decoded sample, not a metadata claim or muted audio.
        silent_proof=verify_archival_silence(source,record,streams,api)
    elif silent_film and any(x['codec_type']=='audio' for x in streams):
        raise api.Hold('Silent motion picture source unexpectedly has audio; reject rather than fetch or embed a soundtrack')
    # If the original contains the moment, keep the original words and sound.
    # Narration only sets the stage where the reviewed source has no useful speech.
    modes=[s.get('audio_mode','narration') for s in scenes]
    if 'original' in modes and not any(x['codec_type']=='audio' for x in streams):
        raise api.Hold('Action story missing its checked original audio')
    timings=[]
    for scene,mode in zip(scenes,modes):
        if mode=='original':
            voice,secs=None,scene['end']-scene['start']
        elif mode=='silent_visual':
            secs=scene['end']-scene['start'];voice=folder/(scene['id']+'-visual-only.wav')
            api.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','anullsrc=r=48000:cl=mono',
                     '-t',f'{secs:.3f}','-c:a','pcm_s16le',str(voice)])
        else:
            voice,secs=api.narration(scene,folder,{},budget)
        if not 1.3 <= secs <= min(5.5,scene['end']-scene['start']):
            raise api.Hold('Action narration does not fit its reviewed source shot')
        timings.append((voice,secs))
    target_duration=sum(seconds for _,seconds in timings)
    lower,upper=record['duration_window']
    upper=min(upper,target*1.25)
    entry['action_timing']={'scene_seconds':[round(n,3) for _,n in timings],
                            'natural_narration_seconds':round(target_duration,3),
                            'accepted_seconds':[lower,upper],'recipe_sha256':recipe_hash(record)}
    phase_lengths=[sum(n for scene,(_,n) in zip(scenes,timings) if scene['id'] in record['story_arc'][phase])
                   for phase in ('setup','development','resolution')]
    if phase_lengths[0] > target_duration*.40 or phase_lengths[1] < target_duration*.25 or phase_lengths[2] < target_duration*.20:
        raise api.Hold('Action story pacing lacks visible development or resolution; no extended setup or filler')
    if silent_film and sum(n for (_,n),mode in zip(timings,modes) if mode=='silent_visual')>target_duration*.45:
        raise api.Hold('Silent film visual beats are too long relative to contextual story')
    if not lower <= target_duration <= upper:
        raise api.Hold(TIMING_HOLD)
    review_frames=[signature(source,s['start']+n/2,api,fixed_roi,archive_filter) for s,(_,n) in zip(scenes,timings)]
    if archival and any(sum(v in (0,255) for v in frame)/len(frame)>.01 for frame in review_frames):
        raise api.Hold('Archival contrast adjustment clips original visual detail')
    pixel_differences=variation(review_frames,api)
    # Compare all scenes within the SAME fixed source region for an archival
    # stage act; never count an artificial zoom or changed crop as real motion.
    # Verify at least three separate actual moving beats as an additional check.
    roi_motion={}
    if archival:
        for scene,(_,seconds) in zip(scenes,timings):
            f=[signature(source,scene['start']+t,api,fixed_roi,archive_filter) for t in (.1,seconds/2,seconds-.1)]
            roi_motion[scene['id']]=[round(sum(abs(a-b) for a,b in zip(x,y))/len(x),2) for x,y in zip(f,f[1:])]
        if sum(max(d)>=7 for d in roi_motion.values())<3:
            raise api.Hold('Archival action lacks three genuine source-motion beats')
    watermark=folder/'pulse-watermark.png'
    watermark.write_bytes(base64.b64decode((Path(__file__).resolve().parent/'assets'/'pulse-watermark.png.b64').read_text().strip(),validate=True))
    parts=[];framing=[];silent_motion={};dense_motion={}
    for scene,(voice,secs),mode in zip(scenes,timings,modes):
        subs=folder/(scene['id']+'.ass'); part=folder/(scene['id']+'-action.mp4')
        if mode=='original':
            clipper.caption_file(scene['caption_words'],scene['start'],scene['end'],subs,api,margin_v=345)
        else:
            api.captions(scene['narration'],secs,subs)
        clipper.append_nonendorsement(subs,secs,api,disclaimer)
        if scene['id']==scenes[0]['id'] and record.get('opening_title'):
            title=record['opening_title']
            if not 4<=len(title.split())<=10 or len(title)>60 or any(c in title for c in '{}\n\r'):
                raise api.Hold('Action opening needs a short, specific factual context title')
            with subs.open('a') as f:
                f.write(f'Dialogue: 1,0:00:00.00,{api.ass_time(min(3.,secs))},Default,,0,0,0,,'+r'{\an8\pos(540,240)\fs56\bord4}'+title+'\n')
                f.write(f'Dialogue: 1,0:00:00.00,{api.ass_time(min(3.,secs))},Default,,0,0,0,,'+r'{\an8\pos(540,315)\fs39\bord3}'+record['recorded_on']+' • ORIGINAL FOOTAGE\n')
        if silent_film and scene['id']==scenes[0]['id']:
            with subs.open('a') as f:
                f.write(f'Dialogue: 1,0:00:00.00,{api.ass_time(min(3.,secs))},Default,,0,0,0,,{{\\an8\\pos(540,285)\\fs48\\bord3}}{record["context_title"]}\n')
        # These narrow A/B source ranges have been checked to show the exact
        # rescue. Preserve the actual subject with a modest tracking-free crop.
        border=tuple(scene['editorial_crop']) if archival and 'editorial_crop' in scene else api.detect_letterbox(source,secs,scene['start'])
        focus=scene['focus']
        if border:
            bw,bh,bx,by=border;vw,vh,_=api.picture_geometry(video)
            focus=(max(0.,min(1.,(focus[0]*vw-bx)/bw)),max(0.,min(1.,(focus[1]*vh-by)/bh)))
        graph,meta=api.adaptive_framing(video,focus,border,label='v',illustrative=not (silent_film and scene.get('preserve_context') is True),subject_focus=scene.get('tight') is True)
        if archival:
            # Apply the same mild fixed contrast restoration that is verified
            # on the original source review samples, not invented detail.
            graph=graph.replace('[0:v]setpts=PTS-STARTPTS,','[0:v]setpts=PTS-STARTPTS,'+archive_filter,1)
        mark_index=1 if mode=='original' else 2
        graph+=(f';[{mark_index}:v]scale=112:-1,format=rgba,colorchannelmixer=aa=0.30[brand];'
                '[v][brand]overlay=72:130:repeatlast=1[marked];'
                f'[marked]fps=30,setsar=1,subtitles={subs.as_posix()},format=yuv420p[out]')
        inputs=['-i',str(watermark)] if mode=='original' else ['-i',str(voice),'-i',str(watermark)]
        audio_map='0:a:0' if mode=='original' else '1:a:0'
        api.run(['ffmpeg','-v','error','-y','-ss',f"{scene['start']:.3f}",'-i',str(source),*inputs,'-t',f'{secs:.3f}',
                 '-filter_complex_threads','2','-filter_complex',graph,'-map','[out]','-map',audio_map,'-c:v','libx264','-preset','veryfast','-crf','21','-c:a','aac','-ar','48000','-ac','2','-af',scene_audio_filter(mode),'-movflags','+faststart',str(part)],timeout=300)
        api.framing_quality(part)
        if mode=='silent_visual':
            samples=[signature(part,t,api) for t in (.1,secs/2,secs-.15)]
            motion=[round(sum(abs(a-b) for a,b in zip(x,y))/len(x),2) for x,y in zip(samples,samples[1:])]
            if max(motion)<12:
                times=[round(.1+i*.25,3) for i in range(int((secs-.2)/.25)+1)]
                pairs=dense_motion_pairs([signature(part,t,api) for t in times],times)
                if not verified_dense_motion(pairs,secs):
                    raise api.Hold('Silent visual beat has no meaningful actual movement; reject filler')
                dense_motion[scene['id']]=pairs
            silent_motion[scene['id']]=motion
        framing.append(meta);parts.append(part)
    if sum(x['foreground_height_fraction']*n for x,(_,n) in zip(framing,timings))/target_duration < .48:
        raise api.Hold('Action foreground is too small; select another source')
    manifest=folder/'action-concat.txt';manifest.write_text(''.join(f"file '{p.resolve()}'\n" for p in parts))
    out=api.OUTPUT/entry['id']/'video.mp4';out.parent.mkdir(parents=True,exist_ok=True)
    partial=out.with_name('video.partial.mp4')
    api.run(['ffmpeg','-v','error','-y','-f','concat','-safe','0','-i',str(manifest),'-c','copy','-movflags','+faststart',str(partial)])
    # The source-specific edit length is intentional, not an excuse to insert
    # stock, dead air or padding. Keep exact physical and final timing checks.
    quality=api.media_quality(partial,target_duration)
    if not lower <= quality['duration_seconds'] <= upper or abs(quality['duration_seconds']-target_duration)>.5:
        partial.unlink(missing_ok=True)
        raise api.Hold('Action output duration does not match its measured narration')
    quality.update(opening_title=record.get('opening_title'),scene_framing=framing,scene_seconds=[round(n,3) for _,n in timings],source_pixel_differences=pixel_differences,
                   natural_narration_seconds=round(target_duration,3),duration_window=record['duration_window'],
                   audio_modes=modes,original_audio_seconds=round(sum(n for (_,n),mode in zip(timings,modes) if mode=='original'),3),
                   exact_source_footage=True,brand_watermark='ZENTR Pulse supplied logo, 112px, 30% opacity',caption_timing='scene narration estimated; source speech timestamped and corroborated' if 'original' in modes else 'scene narration; estimated word timing',audio_edit='factual setup and intentionally silent original film action; no soundtrack' if silent_film else 'factual short setup then original source speech; no music' if 'original' in modes else 'silent original source; factual narration; no music',narrator_voice=api.narrator_settings()['voice'] if 'narration' in modes else None,
                   narrator=api.narrator_settings() if 'narration' in modes else {'provider':'none','voice':None})
    partial.replace(out)
    review={'schema_version':3,'job_id':entry['id'],'status':'REVIEW_REQUIRED','content_type':CONTENT_TYPE,'editorial_category':record['curated_category'],
            'video_sha256':api.digest(out),'generated_at':api.now(),'source_media_sha256':record['source_sha256'],
            'source_recipe_sha256':recipe_hash(record),'editorial_gate_version':api.EDITORIAL_GATE_VERSION,
            'editorial_review':{'method':'first-party item facts and original footage explicitly reviewed; deterministic render checks','status':'passed','facts':record['facts']},
            'plan':{'title':record['title'],'description':record['description'],'scenes':scenes},'quality':quality,
            'soundtrack':{'mode':'none','reason':'silent picture; no modern music; preserve the actual visual payoff' if silent_film else 'preserve the original event speech and factual setup; music would obscure the moment' if 'original' in modes else 'real event, narration only; source track silent','embedded':False},
            'attribution':{'creator':record['creator'],'url':record['attribution_url'],'license':record['license'],'license_url':record['license_url'],'nonendorsement_notice':disclaimer},
            'publishing':'disabled; human review required'}
    if silent_film:
        quality['silent_source_verified']=True
        if archival:
            quality.update(archival_silence_proof=silent_proof,fixed_review_roi=fixed_roi,archival_roi_motion=roi_motion,archive_contrast=record['archive_contrast'])
        quality['silent_motion']=silent_motion
        quality['silent_motion_dense']=dense_motion
        quality['silent_visual_seconds']=round(sum(n for (_,n),mode in zip(timings,modes) if mode=='silent_visual'),3)
    if not verify_delivery_manifest(review,api):
        out.unlink(missing_ok=True)
        raise api.Hold('Action delivery contract did not validate after render')
    import speech_integrity
    speech_integrity.ensure(review,out,api)
    api.atomic_json(out.parent/'review.json',review)
    corroboration='\nFacts: '+record['fact_source_url'] if record.get('fact_source_url') else ''
    (out.parent/'caption.txt').write_text(record['title']+'\n\n'+record['description']+corroboration+'\n\nCredit: '+record['creator']+'\nOriginal video: '+record['attribution_url']+'\nLicense: '+record['license_url']+'\n'+disclaimer+'\n')
    entry.update(status='REVIEW_REQUIRED',video_sha256=review['video_sha256'],source_media_sha256=record['source_sha256'],completed_at=api.now())
    entry.pop('blocker',None)
    return out


def verify_delivery_manifest(review, api):
    """The special lane cannot be used for arbitrary narrated or restored drafts."""
    record=next((r for r in public_media.dvids_catalog() if r.get('format')=='action_story' and recipe_hash(r)==review.get('source_recipe_sha256')),None)
    if not record:
        return False
    try:
        validate_recipe(record,api)
    except api.Hold:
        return False
    quality=review.get('quality',{});plan=review.get('plan',{});editor=review.get('editorial_review',{})
    durations=quality.get('scene_seconds',[]);frames=quality.get('scene_framing',[]);diff=quality.get('source_pixel_differences',[])
    try:
        return bool(review.get('editorial_gate_version')==api.EDITORIAL_GATE_VERSION
                    and review.get('source_media_sha256')==record['source_sha256']
                    and review.get('editorial_category')==record['curated_category']
                    and editor.get('status')=='passed' and editor.get('facts')==record['facts']
                    and plan.get('title')==record['title'] and plan.get('description')==record['description'] and plan.get('scenes')==record['scenes']
                    and quality.get('opening_title')==record.get('opening_title')
                    and quality.get('exact_source_footage') is True and quality.get('decode')=='passed' and quality.get('dimensions')==[1080,1920]
                    and len(durations)==len(frames)==len(record['scenes']) and all(1.3<=n<=5.5 for n in durations)
                    and quality.get('duration_window')==record['duration_window']
                    and record['duration_window'][0]<=quality['duration_seconds']<=record['duration_window'][1]
                    and abs(sum(durations)-quality['duration_seconds'])<=.5
                    and abs(sum(durations)-quality['natural_narration_seconds'])<=.05
                    and len(diff)==len(frames)-1 and sum(x>=12 for x in diff)>=3
                    and sum(r['foreground_height_fraction']*n for r,n in zip(frames,durations))/sum(durations)>=.48
                    and review.get('attribution',{}).get('nonendorsement_notice')==('' if public_media.verified_commons_film(record) else public_media.DVIDS_DISCLAIMER)
                    and (quality.get('audio_modes')==[s.get('audio_mode','narration') for s in record['scenes']] if any(s.get('audio_mode') in ('original','silent_visual') for s in record['scenes']) else all(m=='narration' for m in quality.get('audio_modes',[])))
                    and (abs(quality.get('original_audio_seconds',0)-sum(n for n,s in zip(durations,record['scenes']) if s.get('audio_mode')=='original'))<=.05)
                    and (not public_media.verified_commons_film(record) or (
                         quality.get('silent_source_verified') is True
                         and set(quality.get('silent_motion',{}))=={s['id'] for s in record['scenes'] if s.get('audio_mode')=='silent_visual'}
                         and all(len(m)==2 and (max(m)>=12 or verified_dense_motion(quality.get('silent_motion_dense',{}).get(s['id'],[]),n))
                                 for s,n in zip(record['scenes'],durations) if s.get('audio_mode')=='silent_visual'
                                 for m in [quality['silent_motion'][s['id']]])
                         and all(abs(n-(s['end']-s['start']))<=.05 for n,s in zip(durations,record['scenes']) if s.get('audio_mode')=='silent_visual')
                         and abs(quality.get('silent_visual_seconds',-1)-sum(n for n,s in zip(durations,record['scenes']) if s.get('audio_mode')=='silent_visual'))<=.05
                         and quality['silent_visual_seconds']<=sum(durations)*.45
                         and not quality.get('original_audio_seconds')))
                    and (record.get('provider')!=public_media.LOC_SILENT_FILM_PROVIDER or (
                         quality['fixed_review_roi']==record['fixed_review_roi']
                         and quality['archival_silence_proof']['exact_zero'] is True
                         and quality['archival_silence_proof']['source_sha256']==record['source_sha256']
                         and 8000<=quality['archival_silence_proof']['rate']<=48000
                         and 1<=quality['archival_silence_proof']['channels']<=2
                         and quality['archival_silence_proof']['decoded_samples']>=(record['duration_seconds']-.25)*quality['archival_silence_proof']['rate']*quality['archival_silence_proof']['channels']
                         and quality['archive_contrast']==record['archive_contrast']
                         and set(quality['archival_roi_motion'])=={s['id'] for s in record['scenes']}
                         and all(len(d)==2 for d in quality['archival_roi_motion'].values())
                         and sum(max(d)>=7 for d in quality['archival_roi_motion'].values())>=3))
                    and review.get('soundtrack',{}).get('embedded') is False)
    except (TypeError,KeyError,ZeroDivisionError,ValueError):
        return False
