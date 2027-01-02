"""Exact, publisher-reviewed multi-asset stories; no generic press-kit downloads."""
import base64
import hashlib
import html
import json
import math
from pathlib import Path
import re
from urllib.parse import urlsplit
import action_story
import safe_overlay

PROVIDER = 'Verified first-party press kit'
CONTENT_TYPE = 'verified_press_story'
CATALOG = Path(__file__).resolve().parent/'assets'/'press_stories.json'
# Add new hosts only following the same independent rights and asset review.
PUBLISHERS = {'https://altvideo.net/press': ('https://altvideo.net/press.md', 'press.altvideo.net', '/b-roll/')}

def staged(r):
    return r.get('staged_visual_source') is True

SPORT_PAGE='https://www.dvidshub.net/video/1033325/127th-army-navy-game-b-roll'
SPORT_FACT='https://armynavygame.com/news/2026/12/12/army-wins-the-127th-army-navy-game-presented-by-usaa'
SPORT_LICENSE='https://www.dvidshub.net/about/copyright'

def sports_staged(r):
    return r.get('staged_source_kind')=='dvids_sports_video_only'

def validate_staged(r):
    if r.get('visualizer_source') is True:
        import vibralizer_source
        return vibralizer_source.validate(r)
    import publisher_press
    if sports_staged(r):
        import video_track_ranges
        import jblm_sports_source
        if jblm_sports_source.matches(r):
            jblm_sports_source.validate(r)
            geometry=[1920,1080]
        else:
            require(r['attribution_url']==r['metadata_url']==SPORT_PAGE and r['license_url']==SPORT_LICENSE and r['fact_url']==SPORT_FACT)
            require(r['recorded_on']==r['publisher_item_date']=='2026-12-12' and r['publisher_asset_title']=='127th Army-Navy Game B-Roll')
            require(r['source_url']=='https://d34w7g4gy10iej.cloudfront.net/video/2612/DOD_112219090/DOD_112219090.mp4')
            geometry=[4096,2160]
        require(r['curated_category']=='sports' and video_track_ranges.safe_sports_mp4(r['source_url']))
        require(r['license'].startswith('Public domain (DVIDS item rights notice') and r['context_label'].endswith('ACTUAL EVENT FOOTAGE'))
        limit=1_000_000_000
    else:
        require(r['attribution_url']==publisher_press.BROLL and r['license_url']==publisher_press.PRESS and r['metadata_url']==publisher_press.BROLL)
        require(r['context_label'].endswith('ACTUAL EVENT FOOTAGE') and publisher_press.safe_direct_mov(r['source_url']))
        require(r['curated_category']=='culture')
        limit=600_000_000; geometry=[1920,1080]
    require(r['has_audio'] is False and r['opening_title'] and 0<r['source_total_bytes']<=limit and re.fullmatch('[a-f0-9]{64}',r['source_metadata_sha256']))
    require(re.fullmatch(r'"[A-Za-z0-9._-]{1,100}"',r['source_etag']) is not None)
    require(r['source_sha256']==bundle_hash(r['assets']))
    require(all(a['url']==r['source_url'] and a['source_audio']=='video samples only; no audio bytes fetched' and 0<=a['absolute_start']<a['absolute_end'] and abs(a['duration_seconds']-(a['absolute_end']-a['absolute_start']))<=.14 and a['geometry']==geometry and bool(a['ranges']) for a in r['assets']))
    require(all(x['end_exclusive']<=y['start'] for a in r['assets'] for x,y in zip(a['ranges'],a['ranges'][1:])))
    require(all(0<=x['start']<x['end_exclusive']<=r['source_total_bytes'] and re.fullmatch('[a-f0-9]{64}',x['sha256']) for a in r['assets'] for x in a['ranges']))
    require(all(a['sha256']==bundle_hash(a['ranges']) for a in r['assets']))

