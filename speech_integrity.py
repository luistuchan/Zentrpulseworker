"""Verify spoken words on the final encoded video, not the script or input track."""
import difflib
import math
import re

VERSION = 1
_MODEL = None
_DIGITS = ('zero one two three four five six seven eight nine').split()
_TEENS = ('ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen').split()
_TENS = ('zero ten twenty thirty forty fifty sixty seventy eighty ninety').split()

def _number(n):
    if n < 10:
        return [_DIGITS[n]]
    if n < 20:
        return [_TEENS[n-10]]
    if n < 100:
        return [_TENS[n//10]] + (_number(n%10) if n%10 else [])
    if 1900 <= n <= 2099:
        return _number(n//100) + (_number(n%100) if n%100 else ['hundred'])
    if n < 1000:
        return _number(n//100) + ['hundred'] + (_number(n%100) if n%100 else [])
    return [str(n)]

def tokens(text):
    text = re.sub(r"(?<=\d),(?=\d)", "", text.lower()).replace("’", "'")
    # Common apostrophe variants do not constitute missing speech.
    text = text.replace("'", "")
    ordinal = {'1st':'first','2nd':'second','3rd':'third','4th':'fourth','5th':'fifth','6th':'sixth','7th':'seventh','8th':'eighth','9th':'ninth','10th':'tenth','11th':'eleventh','12th':'twelfth','13th':'thirteenth','14th':'fourteenth','15th':'fifteenth','16th':'sixteenth','17th':'seventeenth','18th':'eighteenth','19th':'nineteenth','20th':'twentieth','21st':'twenty first','22nd':'twenty second','23rd':'twenty third','24th':'twenty fourth','25th':'twenty fifth','26th':'twenty sixth','27th':'twenty seventh','28th':'twenty eighth','29th':'twenty ninth','30th':'thirtieth','31st':'thirty first'}
    text=re.sub(r"\b\d+(?:st|nd|rd|th)\b",lambda m:ordinal.get(m.group(),m.group()),text)
    out = []
    for token in re.findall(r"[a-z]+|\d+", text):
        out.extend(_number(int(token)) if token.isdigit() and len(token)<5 else [token])
    # Whisper may spell a single spoken compound as two adjacent words.
    # Normalize only this audited orthographic variant; never stem, fuzzily
    # match words, insert a missing token, or normalize verb tense.
    normalized = []
    i = 0
    while i < len(out):
        if out[i:i+2] == ['bird', 'song']:
            normalized.append('birdsong')
            i += 2
        else:
            normalized.append(out[i])
            i += 1
    return normalized

def compare(expected, heard, *, partial=False, strict_edges=False):
    """An omitted opening/closing word fails even if overall coverage is high."""
    a, b = tokens(expected), tokens(heard)
    if not a or not b:
        return {'pass': False, 'matched_fraction': 0., 'opening': False, 'ending': False}
    matches = difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()
    mapped = {i+k:j+k for i,j,n in matches for k in range(n)}
    fraction = len(mapped)/len(a)
    edge = min(2, len(a))
    opening = all(i in mapped for i in range(edge))
    ending = all(i in mapped for i in range(len(a)-edge,len(a)))
    extra_opening = strict_edges and 0 in mapped and mapped[0]!=0
    extra_ending = strict_edges and len(a)-1 in mapped and mapped[len(a)-1]!=len(b)-1
    if strict_edges:
        # Reviewed original intervals must not contain uncaptioned fragments
        # from preceding/following sentences, even when all intended words exist.
        opening = opening and mapped.get(0)==0
        ending = ending and mapped.get(len(a)-1)==len(b)-1
    # Known original captions may intentionally omit ambiguous words; narration
    # must contain every intended token, in order, with no inserted words.
    exact = a == b
    ok = opening and ending and (fraction >= .85 if partial else exact)
    return {'pass': ok, 'matched_fraction': round(fraction,3), 'opening': opening,
            'ending': ending, 'expected': expected, 'heard': heard,
            'extra_opening':bool(extra_opening),'extra_ending':bool(extra_ending)}

def expected_sections(review):
    q=review.get('quality',{})
    if review.get('content_type') == 'verified_exchange':
        cut=review['source_range']
        return [(0.,float(cut['end'])-float(cut['start']),
                 ' '.join(w['word'] for w in review['transcript_words']),True)]
    if review.get('content_type') == 'clipper':
        intro=review['intro']
        cut=review['source_range']
        if intro.get('mode') == 'original_source':
            return [(0.,float(cut['end'])-float(cut['start']),
                     ' '.join(w['word'] for w in review['transcript_words']),True)]
        return [(0.,float(intro['seconds']),intro['narration'],False),
                (float(intro['source_audio_starts_at']),float(intro['source_audio_starts_at'])+float(cut['end'])-float(cut['start']),
                 ' '.join(w['word'] for w in review['transcript_words']),True)]
    scenes=review['plan']['scenes']
    spans=q['scene_seconds']
    if len(scenes)!=len(spans):
        raise ValueError('Missing rendered scene timings')
    offset=0.; result=[]
    for scene,span in zip(scenes,spans):
        span=float(span)
        if not math.isfinite(span) or span<=0:
            raise ValueError('Invalid scene timing')
        original=scene.get('audio_mode')=='original'
        spoken=' '.join(w['word'] for w in scene['caption_words']) if original else scene.get('narration','')
        if spoken.strip():
            result.append((offset,offset+span,spoken,original))
        offset+=span
    return result

def transcribe(path, api, start=None, end=None):
    global _MODEL
    from faster_whisper import WhisperModel
    if _MODEL is None:
        _MODEL=WhisperModel('base',device='cpu',compute_type='int8',cpu_threads=2,
                            download_root=str(api.WORK/'asr-models'))
    # No script, initial prompt or prior transcript is supplied to the model.
    import numpy as np
    bounds=[] if start is None else ['-ss',f'{start:.3f}','-t',f'{end-start:.3f}']
    pcm=api.run(['ffmpeg','-v','error','-i',str(path),*bounds,'-vn','-ac','1','-ar','16000','-f','f32le','-'])
    audio=np.frombuffer(pcm,dtype='<f4')
    if start is not None:
        # Independent section pass with a small silent guard, no script prompt.
        audio=np.pad(audio,(2400,2400))
    parts,_=_MODEL.transcribe(audio,language='en',word_timestamps=True,
                             vad_filter=False,condition_on_previous_text=False,beam_size=5)
    return [(float(w.start),float(w.end),w.word) for p in parts for w in (p.words or [])]

def bounded_tail_matches(review, check, expected):
    """Disambiguate repeated ending tokens using an independent short ASR window.

    Whole-clip ASR can collapse a repeated final phrase. Only use this for a
    reviewed original range with verified continuous waveform and a separately
    decoded exact four-word ending; never excuse an actually omitted final word.
    """
    try:
        proof = review['quality']['source_audio_proof']
        tail = check['tail_proof']
        words = review['transcript_words']
        target = ' '.join(w['word'] for w in words[-4:])
        bounds = (max(0., words[-4]['start']-.10), review['source_range']['end'])
        observed = compare(expected, check['heard'], partial=True, strict_edges=True)
        heard_tokens=tokens(tail['heard'])
        tail_exact=heard_tokens==tokens(target)
        # The deliberate 100ms lead-in can overlap the preceding *known*
        # source word (e.g. "down on Monday December 21st"). Accept it only
        # if the exact previous word is in the catalog and its actual
        # timing overlaps this isolated window. No arbitrary extra speech,
        # missing terminal word, or relaxed ordinal approximation is allowed.
        if len(words)>=5:
            previous=words[-5]
            if previous['start']-.10<=bounds[0]<=previous['end']:
                tail_exact=tail_exact or heard_tokens==tokens(previous['word']+' '+target)
        return bool(review.get('bounded_source') is True and proof['pass'] is True
                    and proof['video_sha256']==review['video_sha256']
                    and observed['opening'] and observed['matched_fraction']>=.85
                    and not observed.get('extra_opening') and not observed.get('extra_ending')
                    and tail['expected']==target and tail['heard']
                    and abs(tail['start']-bounds[0])<.001 and abs(tail['end']-bounds[1])<.001
                    and tail_exact)
    except (KeyError,TypeError,ValueError):
        return False


def ensure(review, path, api):
    try:
        sections=expected_sections(review)
        if not sections:
            raise ValueError('No speech sections to verify')
        heard=transcribe(path,api)
    except Exception as exc:
        raise api.Wait('Final speech verification unavailable; do not deliver without it') from exc
    checks=[]
    for start,end,expected,partial in sections:
        # Assign decoded audio by word midpoint, not by the intended captions.
        observed=' '.join(w for lo,hi,w in heard if start <= (lo+hi)/2 < end)
        strict=review.get('bounded_source') is True
        check=compare(expected,observed,partial=partial,strict_edges=strict)
        # Do not let a second ASR pass silently erase a detected adjacent
        # fragment from otherwise strongly matched reviewed speech.
        edge_fragment=strict and check['matched_fraction']>=.85 and (check.get('extra_opening') or check.get('extra_ending'))
        if not check['pass'] and not edge_fragment:
            try:
                isolated=transcribe(path,api,max(0.,start-.04),end+.08)
                alternate=' '.join(w for _,_,w in isolated)
                isolated_check=compare(expected,alternate,partial=partial,strict_edges=strict)
                if isolated_check['pass'] or isolated_check['matched_fraction']>check['matched_fraction']:
                    check=isolated_check
            except Exception:
                pass
        if (not check['pass'] and not edge_fragment and partial and review.get('bounded_source') is True
                and check['opening'] and check['matched_fraction']>=.85 and not check['ending']):
            try:
                tail_words=review['transcript_words'][-4:]
                tail_start=max(0.,tail_words[0]['start']-.10)
                tail_end=review['source_range']['end']
                tail_heard=' '.join(w for _,_,w in transcribe(path,api,tail_start,tail_end))
                check['tail_proof']={'expected':' '.join(w['word'] for w in tail_words),
                                     'heard':tail_heard,'start':tail_start,'end':tail_end}
                if bounded_tail_matches(review,check,expected):
                    check['pass']=check['ending']=True
            except Exception:
                pass
        check.update(start=round(start,3),end=round(end,3),original=partial)
        checks.append(check)
    report={'version':VERSION,'video_sha256':api.digest(path),'method':'unprompted ASR on final encoded MP4',
            'pass':all(c['pass'] for c in checks),'sections':checks}
    api.atomic_json(path.parent/'speech-integrity.json',report)
    if not report['pass']:
        failed=next(c for c in checks if not c['pass'])
        raise api.Hold(f"Final speech integrity: missing or mismatched words at {failed['start']:.2f}s; reject draft rather than deliver")
    review.setdefault('quality',{})['speech_integrity']=report
    return report

def verified(review):
    report=review.get('quality',{}).get('speech_integrity',{})
    try:
        sections=expected_sections(review)
        checks=report['sections']
        return (report.get('version')==VERSION and report.get('pass') is True
                and report.get('video_sha256')==review['video_sha256']
                and len(checks)==len(sections)>0
                and all(c.get('pass') is True and c.get('opening') is True and c.get('ending') is True
                        and c.get('expected')==s[2] and (compare(s[2],c.get('heard',''),partial=s[3],strict_edges=review.get('bounded_source') is True)['pass']
                                                            or bounded_tail_matches(review,c,s[2]))
                        and abs(c['start']-s[0])<.002 and abs(c['end']-s[1])<.002
                        for c,s in zip(checks,sections)))
    except (KeyError,TypeError,ValueError):
        return False
