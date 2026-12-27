"""Optional editorial music recommendations and explicitly authorized local mixes.

Trend records are text metadata only. Never download a platform sound, use
platform-only licenses in a cross-platform file, or add default stock music.
"""
import re
from datetime import datetime, date, timezone, timedelta
from pathlib import Path
from urllib.parse import urlsplit

PLATFORM = {'tiktok': 'TikTok', 'instagram': 'Instagram Reels', 'youtube': 'YouTube Shorts'}
PLATFORM_LIBRARIES = {
    'tiktok': 'https://ads.tiktok.com/business/creativecenter/music/pc/en?region=US',
    'instagram': 'https://help.instagram.com/637936641677566/',
    'youtube': 'https://charts.youtube.com/charts/TopShortsSongs/us/weekly',
}
SENSITIVE = re.compile(r'\b(?:death|died|fatal|killed|shooting|attack|war|violence|victims?|disaster|tragedy|injur(?:y|ies|ed)|abuse|controversy|arrest|election|president|crisis)\b', re.I)
FIT = (
    ('holiday', r'\b(?:christmas|holiday celebration|new year celebration)\b'),
    ('city_night', r'\b(?:city skyline|nighttime city|night walk|city at night|new york night)\b'),
    ('nostalgia', r'\b(?:throwback|then and now|before and after|childhood memory|reunion|remember when|year in review)\b'),
    ('comedy', r'\b(?:funny|comedy|comedian|hilarious|laughing|awkward moment|unexpected reaction|comedic reveal)\b'),
    ('celebration', r'\b(?:wins?|winning|victory|celebration|champion|championship|milestone|record-breaking)\b'),
    ('reveal', r'\b(?:makeover|transformation|behind the scenes|big reveal|unboxing|fashion|new look)\b'),
    ('energy', r'\b(?:training|sprint|race finish|highlights|fast montage|dance|energetic montage|gym)\b'),
)


def editorial_fit(entry, *, description=''):
    category = entry.get('editorial_category') or entry.get('category')
    text = str(entry.get('title') or '') + ' ' + str(description or '')
    manifest = entry.get('music') if isinstance(entry.get('music'), dict) else {}
    if manifest.get('mode') == 'none' or category in ('world_news', 'president', 'science') or SENSITIVE.search(text):
        return None
    # Do not infer mood from a category alone. A generic actor interview,
    # science explanation or news clip should retain its original audio.
    if category not in ('creators', 'movies', 'culture', 'sports', 'music', 'custom'):
        return None
    for mood, pattern in FIT:
        if re.search(pattern, text, re.I):
            return mood
    return None


def trend_candidates(snapshot, mood, *, today=None):
    today = today or datetime.now(timezone.utc).date()
    if not isinstance(snapshot, dict):
        return []
    eligible = []
    tracks = snapshot.get('tracks', [])
    if not isinstance(tracks, list):
        return []
    for item in tracks:
        if not isinstance(item, dict) or item.get('platform') not in PLATFORM or mood not in item.get('fits', []):
            continue
        try:
            observed = date.fromisoformat(item['observed_on'])
            expires = date.fromisoformat(item['expires_on'])
            link = urlsplit(item['source_url'])
            if (not 0 <= (today-observed).days <= 14 or today > expires or expires > observed + timedelta(days=14)
                    or link.scheme != 'https' or not link.hostname or link.username or link.password):
                continue
        except (KeyError, ValueError, TypeError):
            continue
        title, artist = str(item.get('title', '')).strip(), str(item.get('artist', '')).strip()
        if not title or not artist or len(title) > 160 or len(artist) > 160:
            continue
        eligible.append({k: item[k] for k in ('platform','title','artist','source_url','observed_on','expires_on')
                         if k in item})
    # One matching candidate per platform, not a generic playlist.
    return [next(item for item in eligible if item['platform'] == platform)
            for platform in PLATFORM if any(item['platform'] == platform for item in eligible)]


def decision(entry, *, api, description='', intro_seconds=None):
    mood = editorial_fit(entry, description=description)
    if not mood:
        return {'mode': 'none', 'reason': 'No clearly fitting soundtrack; preserve original audio', 'embedded': False}
    try:
        snapshot = api.load(api.STATE / 'music_trends.json', None)
        if snapshot is None:
            snapshot = api.load(api.ROOT / 'assets' / 'music_trends.json', {})
    except (OSError, ValueError, TypeError):
        snapshot = {}
    candidates = trend_candidates(snapshot, mood)
    return {'mode': 'platform_suggestion' if candidates else 'no_verified_match',
            'fit': mood, 'embedded': False, 'suggestions': candidates,
            'placement': 'Brief opening or visual transition; leave original speech audible',
            'license_check': 'Reported trend only; verify actual availability and account-specific music rights in each app before adding',
            'platform_libraries': PLATFORM_LIBRARIES}