def staged_proof_valid(r,a,p):
    if r.get('visualizer_source') is True:
        import vibralizer_source
        return vibralizer_source.proof_valid(a,p)
    return (p.get('source_total_bytes')==r['source_total_bytes'] and p.get('source_etag')==r['source_etag'] and p.get('source_metadata_sha256')==r['source_metadata_sha256']
            and p.get('source_start')==a['absolute_start'] and p.get('source_end')==a['absolute_end'] and p.get('video_sample_byte_ranges')==a['ranges'] and p.get('audio_bytes_fetched') is False and p.get('video_only') is True
            and abs(p.get('output_duration_seconds',0)-a['duration_seconds'])<=.14 and re.fullmatch('[a-f0-9]{64}',str(p.get('output_sha256',''))) is not None)
def catalog():
    return json.loads(CATALOG.read_text())

def bundle_hash(assets):
    return hashlib.sha256(json.dumps(assets,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def record_for(media):
    return next((r for r in catalog() if all(media.get(k)==v for k,v in r.items())),None)

def require(condition):
    if not condition:
        raise ValueError('Recipe condition not met')

def verify_recipe(media, api):
    r=record_for(media)
    if not r or r['provider']!=PROVIDER or r.get('editorial_veto'):
        raise api.Hold('Press story requires exact independently reviewed publisher recipe')
    if r.get('visualizer_source') is True or r.get('source_group') == 'vibralizer-current-release-dec2026':
        raise api.Hold('Editorial veto: owner rejected demo-only abstract visualizer story; do not render or fetch it again')
    assets=r['assets']; by_id={a['id']:a for a in assets}
    try:
        require(r['source_sha256']==bundle_hash(assets) and len(assets)==len(by_id)==len(r['scenes']))
        require(4<=len(assets)<=8 and r['curated_category'] in ('culture','movies','sports','creators','music','world_news'))
        require([i for phase in ('setup','development','resolution') for i in r['story_arc'][phase]]==[s['id'] for s in r['scenes']])
        if staged(r):
            validate_staged(r)
        else:
            md,host,prefix=PUBLISHERS[r['attribution_url']]
            require(r['metadata_url']==md and r['source_url']==assets[0]['url'])
            require(r['context_label'].endswith('ACTUAL APP FOOTAGE') and r['opening_title'])
            for a in assets:
                u=urlsplit(a['url'])
                require(u.scheme=='https' and u.netloc==host and not u.query and not u.fragment)
                require(re.fullmatch(re.escape(prefix)+r'[a-z0-9-]+-1080p\.mp4',u.path) and 'love-zoy' not in u.path)
                require(re.fullmatch('[a-f0-9]{64}',a['sha256']) and 0<a['size_bytes']<=25_000_000)
                require(a['geometry']==[1920,1080] and a['source_audio']=='developer-owned game sound; no music')
            require(len({a['url'] for a in assets})==len(assets))
        require(len({a['sha256'] for a in assets})==len(assets))
        require(sorted(s['asset_id'] for s in r['scenes'])==sorted(by_id))
        for s in r['scenes']:
            require(0<=s['start']<s['end']<=by_id[s['asset_id']]['duration_seconds'])
            require(s['start']<s['required_visible_through']<=s['end'])
            require(s['end']-s['start']>=3 and 4<=len(s['narration'].split())<=14)
            variants=s.get('timing_variants',{})
            require(isinstance(variants,dict) and set(variants)<= {'short','long'})
            require(all(isinstance(v,str) and 4<=len(v.split())<=14 and not any(c in v for c in '{}\\\n\r')
                        and (len(v.split())<len(s['narration'].split()) if k=='short' else len(v.split())>len(s['narration'].split())) for k,v in variants.items()))
            require(s['claim_id'] in r['facts'] and len(s['focus'])==2 and all(0<=v<=1 for v in s['focus']))
        for label in (r['opening_title'],r['context_label']):
            require(len(label)<=60 and not any(c in label for c in '{}\\\n\r'))
    except (KeyError,TypeError,ValueError,AssertionError) as exc:
        raise api.Hold('Invalid exact press kit source or scene recipe') from exc
    return r

def eligible(media):
    from types import SimpleNamespace
    class Rejection(Exception): pass
    try:
        return bool(verify_recipe(media,SimpleNamespace(Hold=Rejection)))
    except (Rejection,KeyError):
        return False

def confirm(record,api):
    r=verify_recipe(record,api); e=r['rights_evidence']
    def response(url,limit):
        result=api.http(url,limit=limit,retries=0)
        if not isinstance(result,(tuple,list)) or len(result)!=3 or not isinstance(result[0],bytes):
            raise api.Hold('Malformed publisher response')
        return result
    if r.get('visualizer_source') is True:
        import vibralizer_source
        try: return vibralizer_source.confirm(r,api)
        except (ValueError,TypeError,UnicodeError,OSError) as exc: raise api.Hold('Verified music visualizer source or rights changed') from exc
    if sports_staged(r):
        import jblm_sports_source
        if jblm_sports_source.matches(r): return jblm_sports_source.confirm(r,api)
        import dvids_sports
        from datetime import date
        page,end,mime=response(SPORT_PAGE,1_000_000)
        fact,fact_end,_=response(SPORT_FACT,2_000_000)
        if end!=SPORT_PAGE or fact_end!=SPORT_FACT or 'html' not in mime.lower():
            raise api.Hold('Sports rights or factual source redirected')
        item=dvids_sports.parse_item(SPORT_PAGE,page,today=date.fromisoformat(r['recorded_on']))
        if not item or not item['public_domain_item'] or item['video_id']!='1033325' or item['event_date']!=r['recorded_on'] or r['source_url'] not in item['source_urls'] or item['title']!=r['publisher_asset_title']:
            raise api.Hold('Exact DVIDS item rights/date/source changed')
        text=' '.join(html.unescape(re.sub(r'<[^>]*>',' ',fact.decode())).split())
        if not all(re.search(pattern,text,re.I) for pattern in (r'27[-–—]24',r'24[-–—]17',r'38[- ]yard field goal',r'7:26')):
            raise api.Hold('Official game score or outcome changed')
        return r
    if staged(r):
        import publisher_press
        raw,end,_=response(publisher_press.PRESS,1_000_000)
        index,index_end,_=response(publisher_press.BROLL,1_000_000)
        if end!=publisher_press.PRESS or index_end!=publisher_press.BROLL:
            raise api.Hold('Publisher press source redirected')
        try:
            matches=publisher_press.times_square(raw,index)
        except (ValueError,TypeError,UnicodeError):
            raise api.Hold('Publisher rights or press directory metadata changed') from None
        if not any(x['direct_asset_url']==r['source_url'] and x['title']==r['publisher_asset_title'] and x['publisher_item_date']==r['publisher_item_date'] for x in matches):
            raise api.Hold('Exact reviewed event asset or publisher date changed')
        return r
    md,end,mime=response(r['metadata_url'],300000)
    if end!=r['metadata_url']: raise api.Hold('Publisher metadata URL redirected')
    raw,end,mime=response(r['attribution_url'],2000000)
    if end!=r['attribution_url']: raise api.Hold('Publisher press page redirected')
    try:
        page=' '.join(html.unescape(re.sub(r'<[^>]*>',' ',raw.decode())).split())
        md=md.decode()
    except UnicodeError:
        raise api.Hold('Publisher response is not readable text') from None
    if not all(e[k] in md for k in ('metadata_title','policy','broll_heading','publisher','release')) or e['policy'] not in page or e['recording_statement'] not in page or 'the game’s own sound, no music bed' not in page:
        raise api.Hold('Publisher title, rights, original recording date or music-free policy changed')
    broll=md.split(e['broll_heading'],1)[1].split('### ',1)[0]
    for a in r['assets']:
        if not any(line.startswith('- '+a['asset_title']+' (') and a['url'] in line for line in broll.splitlines()):
            raise api.Hold('Exact reviewed asset removed or renamed by publisher')
    return r

def candidates(api,excluded_urls=(), diagnostics=None):
    import public_media
    for r in catalog():
        if r['source_url'] in excluded_urls or not public_media.fresh_source(r) or public_media.source_age(r)>public_media.PREFERRED_CONTENT_AGE_DAYS: continue
        try:
            verified=confirm(r,api)
            if diagnostics is not None: diagnostics.append({'provider':PROVIDER,'title':r['title'],'result':'verified'})
            yield verified
        except (api.Wait,api.Hold) as exc:
            if diagnostics is not None:
                diagnostics.append({'provider':PROVIDER,'title':r['title'],'result':'rejected: '+str(exc)})

def checked_asset(asset,path,api,*,proof=None,record=None):
    if record and staged(record):
        if not proof or not staged_proof_valid(record,asset,proof) or not path.is_file() or api.digest(path)!=proof['output_sha256']:
            raise api.Hold('Publisher video-only stage provenance invalid')
        streams=api.probe(path)['streams']
        if len(streams)!=1 or streams[0]['codec_type']!='video' or [streams[0]['width'],streams[0]['height']]!=asset['geometry'] or abs(api.duration(path)-asset['duration_seconds'])>.14:
            raise api.Hold('Publisher video-only stage has invalid geometry, duration or audio stream')
        return streams[0]
    if not path.is_file() or path.stat().st_size!=asset['size_bytes'] or api.digest(path)!=asset['sha256']:
        raise api.Hold('Press source bytes differ from independently reviewed asset')
    streams=api.probe(path)['streams']; v=[s for s in streams if s['codec_type']=='video']; a=[s for s in streams if s['codec_type']=='audio']
    if len(v)!=1 or len(a)!=1 or [v[0]['width'],v[0]['height']]!=asset['geometry'] or abs(api.duration(path)-asset['duration_seconds'])>.25:
        raise api.Hold('Press source duration, geometry or original audio changed')
    return v[0]

def render(entry,target,*,api,budget=None):
    r=confirm(entry['media'],api); folder=api.WORK/entry['id']; folder.mkdir(parents=True,exist_ok=True)
    files={};proofs={}
    if r.get('visualizer_source') is True:
        import vibralizer_source
        try:
            for a in r['assets']:
                path=folder/(a['id']+'-video-only-source.mp4')
                proofs[a['id']]=vibralizer_source.stage(a,path,api)
                if not staged_proof_valid(r,a,proofs[a['id']]): raise api.Hold('Exact reviewed music visualizer bytes changed')
                files[a['id']]=path
        except (ValueError,TypeError,OSError) as exc: raise api.Hold('Verified music visualizer source unavailable: '+type(exc).__name__) from exc
        return render_verified(entry,r,files,folder,target,api=api,budget=budget,proofs=proofs)
    if staged(r):
        import video_track_ranges as ranges
        try:
            fetch=ranges.HttpRange(r['source_url'],api)
            src=ranges.inspect(fetch,expected_sha=r['source_metadata_sha256'],expected_etag=r['source_etag'],expected_size=r['source_total_bytes'])
            for a in r['assets']:
                path=folder/(a['id']+'-video-only-source.mp4')
                proofs[a['id']]=ranges.stage(src,fetch,a['absolute_start'],a['absolute_end'],path,api)
                if not staged_proof_valid(r,a,proofs[a['id']]): raise api.Hold('Exact reviewed publisher byte ranges changed')
                files[a['id']]=path
        except (ranges.RangeError,OSError) as exc:
            raise api.Hold('Verified publisher video-only range source unavailable: '+type(exc).__name__) from None
        return render_verified(entry,r,files,folder,target,api=api,budget=budget,proofs=proofs)
    for a in r['assets']:
        path=folder/(a['id']+'-press-source.mp4')
        if not path.is_file():
            raw,end,mime=api.http(a['url'],limit=a['size_bytes'],retries=0)
            if end!=a['url'] or not (mime.startswith('video/') or 'octet-stream' in mime) or len(raw)!=a['size_bytes'] or hashlib.sha256(raw).hexdigest()!=a['sha256']:
                raise api.Hold('Publisher footage no longer matches reviewed bytes')
            path.write_bytes(raw)
        files[a['id']]=path
    return render_verified(entry,r,files,folder,target,api=api,budget=budget)

# Preserve the natural protected voice and use only actual reviewed source
# frames. A visual tail is allowed only to retain meaningful source action.
MAX_NATURAL_TAIL = .6  # plus the existing 0.10s protected speech tail

def scene_bounds(scene, speech, source_seconds=None):
    lower=max(1.3,scene['required_visible_through']-scene['start'])
    upper=min(5.5,scene['end']-scene['start'],source_seconds-scene['start'] if source_seconds is not None else 5.5)
    if not math.isfinite(speech) or speech<=0:
        raise ValueError(f"{scene['id']}: invalid measured narration {speech}")
    lo=max(lower,speech);hi=min(upper,speech+MAX_NATURAL_TAIL)
    if lo>hi+1e-6:
        raise ValueError(f"{scene['id']}: narration {speech:.3f}s; reviewed visual bounds {lower:.3f}–{upper:.3f}s; max extra natural tail {MAX_NATURAL_TAIL:.2f}s")
    return lo,hi

def plan_timing(r, speech_seconds, target, source_seconds=None):
    if len(speech_seconds)!=len(r['scenes']):raise ValueError('Missing measured press narration')
    if source_seconds is None:source_seconds=[None]*len(speech_seconds)
    if len(source_seconds)!=len(speech_seconds):raise ValueError('Missing measured source durations')
    bounds=[scene_bounds(s,t,d) for s,t,d in zip(r['scenes'],speech_seconds,source_seconds)]
    low,high=r['duration_window'];high=min(high,target*1.25)
    spans=[hi for lo,hi in bounds] # prefer the maximum meaningful actual visual span
    # Use no artificial speed changes, no repeating/frozen frames; reduce only
    # optional visual tail above the required visibility/narration lower bound.
    extra=sum(spans)-high
    for i,(lo,hi) in enumerate(bounds):
        if extra<=1e-6:break
        cut=min(extra,hi-lo);spans[i]-=cut;extra-=cut
    if not low-1e-6<=sum(spans)<=high+1e-6 or not phase_timing(r,spans):
        detail=', '.join(f"{s['id']}={t:.3f}s [{lo:.3f},{hi:.3f}]" for s,t,(lo,hi) in zip(r['scenes'],speech_seconds,bounds))
        raise ValueError(f"Press measured scene pacing cannot satisfy reviewed story duration/arc ({detail})")
    return spans

def timing_proof_valid(r,spans,speech):
    try:
        if len(spans)!=len(speech) or len(spans)!=len(r['scenes']):return False
        return all(math.isfinite(n) and lo-.0015<=n<=hi+.0015 for s,n,t in zip(r['scenes'],spans,speech) for lo,hi in [scene_bounds(s,t)])
    except (ValueError,TypeError,KeyError):return False

def problem_direction(scene,speech,source_seconds):
    """Return the single permitted recovery direction, based on measured duration."""
    lo=max(1.3,scene['required_visible_through']-scene['start'])
    hi=min(5.5,scene['end']-scene['start'],source_seconds-scene['start'])
    if not math.isfinite(speech) or speech<=0 or lo>hi+1e-6:return None
    if speech>hi+1e-6:return 'short'
    if speech+MAX_NATURAL_TAIL<lo-1e-6:return 'long'
    return None

def selected_scenes(r,choices):
    if not isinstance(choices,list) or len(choices)!=len(r['scenes']):raise ValueError('Missing exact narration choices')
    result=[]
    for scene,choice in zip(r['scenes'],choices):
        if choice=='default':result.append(dict(scene));continue
        if choice not in ('short','long') or choice not in scene.get('timing_variants',{}):raise ValueError('Unapproved factual narration choice')
        result.append({**scene,'narration':scene['timing_variants'][choice]})
    return result

def measured_narration(api,scene,folder,budget):
    try:return api.narration(scene,folder,{},budget,natural_timing=True)
    except api.Hold as exc:
        if isinstance(exc,getattr(api,"Wait",())): raise
        raise api.Hold(f"Press narration {scene['id']}: {exc}") from None

def preflight_narration(r,files,folder,api,budget):
    voices=[];initial=[]
    source_seconds=[api.duration(Path(files[s['asset_id']])) for s in r['scenes']]
    # Measure all defaults first. Only a measured bound failure can use one
    # predefined alternate; the existing speech budget/caching still applies.
    for s in r['scenes']:
        v,t=measured_narration(api,s,folder,budget)
        voices.append(v);initial.append(t)
    speech=list(initial);choices=['default']*len(initial)
    for i,(s,t,d) in enumerate(zip(r['scenes'],initial,source_seconds)):
        direction=problem_direction(s,t,d)
        if direction is None or direction not in s.get('timing_variants',{}):continue
        choice=s['timing_variants'][direction]
        # Separate cache identity prevents replacing/re-requesting the default
        # WAV whenever an unchanged recipe is retried within worker cache.
        variant={**s,'id':s['id']+'-timing-'+direction,'narration':choice}
        voice,spoken=measured_narration(api,variant,folder,budget)
        voices[i]=voice;speech[i]=spoken;choices[i]=direction
    return voices,speech,initial,source_seconds,choices

def variant_proof_valid(r,d,q):
    try:
        speech=q['scene_narration_seconds'];initial=q['scene_initial_narration_seconds']
        source=q['scene_source_seconds'];choices=q['scene_narration_choices']
        if not len(initial)==len(source)==len(choices)==len(d)==len(speech)==len(r['scenes']):return False
        assets={a['id']:a for a in r['assets']}
        if not all(math.isfinite(x) and x>0 for x in initial+source+speech):return False
        selected_scenes(r,choices)
        for s,c,t,v,actual,n in zip(r['scenes'],choices,initial,speech,source,d):
            if abs(actual-assets[s['asset_id']]['duration_seconds'])>.14:return False
            if c=='default':
                if t!=v:return False
            elif problem_direction(s,t,actual)!=c:return False
            lo,hi=scene_bounds(s,v,actual)
            if not lo-.0015<=n<=hi+.0015:return False
        return True
    except (ValueError,TypeError,KeyError):return False

def render_verified(entry,r,files,folder,target,*,api,budget=None,proofs=None):
    return api.with_consistent_narrator(lambda: _render_verified(entry,r,files,folder,target,api=api,budget=budget,proofs=proofs))

def _render_verified(entry,r,files,folder,target,*,api,budget=None,proofs=None):
    r=verify_recipe(r,api); proofs=proofs or {}; source_video={a['id']:checked_asset(a,Path(files[a['id']]),api,record=r,proof=proofs.get(a['id'])) for a in r['assets']}
    logo=folder/'press-watermark.png'; logo.write_bytes(base64.b64decode((CATALOG.parent/'pulse-watermark.png.b64').read_text().strip(),validate=True))
    seconds=[]; framing=[]; frames=[]; parts=[]; source_motion={}
    # Preflight all actual spoken durations before creating any scene render.
    voices,speech_seconds,initial_seconds,source_seconds,choices=preflight_narration(r,files,folder,api,budget)
    try:
        spans=plan_timing(r,speech_seconds,target,source_seconds)
        scenes=selected_scenes(r,choices)
    except ValueError as exc:raise api.Hold(str(exc)) from None
    for scene,voice,spoken,span in zip(scenes,voices,speech_seconds,spans):
        sid=scene['id']; source=Path(files[scene['asset_id']])
        seconds.append(round(span,6))
        samples=[action_story.signature(source,scene['start']+t,api) for t in (.1,span/2,span-.1)]
        frames.append(samples[1]); source_motion[sid]=[round(sum(abs(a-b) for a,b in zip(x,y))/len(x),2) for x,y in zip(samples,samples[1:])]
        subs=folder/(sid+'.ass');api.captions(scene['narration'],spoken,subs)
        # Place source context below a fitted opening title; never clip text.
        with subs.open('a') as f:
            if sid==r['scenes'][0]['id']:
                f.write(safe_overlay.title_and_context(r['opening_title'],r['context_label'],api.ass_time(min(3,span)),api.ass_time(span),preferred=50))
            else:
                f.write(safe_overlay.event(r['context_label'],api.ass_time(span),y=315,preferred=39,border=3,max_lines=2)[0])
        video=source_video[scene['asset_id']]; focus=scene['focus']
        border=api.detect_letterbox(source,span,scene['start'])
        if border:
            bw,bh,bx,by=border; vw,vh,_=api.picture_geometry(video)
            focus=(max(0,min(1,(focus[0]*vw-bx)/bw)),max(0,min(1,(focus[1]*vh-by)/bh)))
        framing_error=None
        for graph,meta in api.framing_candidates(video,focus,border,label='v',illustrative=True):
            graph+=(';[2:v]scale=112:-1,format=rgba,colorchannelmixer=aa=0.30[brand];'
                    '[v][brand]overlay=72:130:repeatlast=1[marked];'
                    f'[marked]fps=30,setsar=1,subtitles={subs.as_posix()},format=yuv420p[out];')
            try:
                api.framing_preview(source,graph.rstrip(';').replace('[2:v]','[1:v]').replace('[out]','[preview_out]'),span,scene['start'],label='preview_out',extra_inputs=('-i',str(logo)))
            except api.FramingHold as exc:
                framing_error=exc; continue
            if staged(r):
                graph+=f'[1:a]loudnorm=I=-16:TP=-1.5:LRA=11,apad=whole_dur={span:.6f}[audio]'
            else:
                graph+=('[0:a]volume=0.08[environment];[1:a]loudnorm=I=-16:TP=-1.5:LRA=11[voice];'
                        f'[voice]apad=whole_dur={span:.6f}[plannedvoice];[plannedvoice][environment]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95:latency=1[audio]')
            part=folder/(sid+'-press.mp4')
            api.run(['ffmpeg','-v','error','-y','-ss',str(scene['start']),'-i',str(source),'-i',str(voice),'-i',str(logo),'-t',str(span),
                     '-filter_complex_threads','2','-filter_complex',graph,'-map','[out]','-map','[audio]','-c:v','libx264','-preset','veryfast','-crf','21','-c:a','aac','-ar','48000','-ac','2','-movflags','+faststart',str(part)],timeout=300)
            # Both streams must cover the planned actual source span; container
            # duration alone could hide a short visual stream under padded audio.
            streams=api.probe(part)['streams']
            lengths={x['codec_type']:float(x.get('duration',0)) for x in streams if x['codec_type'] in ('video','audio')}
            if set(lengths)!={'video','audio'} or any(abs(n-span)>.085 for n in lengths.values()):
                raise api.Hold(f"Press scene {sid}: rendered stream lengths {lengths} differ from planned {span:.3f}s")
            try:
                api.framing_quality(part)
                if api.detect_letterbox(part,span):raise api.FramingHold('Press part has persistent embedded black bars')
            except api.FramingHold as exc:
                part.unlink(missing_ok=True); framing_error=exc; continue
            parts.append(part);framing.append(meta);break
        else:
            raise api.FramingHold(f'Press scene {sid}: no viable real-source composition ({framing_error or "none"})')
    diff=action_story.variation(frames,api)
    duration=sum(seconds); lower,upper=r['duration_window']
    if not lower<=duration<=min(upper,target*1.25) or not phase_timing(r,seconds) or sum(max(d)>=7 for d in source_motion.values())<3:
        raise api.Hold('Press story lacks intended pacing or actual moving source footage')
    concat=folder/'press-concat.txt';concat.write_text(''.join(f"file '{p.resolve()}'\n" for p in parts))
    out=api.OUTPUT/entry['id']/'video.mp4';out.parent.mkdir(parents=True,exist_ok=True);partial=out.with_name('video.partial.mp4')
    api.run(['ffmpeg','-v','error','-y','-f','concat','-safe','0','-i',str(concat),'-c','copy','-movflags','+faststart',str(partial)])
    q=api.media_quality(partial,duration)
    q.update(scene_seconds=seconds,scene_narration_seconds=speech_seconds,scene_initial_narration_seconds=initial_seconds,scene_source_seconds=source_seconds,scene_narration_choices=choices,scene_timing_policy='natural-source-span-v2',scene_framing=framing,source_pixel_differences=diff,source_motion=source_motion,exact_source_footage=True,context_label=r['context_label'],opening_title=r['opening_title'],assets=r['assets'],audio_edit=('publisher video samples only; factual narration; no source audio or music' if staged(r) else 'publisher game sounds under narration; no music'),narrator_voice=api.narrator_settings()['voice'],narrator=api.narrator_settings())
    if staged(r): q['video_only_source_proofs']=proofs
    review={'schema_version':3,'job_id':entry['id'],'status':'REVIEW_REQUIRED','content_type':CONTENT_TYPE,'editorial_category':r['curated_category'],'video_sha256':api.digest(partial),'generated_at':api.now(),'source_media_sha256':r['source_sha256'],'source_recipe_sha256':action_story.recipe_hash(r),'editorial_gate_version':api.EDITORIAL_GATE_VERSION,
            'plan':{'title':r['title'],'description':r['description'],'scenes':scenes},'quality':q,'editorial_review':{'status':'passed','facts':r['facts'],'method':'independently reviewed publisher source and exact source motion'},
            'soundtrack':{'mode':'none','embedded':False},'attribution':{'creator':r['creator'],'url':r['attribution_url'],'license':r['license'],'license_url':r['license_url']},'publishing':'disabled; human review required'}
    if not verify_delivery_manifest(review,api): raise api.Hold('Press story delivery contract did not validate')
    import speech_integrity
    speech_integrity.ensure(review,partial,api)
    partial.replace(out);api.atomic_json(out.parent/'review.json',review)
    caption=r['title']+'\n\n'+r['description']+'\n\nCredit: '+r['creator']+'\nSource and reuse policy: '+r['attribution_url']+'\n'
    if sports_staged(r):
        from public_media import DVIDS_DISCLAIMER
        caption+='Game outcome: '+r['fact_url']+'\n'+DVIDS_DISCLAIMER+'\n'
    (out.parent/'caption.txt').write_text(caption)
    entry.update(status='REVIEW_REQUIRED',video_sha256=review['video_sha256'],source_media_sha256=r['source_sha256'],completed_at=api.now());entry.pop('blocker',None)
    return out

def phase_timing(r,seconds):
    length=sum(seconds)
    setup,development,resolution=(sum(n for n,s in zip(seconds,r['scenes']) if s['id'] in r['story_arc'][phase]) for phase in ('setup','development','resolution'))
    return setup<=length*.40 and development>=length*.25 and resolution>=max(2.7,length*.15)

def verify_delivery_manifest(review,api):
    r=next((r for r in catalog() if action_story.recipe_hash(r)==review.get('source_recipe_sha256')),None)
    if not r:return False
    from public_media import fresh_source, source_age, PREFERRED_CONTENT_AGE_DAYS
    if not fresh_source(r) or source_age(r)>PREFERRED_CONTENT_AGE_DAYS: return False
    try:
        verify_recipe(r,api);q=review['quality']; p=review['plan']; d=q['scene_seconds'];f=q['scene_framing'];diff=q['source_pixel_differences']; motion=q['source_motion'];a=review['attribution']
        return bool(review['editorial_gate_version']==api.EDITORIAL_GATE_VERSION and review['source_media_sha256']==r['source_sha256'] and review['editorial_category']==r['curated_category']
            and p=={'title':r['title'],'description':r['description'],'scenes':selected_scenes(r,q['scene_narration_choices'])} and review['editorial_review']['facts']==r['facts'] and review['editorial_review']['status']=='passed'
            and q['assets']==r['assets'] and q['exact_source_footage'] is True and q['opening_title']==r['opening_title'] and q['context_label']==r['context_label']
            and q['decode']=='passed' and q['dimensions']==[1080,1920] and q['audio'] is True
            and len(d)==len(f)==len(r['scenes']) and phase_timing(r,d) and q.get('scene_timing_policy')=='natural-source-span-v2' and variant_proof_valid(r,d,q)
            and r['duration_window'][0]<=sum(d)<=r['duration_window'][1] and abs(q['duration_seconds']-sum(d))<=.5
            and sum(x['foreground_height_fraction']*n for x,n in zip(f,d))/sum(d)>=.48
            and len(diff)==len(d)-1 and sum(x>=12 for x in diff)>=3 and set(motion)=={s['id'] for s in r['scenes']}
            and all(len(v)==2 and all(0<=n<=255 for n in v) for v in motion.values()) and sum(max(v)>=7 for v in motion.values())>=3
            and a=={'creator':r['creator'],'url':r['attribution_url'],'license':r['license'],'license_url':r['license_url']}
            and review['soundtrack']=={'mode':'none','embedded':False}
            and (not staged(r) or (set(q.get('video_only_source_proofs',{}))=={x['id'] for x in r['assets']} and all(staged_proof_valid(r,x,q['video_only_source_proofs'][x['id']]) for x in r['assets']))))
    except (api.Hold,TypeError,ValueError,KeyError,ZeroDivisionError): return False