def mix_if_authorized(video, entry, music, *, api, target, intro_seconds=None):
    """Mix only audio already supplied through an explicitly authorized local manifest."""
    manifest = entry.get('music') or {}
    if (not music.get('fit') or not isinstance(manifest, dict) or manifest.get('mode') != 'mix'
            or manifest.get('rights_confirmed') is not True
            or manifest.get('cross_platform_commercial') is not True
            or not manifest.get('rights_note') or not manifest.get('artist') or not manifest.get('title')
            or manifest.get('style') in ('generic_stock', 'piano_background', 'corporate')
            or music['fit'] not in manifest.get('fits', [])):
        return music
    # Speech-led clips only get an optional intro accent. For all other drafts,
    # a maximum five-second cue preserves the user's demand for occasional music.
    try:
        track = api.local_file(manifest['path'])
        if api.digest(track) != manifest.get('sha256'):
            raise api.Hold('Music checksum mismatch')
        seconds = min(5., float(intro_seconds) if intro_seconds is not None else 5., api.duration(video))
        if seconds < 1.5 or api.duration(track) < seconds:
            raise api.Hold('Approved music cue is too short')
        if not any(s.get('codec_type') == 'audio' for s in api.probe(track).get('streams', [])):
            raise api.Hold('Approved music cue has no audio stream')
        # Quiet music under speech, never replace the speech or import a sound
        # from TikTok, Instagram or YouTube. Pad bed with silence after its cue.
        tmp = video.with_name('soundtrack.partial.mp4')
        fade = min(.35, seconds/4)
        filters = (f'[1:a]atrim=0:{seconds:.3f},asetpts=PTS-STARTPTS,volume=0.10,'
                   f'afade=t=in:st=0:d={fade:.3f},afade=t=out:st={seconds-fade:.3f}:d={fade:.3f},apad[bed];'
                   '[0:a][bed]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.84[out]')
        api.run(['ffmpeg','-v','error','-y','-i',str(video),'-i',str(track),
                 '-filter_complex',filters,'-map','0:v:0','-map','[out]','-c:v','copy','-c:a','aac',
                 '-ar','48000','-ac','2','-movflags','+faststart',str(tmp)],timeout=120)
        if abs(api.duration(tmp)-api.duration(video)) > .12:
            raise api.Hold('Music changed draft duration')
        verified = api.media_quality(tmp,target)
        tmp.replace(video)
        return {**music, 'mode':'authorized_local_mix','embedded':True,
                'track':{'title':str(manifest['title']), 'artist':str(manifest['artist']),
                         'rights_note':str(manifest['rights_note']), 'sha256':manifest['sha256']},
                'cue_seconds':seconds,'mix':'original speech preserved; cue at 10% amplitude with fades',
                'audio_peak_db':verified.get('audio_peak_db')}
    except (api.Hold, api.Wait, KeyError, ValueError, TypeError, OSError):
        video.with_name('soundtrack.partial.mp4').unlink(missing_ok=True)
        return {**music, 'mix_status':'skipped; no verified fitting local mix'}


def review_note(music):
    if not isinstance(music, dict):
        return ''
    if music.get('embedded'):
        track = music.get('track', {})
        return 'EDIT NOTE — music mixed: ' + str(track.get('title','')) + ' — ' + str(track.get('artist','')) + '. Review voice balance.'
    if music.get('mode') != 'platform_suggestion':
        return ''
    lines = ['EDIT NOTE — optional soundtrack suggestions (not embedded; do not include this note in the post caption):']
    for item in music.get('suggestions', []):
        platform = PLATFORM.get(item.get('platform'))
        if platform and item.get('title') and item.get('artist'):
            lines.append(f"{platform}: {item['title']} — {item['artist']} (reported trend {item['observed_on']}; {item['source_url']})")
    if len(lines) == 1:
        return ''
    return '\n'.join(lines) + '\nUse only if it fits the actual cut and is licensed for your account; otherwise keep original audio.'
