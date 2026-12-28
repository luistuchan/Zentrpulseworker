"""Free, bounded, license-screened public video discovery for Pulse.
Provider metadata is not proof of ownership; all output is review-only.
"""
import hashlib
import json
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
import html
from itertools import islice
from html.parser import HTMLParser
import re
import time
import urllib.parse as u


def permitted_license(value):
    value = str(value or '').strip().lower()
    return bool(re.fullmatch(r'https?://(?:www\.)?creativecommons\.org/(?:licenses/by/[1-4]\.0|publicdomain/(?:zero|mark)/1\.0)/?', value)
                or re.fullmatch(r'cc by [1-4]\.0|cc0(?: 1\.0)?|public domain', value))


def archive_unverified_copy(title, attribution_url):
    # Archived copies of commercial interviews/news broadcasts or social
    # videos cannot rely solely on the archive uploader's license label.
    # Originals supplied by their rights holder remain eligible.
    try:
        ident = u.urlsplit(str(attribution_url or '')).path.rsplit('/', 1)[-1].lower()
    except ValueError:
        return True
    return (ident.startswith('youtube-')
            or bool(re.search(r'\b(?:full movie|full-length feature film|uncut.+(?:dubbed|subtitled)|(?:dubbed|subtitled).+uncut)\b', str(title or ''), re.I))
            or bool(re.search(r'\b(?:rolling\s*stone|rollingstone|60\s*minutes|china tv news|swiss radio and television|cctv|rtl2?|sat\.?\s*1|prosieben)\b',
                              str(title or ''), re.I)))


def archive_mark_supported(creator, description):
    # The Public Domain Mark is a label, not a grant of rights. A modern
    # documentary uploaded by someone other than its author cannot be
    # presumed reusable solely because the uploader selected that label.
    # Limit unattended ingestion of marked Archive copies to attributed
    # government material with matching official provenance and rights text.
    description = str(description or '')
    if not re.search(r'public domain|no u\.s\. copyright|not subject to copyright', description, re.I):
        return False
    agencies = ((r'\bNOAA\b|National Oceanic and Atmospheric Administration', 'noaa.gov'),
                (r'\bNASA\b|National Aeronautics and Space Administration', 'nasa.gov'),
                (r'\bUSGS\b|Geological Survey', 'usgs.gov'),
                (r'\bNPS\b|National Park Service', 'nps.gov'))
    hosts = set()
    for url in re.findall(r'https://[^\s<>"]+', description):
        try:
            parsed = u.urlsplit(url)
            if parsed.hostname and not parsed.username and not parsed.password:
                hosts.add(parsed.hostname)
        except ValueError:
            continue
    for agency, domain in agencies:
        if re.search(agency, str(creator or ''), re.I) and any(host == domain or host.endswith('.' + domain) for host in hosts):
            return True
    return False


def unknown_language_risk(title, description, language):
    # The metadata language can be unknown despite an explicitly non-English
    # interview. Strong Arabic script evidence in both the title and opening
    # description is useful preflight, not a substitute for speech ASR.
    if language_state(language) != 'unknown':
        return False
    arabic_words = r'[\u0621-\u064a\u066e-\u06d3]{2,}'
    return (len(re.findall(arabic_words, str(title or ''))) >= 3 and
            len(re.findall(arabic_words, searchable_text(description)[:180])) >= 4)


def language_state(value):
    """Metadata triage only. Unknown is permitted; actual speech still needs ASR."""
    if isinstance(value, dict):
        value = value.get('id') or value.get('label')
    if isinstance(value, (list, tuple)):
        states = {language_state(item) for item in value}
        return 'english' if 'english' in states else 'other' if states == {'other'} else 'unknown'
    value = str(value or '').strip().lower().replace('_', '-')
    if value in ('', 'und', 'unknown', 'undetermined', 'mul', 'multiple', 'zxx', 'none', 'not applicable'):
        return 'unknown'
    if value in ('en', 'eng', 'english') or value.startswith(('en-', 'english ')):
        return 'english'
    return 'other'


# A recent upload or rights-check is not evidence that an old recording is new.
PREFERRED_CONTENT_AGE_DAYS = 30
MAX_CONTENT_AGE_DAYS = 90
_ARCHIVAL_TITLE = re.compile(r"\b(?:archival footage|archive footage|silent film|historical footage|historic footage|throwback|old footage|vintage footage|classic film|restored footage|reupload|re-upload)\b", re.I)


def content_date(value):
    """Require a complete calendar day, never a year or upload timestamp guess."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T[0-9:.]+(?:Z|[+-]\d{2}:\d{2})?)?", value):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def date_age(value, *, today=None):
    day = content_date(value)
    age = ((today or datetime.now(timezone.utc).date()) - day).days if day else None
    return age if age is not None and age >= 0 else None


def source_age(media, *, today=None):
    provider = media.get('provider')
    if provider in ('DVIDS verified editorial','White House verified Commons editorial',
                     'Public domain silent film verified Commons editorial','Library of Congress verified silent archival editorial','NASA+ verified mission editorial','Verified first-party press kit'):
        value = media.get('recorded_on')
    else:
        basis = {'Internet Archive':'original_item_date', 'PeerTube':'originally_published',
                 'NASA':'date_created', 'Library of Congress':'recorded_date'}.get(provider)
        if not basis or media.get('source_date_basis') != basis:
            return None
        value = media.get('source_content_date')
    return date_age(value, today=today)


def fresh_source(media, *, today=None):
    age = source_age(media, today=today)
    return (age is not None and age <= MAX_CONTENT_AGE_DAYS
            and not _ARCHIVAL_TITLE.search(str(media.get('title') or '')))


def known_soundtrack_or_repost(title, description=''):
    """Metadata signals of actual music or third-party edits, not interviews about music."""
    title=str(title or '')
    description=str(description or '')
    return bool(re.search(
        r"\b(?:music added|music video|official audio|karaoke|nursery rhymes?|kids songs?|"
        r"piano cover|guitar cover|song cover|cover music|livestream music|live concert|"
        r"instrumental track|song performance|reaction compilation|reupload|re-upload)\b|#stitch\b",
        title,re.I) or re.search(
        r"\b(?:music by|music provided by|soundtrack by|background music by|"
        r"contains copyrighted music|music licensed from)\b",description,re.I))


def source_priority(media):
    """Prefer known English speech-oriented sources and short, manageable files."""
    language = language_state(media.get('language'))
    text = searchable_text(str(media.get('title') or '') + ' ' + str(media.get('description') or ''))
    speech = bool(re.search(r'\b(interview|podcast|discussion|speaks|explains|question|lecture|talk|conversation|demonstration)\b', text, re.I))
    seconds = media_seconds(media.get('duration_seconds'))
    age = source_age(media)
    compelling = bool(re.search(r"\b(?:unexpected|surprise|funny|reaction|record|comeback|wins?|rescued?|reunion|celebration|challenge|reveal)\b", text, re.I))
    return (0 if age is not None and age <= PREFERRED_CONTENT_AGE_DAYS else 1 if age is not None and age <= MAX_CONTENT_AGE_DAYS else 2,
            0 if compelling else 1, age if age is not None else 999999,
            0 if language == 'english' else 1 if language == 'unknown' else 2,
            0 if media.get('has_audio') is True else 1,
            0 if speech else 1,
            0 if seconds is not None and 30 <= seconds <= 420 else 1)


def terms(query):
    return set(re.findall(r'[a-z0-9]{3,}', query.lower())) - {'the', 'and', 'for', 'with', 'video', 'footage'}


def searchable_text(value):
    # URLs, HTML attributes, and linked sibling filenames aren't evidence
    # that this particular clip depicts the requested topic.
    text = html.unescape(re.sub(r'<[^>]*>', ' ', str(value or '')))
    return re.sub(r'https?://[^\s<>]+', ' ', text, flags=re.I)


def relevant(query, description):
    wanted = terms(query)
    return bool(wanted) and len(wanted & terms(searchable_text(description))) >= min(2, len(wanted))


def editorial_query_relevant(query, title, description):
    """A local search lead must describe the requested subject and format together.

    Search indexes often match unrelated terms spread across long copied articles.
    Require the query terms within one short metadata passage, never HTML links.
    This is only preflight; actual language, footage, and editorial gates still apply.
    """
    wanted = terms(query)
    if not wanted:
        return False
    words = re.findall(r'[a-z0-9]{3,}', searchable_text(str(title or '') + ' ' + str(description or '')).lower())
    return any(wanted <= set(words[i:i+24]) for i, word in enumerate(words) if word in wanted)


DVIDS_DISCLAIMER = 'The appearance of U.S. Department of War (DoW) visual information does not imply or constitute DoW endorsement.'
DVIDS_PROVIDER = 'DVIDS verified editorial'


def dvids_catalog():
    """Small, manually substantiated first-party catalog, not a scraper or rights override."""
    try:
        document = json.loads((Path(__file__).resolve().parent / 'assets' / 'editorial_sources.json').read_text())
        return document['sources'] if document.get('schema_version') == 1 and isinstance(document.get('sources'), list) else []
    except (OSError, ValueError, KeyError, TypeError):
        return []


def verified_dvids_source(media):
    if not isinstance(media, dict) or media.get('provider') != DVIDS_PROVIDER:
        return False
    # Only exact cataloged records, with dated item-level provenance. A random
    # CloudFront URL, asserted license or title cannot grant this privilege.
    if not any(isinstance(r, dict) and all(media.get(k) == v for k,v in r.items()) for r in dvids_catalog()):
        return False
    try:
        page = u.urlsplit(media['attribution_url']); embed = u.urlsplit(media['embed_url']); src = u.urlsplit(media['source_url'])
        identity = re.fullmatch(r'/video/(\d+)/[a-z0-9-]+', page.path)
        checked = date.fromisoformat(media['rights_checked_on'])
        age = (datetime.now(timezone.utc).date() - checked).days
        return bool(identity and page.scheme == embed.scheme == src.scheme == 'https'
                    and page.netloc == embed.netloc == 'www.dvidshub.net'
                    and embed.path == '/video/embed/' + identity[1]
                    and src.netloc == 'd34w7g4gy10iej.cloudfront.net'
                    and re.fullmatch(r'/video/\d{4}/(DOD_\d+)/\1(?:-\d+x\d+-\d+k)?\.mp4', src.path)
                    and not any(x.query or x.fragment for x in (page,embed,src))
                    and media['license_url'] == 'https://www.dvidshub.net/about/copyright'
                    and media['license'].startswith('Public domain (DVIDS item rights notice')
                    and 0 <= age <= 14 and 0 < media['size_bytes'] <= 250_000_000
                    and 20 <= media['duration_seconds'] <= 1200)
    except (KeyError, TypeError, ValueError):
        return False


COMMONS_EXCHANGE_PROVIDER = 'White House verified Commons editorial'


def verified_commons_exchange(media):
    """Do not treat arbitrary Commons uploads as official government footage."""
    if not isinstance(media,dict) or media.get('provider')!=COMMONS_EXCHANGE_PROVIDER or media.get('format')!='speech_exchange':
        return False
    if not any(all(media.get(k)==v for k,v in r.items()) for r in dvids_catalog() if isinstance(r,dict)):
        return False
    try:
        page=u.urlsplit(media['attribution_url']); official=u.urlsplit(media['official_url']); src=u.urlsplit(media['source_url'])
        age=(datetime.now(timezone.utc).date()-date.fromisoformat(media['rights_checked_on'])).days
        return bool(page.scheme==official.scheme==src.scheme=='https' and page.netloc=='commons.wikimedia.org'
                    and page.path.startswith('/wiki/File:') and official.netloc=='www.whitehouse.gov'
                    and official.path.startswith('/videos/') and src.netloc=='upload.wikimedia.org'
                    and re.fullmatch(r'/wikipedia/commons/[0-9a-f]/[0-9a-f]{2}/[^/]+\.webm',src.path)
                    and u.unquote(page.path.removeprefix('/wiki/File:'))==u.unquote(src.path.rsplit('/',1)[-1])
                    and not any(x.query or x.fragment for x in (page,official,src))
                    and re.fullmatch(r'[A-Za-z0-9_-]{11}',media['official_video_id'])
                    and ((media.get('bounded_source') is True and re.fullmatch(r'[a-z0-9]{20,45}',media['upstream_sha1']))
                         or (not media.get('bounded_source') and re.fullmatch(r'[a-f0-9]{64}',media['source_sha256'])))
                    and media['license'].startswith('Public domain (official U.S. Executive Office of the President footage')
                    and media['license_url']=='https://creativecommons.org/publicdomain/mark/1.0/'
                    and 0<=age<=14 and (
                        0<media['size_bytes']<=2_000_000_000 and 20<=media['duration_seconds']<=7200
                        if media.get('bounded_source') is True and media.get('staged_source')
                        else 0<media['size_bytes']<=250_000_000 and 20<=media['duration_seconds']<=1200))
    except (KeyError,TypeError,ValueError):
        return False


NASA_HLS_PROVIDER = 'NASA+ verified mission editorial'


def verified_nasa_hls(media):
    # An arbitrary HLS URL or apparent NASA logo is not reuse permission.
    if not isinstance(media,dict) or media.get('provider')!=NASA_HLS_PROVIDER or media.get('format')!='speech_exchange' or media.get('bounded_source') is not True or not media.get('staged_source'):
        return False
    if not any(all(media.get(k)==v for k,v in r.items()) for r in dvids_catalog() if isinstance(r,dict)):
        return False
    try:
        import nasa_hls
        official=u.urlsplit(media['official_url']);facts=u.urlsplit(media['facts_source'])
        age=date_age(media['rights_checked_on'])
        return bool(age is not None and age<=14 and date_age(media['recorded_on'])<=14
            and official.scheme=='https' and official.netloc=='plus.nasa.gov' and re.fullmatch(r'/scheduled-video/[a-z0-9-]+/',official.path)
            and facts.scheme=='https' and facts.netloc=='www.nasa.gov' and facts.path.startswith('/blogs/spacestation/')
            and media['attribution_url']==media['official_url']
            and nasa_hls.safe_master(media['stream_master'])
            and media['source_url']==media['stream_master'].replace('master.m3u8','master_1080.m3u8')
            and re.fullmatch(r'[A-Za-z0-9_-]{11}',media['official_video_id'])
            and re.fullmatch(r'[a-f0-9]{64}',media['upstream_manifest_sha256'])
            and 1<=len(media['source_segments'])<=4
            and all(re.fullmatch(r'master_1080_[0-9]+[.]ts',x) for x in media['source_segments'])
            and 0<media['duration_seconds']<=36000
            and media['license'].startswith('Public domain (NASA original mission footage and commentary')
            and media['license_url']==nasa_hls.GUIDELINES
            and media['creator']=='NASA'
            and media['curated_category']=='science')
    except (KeyError,TypeError,ValueError):
        return False


def verified_editorial_exchange(media):
    return verified_commons_exchange(media) or verified_nasa_hls(media)


def reverify_editorial_exchange(media,api):
    if verified_nasa_hls(media):
        import official_range
        return official_range.reverify(media,api)
    return reverify_commons_exchange(media,api)


def reverify_commons_exchange(media,api):
    if not verified_commons_exchange(media):
        return False
    if media.get('bounded_source') is True:
        import official_range
        return official_range.reverify(media,api)
    page,final,_=api.http(media['attribution_url'],limit=1_000_000,retries=0)
    official,actual,_=api.http(media['official_url'],limit=1_000_000,retries=0)
    text=html.unescape(page.decode(errors='replace'))
    return (final==media['attribution_url'] and actual==media['official_url']
            and media['source_url'] in text and media['official_video_id'] in text
            and media['official_video_id'] in official.decode(errors='replace')
            and ('PD-USGov' in text or 'Executive Office of the President' in text)
            and 'public domain' in text.lower())


COMMONS_SILENT_FILM_PROVIDER = 'Public domain silent film verified Commons editorial'
LOC_SILENT_FILM_PROVIDER = 'Library of Congress verified silent archival editorial'
SILENT_FILM_PROVIDERS = (COMMONS_SILENT_FILM_PROVIDER, LOC_SILENT_FILM_PROVIDER)


def verified_commons_film(media):
    """Only explicitly reviewed US public-domain silent films with no attached soundtrack."""
    if not isinstance(media,dict) or media.get('provider') not in SILENT_FILM_PROVIDERS or media.get('format')!='action_story':
        return False
    if not any(all(media.get(k)==v for k,v in r.items()) for r in dvids_catalog() if isinstance(r,dict)):
        return False
    try:
        page=u.urlsplit(media['attribution_url']);src=u.urlsplit(media['source_url']);fact=u.urlsplit(media['fact_source_url'])
        today=datetime.now(timezone.utc).date()
        age=(today-date.fromisoformat(media['rights_checked_on'])).days
        year=int(media['recorded_on'])
        if media['provider']==LOC_SILENT_FILM_PROVIDER:
            match=re.fullmatch(r'ntscrm\.(\d{8})',media['parent_source'])
            return bool(match and 0<=age<=14 and 1890<=year<=today.year-96
                        and page.scheme==src.scheme==fact.scheme=='https'
                        and page.netloc==fact.netloc=='www.loc.gov'
                        and re.fullmatch(r'/item/\d{8}/',page.path) and page==fact
                        and src.netloc=='tile.loc.gov'
                        and src.path==f'/storage-services/service/mbrs/ntscrm/{match[1]}/{match[1]}.mp4'
                        and not any(x.query or x.fragment for x in (page,src,fact))
                        and media['license'].startswith('Public domain (') and 'silent motion picture; no soundtrack' in media['license']
                        and media['license_url']=='https://creativecommons.org/publicdomain/mark/1.0/'
                        and media.get('has_audio') is False and media.get('source_audio_exact_zero') is True
                        and media.get('curated_category') in ('culture','sports')
                        and 20<=media['duration_seconds']<=300
                        and ((media.get('bounded_source') is True and re.fullmatch(r'[a-z0-9]{20,45}',media['upstream_sha1']))
                         or (not media.get('bounded_source') and re.fullmatch(r'[a-f0-9]{64}',media['source_sha256'])))
                        and 20<=media['duration_seconds']<=1200 and 0<media['size_bytes']<=250_000_000)
        return bool(0<=age<=14 and 1890<=year<=today.year-96
                    and page.scheme==src.scheme==fact.scheme=='https' and page.netloc=='commons.wikimedia.org'
                    and page.path.startswith('/wiki/File:') and src.netloc=='upload.wikimedia.org'
                    and re.fullmatch(r'/wikipedia/commons/[0-9a-f]/[0-9a-f]{2}/[^/]+\.webm',src.path)
                    and u.unquote(page.path.removeprefix('/wiki/File:'))==u.unquote(src.path.rsplit('/',1)[-1])
                    and not any(x.query or x.fragment for x in (page,src,fact))
                    and fact.netloc=='www.loc.gov' and fact.path.startswith('/static/programs/national-film-preservation-board/')
                    and media['license'].startswith('Public domain (') and 'silent motion picture; no soundtrack' in media['license']
                    and media['license_url']=='https://creativecommons.org/publicdomain/mark/1.0/'
                    and media.get('has_audio') is False and ((media.get('bounded_source') is True and re.fullmatch(r'[a-z0-9]{20,45}',media['upstream_sha1']))
                         or (not media.get('bounded_source') and re.fullmatch(r'[a-f0-9]{64}',media['source_sha256'])))
                    and 20<=media['duration_seconds']<=1200 and 0<media['size_bytes']<=250_000_000)
    except (KeyError,ValueError,TypeError):
        return False


class ArchiveMirrorMetadata(HTMLParser):
    def __init__(self):
        super().__init__()
        self.anchors=[]
        self.text=[]
        self.anchor=None

    def handle_starttag(self,tag,attrs):
        if tag=='a':
            self.anchor=[dict(attrs),[]]

    def handle_endtag(self,tag):
        if tag=='a' and self.anchor:
            self.anchors.append((self.anchor[0], ' '.join(''.join(self.anchor[1]).split())))
            self.anchor=None

    def handle_data(self,data):
        self.text.append(data)
        if self.anchor:
            self.anchor[1].append(data)


def reverify_loc_publisher_mirror(media,api):
    # The exact existing LOC catalog record, previously verified against the
    # primary item JSON, already binds the high-resolution original URL, date,
    # registration and source hash. Reconfirm the institution's own released
    # Open Images item if the LOC metadata service is unavailable; this is
    # corroboration only, never a substitute media URL or a rights override.
    mirror=u.urlsplit(media.get('archive_mirror_url',''))
    profile=u.urlsplit(media.get('archive_mirror_profile',''))
    legacy=u.urlsplit(media.get('archive_mirror_legacy_item',''))
    if not (mirror.scheme=='https' and mirror.netloc=='euscreen.openimages.eu'
            and re.fullmatch(r'/media/\d+/[A-Za-z0-9_-]+',mirror.path) and not mirror.query and not mirror.fragment
            and profile==u.urlsplit('https://www.openbeelden.nl/users/loc')
            and legacy.scheme in ('http','https') and legacy.netloc=='memory.loc.gov'
            and legacy.path=='/cgi-bin/query/r' and re.fullmatch(r'ammem/varstg:@field\(NUMBER\(\d+\)\)',legacy.query)
            and not legacy.fragment and media.get('archive_mirror_publication','').endswith(' '+media['recorded_on'])):
        return False
    raw,final,_=api.http(media['archive_mirror_url'],limit=1_000_000,retries=0)
    if final!=media['archive_mirror_url']:
        return False
    parser=ArchiveMirrorMetadata()
    parser.feed(raw.decode(errors='replace'))
    text=' '.join(' '.join(parser.text).split())
    # Require actual HTML link elements, not keyword matches or a quoted page.
    license_ok=any(a.get('href')==media['license_url'] and 'license' in a.get('rel','').split() and label=='Public Domain Mark'
                   for a,label in parser.anchors)
    uploader_ok=any(a.get('href')==media['archive_mirror_profile'] and label=='Library of Congress'
                    for a,label in parser.anchors)
    legacy_ok=any(u.unquote(a.get('href',''))==media['archive_mirror_legacy_item']
                  and a.get('title')==media['archive_title'] for a,_ in parser.anchors)
    return bool(license_ok and uploader_ok and legacy_ok and media['archive_title'] in text
                and media['archive_mirror_publication'] in text and media['archive_mirror_collection'] in text
                and media['archive_mirror_creator'] in text)


def reverify_commons_film(media,api,route=None):
    if not verified_commons_film(media):
        return False
    if media['provider']==LOC_SILENT_FILM_PROVIDER:
        try:
            response=api.json_http(media['attribution_url']+'?fo=json',retries=0)
        except (api.Wait,api.Hold,json.JSONDecodeError) as error:
            # Do not substitute a mirror for a removed/restricted/conflicting
            # primary item. Only transport/service errors justify the fallback.
            if not (isinstance(error,(api.Wait,json.JSONDecodeError)) or re.match(r'Service HTTP (?:403|429|5[0-9][0-9])\b|Source DNS unavailable',str(error))):
                raise
            if route is not None:
                route['verification_path']='institution-published alternate catalog'
            return reverify_loc_publisher_mirror(media,api)
        if route is not None:
            route['verification_path']='primary LOC catalog'
        item=response.get('item',{})
        if (item.get('access_restricted') is not False or item.get('title')!=media['archive_title']
                or str(item.get('date'))!=media['recorded_on']
                or 'Silent films' not in item.get('genre',[]) or 'Nonfiction films' not in item.get('genre',[])
                or 'https://hdl.loc.gov/loc.mbrsmi/'+media['parent_source'] not in item.get('digital_id',[])
                or not any('Copyright:' in n and media['copyright_registration'] in n for n in item.get('notes',[]))
                or not any('United States' in s and media['recorded_on'] in s for s in item.get('created_published',[]))):
            return False
        return any(r.get('download_restricted') is False and any(
                       f.get('url')==media['source_url'] and f.get('mimetype')=='video/mp4' and f.get('size')==media['size_bytes']
                       for group in r.get('files',[]) for f in (group if isinstance(group,list) else [group]) if isinstance(f,dict))
                   for r in response.get('resources',[]))
    raw,final,_=api.http(media['attribution_url'],limit=1_000_000,retries=0)
    page=html.unescape(raw.decode(errors='replace'))
    return (u.unquote(final)==u.unquote(media['attribution_url'])
            and u.unquote(media['source_url']) in u.unquote(page)
            and media['parent_source'].replace(' ','_') in u.unquote(page)
            and 'PD-US-expired' in page and 'public domain' in page.lower()
            and media['recorded_on'] in page)


def verified_dvids_candidates(api, *, excluded_urls=(), diagnostics=None, recent_only=False):
    def note(media,result,route=None):
        if diagnostics is not None:
            diagnostics.append({'provider':media.get('provider','unknown'),'title':media.get('title','')[:140],'result':result,**(route or {})})
    records = [m for m in dvids_catalog() if isinstance(m,dict) and not m.get('editorial_veto') and m.get('source_url') not in excluded_urls]
    if recent_only:
        for media in records:
            if not fresh_source(media):
                note(media,'stale or undated original footage')
        records = sorted((m for m in records if fresh_source(m)),key=source_priority)
    for media in records[:12]:
        try:
            if verified_commons_film(media):
                route={}
                ok=reverify_commons_film(media,api,route=route)
                note(media,'verified' if ok else 'provenance mismatch',route)
                if ok:
                    yield dict(media)
                continue
            if verified_editorial_exchange(media):
                ok=reverify_editorial_exchange(media,api)
                note(media,'verified' if ok else 'provenance mismatch')
                if ok:
                    yield dict(media)
                continue
            if not verified_dvids_source(media):
                note(media,'metadata ineligible')
                continue
            raw, final, _ = api.http(media['embed_url'], limit=500_000, retries=0)
            if final != media['embed_url']:
                note(media,'unexpected embed redirect')
                continue
            # The publicly accessible official embed must attest the precise
            # media URL; never use download-only or authentication endpoints.
            links = {html.unescape(x) for x in re.findall(r"https://[^\s\"'<>]+\.mp4", raw.decode(errors='replace'))}
            if media['source_url'] not in links:
                note(media,'exact source URL absent from embed')
                continue
            note(media,'verified')
            yield dict(media)
        except (api.Hold, api.Wait, ValueError, TypeError, OSError) as error:
            status=re.match(r'Service HTTP [0-9]{3}',str(error))
            note(media,type(error).__name__+(f': {status[0]}' if status else ''))
            continue


def commons(query, api):
    params = u.urlencode({'action':'query','generator':'search','gsrsearch':'filetype:video '+query,
        'gsrnamespace':6,'gsrlimit':12,'prop':'imageinfo','iilimit':1,
        'iiprop':'url|mime|size|extmetadata','format':'json','formatversion':2})
    data = api.json_http('https://commons.wikimedia.org/w/api.php?'+params, retries=0)
    for page in data.get('query',{}).get('pages',[]):
        info = next(iter(page.get('imageinfo',[])),{})
        meta = info.get('extmetadata',{})
        get = lambda k: html.unescape(re.sub(r'<[^>]*>','',meta.get(k,{}).get('value','')))
        title = page.get('title','')
        if not relevant(query, title+' '+get('ImageDescription')):
            continue
        license_url, license_name = get('LicenseUrl'), get('LicenseShortName')
        url = info.get('url','')
        if (u.urlsplit(url).hostname != 'upload.wikimedia.org' or not info.get('mime','').startswith('video/')
                or not 0 < info.get('size',0) <= 60_000_000
                or not (permitted_license(license_url) or permitted_license(license_name))):
            continue
        yield {'provider':'Wikimedia Commons','source_url':url,'title':title,
               'attribution_url':info.get('descriptionurl',''),'creator':get('Artist'),
               'license':license_name,'license_url':license_url}


def media_seconds(value):
    """Provider duration metadata can be decimal seconds or HH:MM:SS."""
    try:
        parts = str(value).split(':')
        if len(parts) > 3:
            return None
        total = 0.0
        for part in parts:
            total = total * 60 + float(part)
        return total if 0 < total < float('inf') else None
    except (TypeError, ValueError):
        return None


def archive(query, api, *, recent_only=False):
    safe = ' '.join(re.findall(r'[a-zA-Z0-9]+',query))[:100]
    if not safe:
        return
    # Search the licensed subset before the result cap. Unfiltered Archive
    # search routinely returned TV recordings with no reuse metadata, hiding
    # eligible sources beyond page one. Still verify the actual item license.
    paths = [f'licenses/by/{version}.0/' for version in range(1, 5)] + ['publicdomain/zero/1.0/', 'publicdomain/mark/1.0/']
    license_terms = ' OR '.join(f'"{scheme}://creativecommons.org/{path}"'
                               for scheme in ('http', 'https') for path in paths)
    search = ('mediatype:movies AND (' + ' AND '.join('(title:'+x+' OR description:'+x+')'
              for x in safe.split()[:8]) + ') AND licenseurl:(' + license_terms + ')')
    if recent_only:
        today = datetime.now(timezone.utc).date()
        search += f' AND date:[{today-timedelta(days=MAX_CONTENT_AGE_DAYS)} TO {today}]'
    params = u.urlencode([('q',search),
        ('fl[]','identifier'),('fl[]','title'),('fl[]','description'),('fl[]','licenseurl'),('fl[]','language'),('fl[]','date'),('rows','24'),('output','json')]
        + ([('sort[]','date desc')] if recent_only else []))
    data = api.json_http('https://archive.org/advancedsearch.php?'+params,retries=0)
    # Yield distinct source items first, not an entire reel's alternate encodes.
    # The discovery cache is bounded to eight records; a single archive item
    # otherwise hides every other result.
    alternates = []
    for doc in sorted(data.get('response',{}).get('docs',[]),
                      key=lambda d: (language_state(d.get('language')) != 'english', not permitted_license(d.get('licenseurl'))))[:12]:
        ident = doc.get('identifier','')
        if archive_unverified_copy(doc.get('title'), 'https://archive.org/details/'+str(ident)):
            continue
        if not re.fullmatch(r'[A-Za-z0-9_.-]+',ident) or not relevant(query,str(doc.get('title',''))+' '+str(doc.get('description',''))):
            continue
        if language_state(doc.get('language')) == 'other':
            continue
        if doc.get('licenseurl') and not permitted_license(doc['licenseurl']):
            continue
        try:
            item = api.json_http('https://archive.org/metadata/'+u.quote(ident,safe=''),retries=0)
        except (api.Hold, api.Wait, ValueError, TypeError):
            continue
        meta = item.get('metadata',{})
        original_date = meta.get('date')
        if recent_only and not fresh_source({'provider':'Internet Archive','title':meta.get('title'),'source_content_date':original_date,'source_date_basis':'original_item_date'}):
            continue
        if archive_unverified_copy(meta.get('title'), 'https://archive.org/details/'+ident):
            continue
        # altCensored is a third-party mirror of removed YouTube content;
        # an archive item license alone does not establish the uploader's rights.
        collections = meta.get('collection') or []
        if isinstance(collections, str):
            collections = [collections]
        if 'altcensored' in {str(c).lower() for c in collections}:
            continue
        language = meta.get('language') or doc.get('language')
        if language_state(language) == 'other':
            continue
        if not relevant(query, str(meta.get('title') or doc.get('title') or '') + ' ' +
                        str(meta.get('description') or doc.get('description') or '')):
            continue
        license_url = meta.get('licenseurl','')
        if not isinstance(license_url,str) or not permitted_license(license_url):
            continue
        if '/publicdomain/mark/' in license_url.lower() and not archive_mark_supported(meta.get('creator'), meta.get('description')):
            continue
        # Use a stable opaque publisher grouping even when an archive
        # uploader changes the visible creator name across similar uploads.
        uploader = meta.get('uploader')
        group = ('archive:' + hashlib.sha256(uploader.strip().lower().encode()).hexdigest()[:24]
                 if isinstance(uploader, str) and uploader.strip() else None)
        def audio_state(f):
            codec = str(f.get('audio_codec') or '').strip().lower()
            return False if codec in ('none', 'no audio', 'silent') else True if codec else None
        item_files = []
        for f in sorted(item.get('files', []), key=lambda f: (
                0 if audio_state(f) is True else 1 if audio_state(f) is None else 2,
                'sample' in str(f.get('name', '')).lower(),
                'thumbnail' in str(f.get('name', '')).lower(),
                f.get('source') != 'original')):
            name = f.get('name','')
            if not isinstance(name,str) or not name.lower().endswith(('.mp4','.webm')) or f.get('private') == 'true':
                continue
            try:
                size = int(f.get('size',0))
            except (TypeError,ValueError):
                continue
            if not 0 < size <= 60_000_000:
                continue
            item_files.append({'provider':'Internet Archive','source_url':'https://archive.org/download/'+u.quote(ident,safe='')+'/'+u.quote(name,safe=''),
                   'title':str(meta.get('title',ident)),
                   'description':str(meta.get('description') or doc.get('description') or ''), 'attribution_url':'https://archive.org/details/'+u.quote(ident,safe=''),
                   'creator':str(meta.get('creator','')),'license':license_url,'license_url':license_url,
                   'duration_seconds': media_seconds(f.get('length') or f.get('duration') or meta.get('runtime')),
                   'language': language,
                   'has_audio': audio_state(f), 'source_group': group,
                   'source_content_date':original_date,'source_date_basis':'original_item_date'})
        if item_files:
            yield item_files[0]
            # Keep one audio-confirmed alternative after distinct items.
            alternate = next((f for f in item_files[1:] if f['has_audio'] is True), None)
            if alternate:
                alternates.append(alternate)
    yield from alternates


def nasa(query, api, *, recent_only=False):
    params = u.urlencode({'q':query,'media_type':'video','page_size':12})
    data = api.json_http('https://images-api.nasa.gov/search?'+params,retries=0)
    for item in data.get('collection',{}).get('items',[])[:8]:
        meta = next(iter(item.get('data',[])),{})
        title = meta.get('title','')
        description = meta.get('description','')
        if recent_only and not fresh_source({'provider':'NASA','title':title,'source_content_date':meta.get('date_created'),'source_date_basis':'date_created'}):
            continue
        # NASA hosts third-party material too: keep potentially restricted items out.
        if not relevant(query,title+' '+description):
            continue
        if re.search(r'copyright|third.party|all rights reserved|used by permission|courtesy of|music by',description,re.I):
            continue
        if meta.get('photographer') or meta.get('secondary_creator'):
            continue
        if meta.get('center') not in ('GSFC','JSC','KSC','MSFC','LaRC','ARC','GRC','AFRC','SSC','HQ'):
            continue
        # NASA material is not automatically reusable for every purpose. Only
        # explicitly public-domain items qualify for unattended draft ingestion.
        if not re.search(r'public domain|not copyrighted',description,re.I):
            continue
        ident = meta.get('nasa_id','')
        if not re.fullmatch(r'[A-Za-z0-9_.-]+',ident):
            continue
        assets = api.json_http('https://images-api.nasa.gov/asset/'+u.quote(ident,safe=''),retries=0)
        urls = [x.get('href','') for x in assets.get('collection',{}).get('items',[])]
        urls = [x for x in urls if u.urlsplit(x).scheme=='https' and u.urlsplit(x).hostname in ('images-assets.nasa.gov','images.nasa.gov') and x.lower().endswith('.mp4')]
        urls.sort(key=lambda x: (not any(k in x.lower() for k in ('~small','~medium','~mobile')),x))
        if urls:
            yield {'provider':'NASA','source_url':urls[0],'title':title,
                   'description':description, 'attribution_url':'https://images.nasa.gov/details/'+u.quote(ident,safe=''),
                   'creator':'NASA '+meta['center'],'license':'Public domain (item description)',
                   'license_url':'https://www.nasa.gov/nasa-brand-center/images-and-media/',
                   'source_content_date':meta.get('date_created'),'source_date_basis':'date_created'}


def gov_library(query, api):
    # Library of Congress moving-image catalog. Restrict automatic use to
    # records explicitly marked public domain or no known restrictions.
    params = u.urlencode({'q':query,'fo':'json','c':10})
    data = api.json_http('https://www.loc.gov/film-and-videos/?'+params,retries=0)
    for item in data.get('results',[])[:6]:
        title = str(item.get('title',''))
        description = ' '.join(map(str,item.get('description',[]) or []))
        if not relevant(query,title+' '+description):
            continue
        url = item.get('id') or item.get('url','')
        if u.urlsplit(url).hostname != 'www.loc.gov':
            continue
        detail = api.json_http(url.rstrip('/')+'/?fo=json',retries=0)
        record = detail.get('item',{})
        rights = str(record.get('rights_advisory',''))+' '+str(record.get('rights',''))
        if not re.search(r'public domain|no known (copyright )?restrictions',rights,re.I):
            continue
        if re.search(r'may be restricted|permission required|copyright protected',rights,re.I):
            continue
        for resource in detail.get('resources',[]):
            for group in resource.get('files',[]):
                for f in group if isinstance(group,list) else [group]:
                    if not isinstance(f,dict):
                        continue
                    media = f.get('url','')
                    host = u.urlsplit(media).hostname or ''
                    if u.urlsplit(media).scheme!='https' or not (host=='loc.gov' or host.endswith('.loc.gov')) or not media.lower().endswith('.mp4'):
                        continue
                    yield {'provider':'Library of Congress','source_url':media,'title':title,
                           'description':description, 'attribution_url':url,'creator':str(record.get('contributors','')),
                           'license':rights[:500],'license_url':url,'source_content_date':record.get('date'),'source_date_basis':'recorded_date'}
                    break


def pixabay_video(query, api):
    """Optional free video API; candidates still require original audio and review."""
    import os
    key = os.getenv('PIXABAY_API_KEY', '').strip()
    if not key:
        return
    params = u.urlencode({'key': key, 'q': query, 'per_page': 10, 'safesearch': 'true'})
    data = api.json_http('https://pixabay.com/api/videos/?'+params, retries=0)
    for item in data.get('hits', []):
        if not relevant(query, str(item.get('tags', ''))):
            continue
        video = item.get('videos', {}).get('medium', {})
        url = video.get('url', '')
        host = u.urlsplit(url).hostname or ''
        if not (u.urlsplit(url).scheme == 'https' and (host == 'pixabay.com' or host.endswith('.pixabay.com'))):
            continue
        if not 0 < video.get('size', 0) <= 60_000_000:
            continue
        yield {'provider': 'Pixabay', 'source_url': url, 'title': item.get('tags', query),
               'attribution_url': item.get('pageURL', ''), 'creator': item.get('user', ''),
               'license': 'Pixabay Content License', 'license_url': 'https://pixabay.com/service/license-summary/'}


def peertube(query, api, *, recent_only=False):
    """Federated video search; only public, explicitly reusable downloadable files."""
    filters={'search': query, 'count': 24, 'nsfw':'false'}
    if recent_only:
        # SepiaSearch supports PeerTube's publication filters. Search the new
        # material BEFORE the top-24 cap, rather than rejecting a page of old
        # uploads. Original publication date is independently rechecked below.
        since=(datetime.now(timezone.utc)-timedelta(days=MAX_CONTENT_AGE_DAYS)).isoformat().replace('+00:00','Z')
        filters.update(startDate=since, originallyPublishedStartDate=since, licenceOneOf=1, sort='-match')
    params=u.urlencode(filters)
    data = api.json_http('https://sepiasearch.org/api/v1/search/videos?' + params, retries=0)
    items=data.get('data', [])
    if recent_only:
        items=[item for item in items if isinstance(item,dict) and not
               known_soundtrack_or_repost(item.get('name'),item.get('description'))]
        def result_rank(item):
            return source_priority({'provider':'PeerTube','title':item.get('name'),
                'description':item.get('description'),'language':item.get('language'),
                'duration_seconds':item.get('duration'),'source_content_date':item.get('originallyPublishedAt'),
                'source_date_basis':'originally_published'})
        items=sorted(items,key=result_rank)
    else:
        items=sorted(items,key=lambda x:language_state(x.get('language'))!='english')
    for item in items[:14]:
        url = item.get('url', '')
        p = u.urlsplit(url)
        uuid = item.get('uuid', '')
        if (p.scheme != 'https' or not p.hostname or p.username or p.password
                or not re.fullmatch(r'[0-9a-fA-F-]{36}', str(uuid))
                or item.get('isLive') or item.get('nsfw') or language_state(item.get('language')) == 'other'
                or not 20 <= (item.get('duration') or 0) <= 1200):
            continue
        try:
            detail = api.json_http('https://' + p.netloc + '/api/v1/videos/' + uuid, retries=0)
        except (api.Hold, api.Wait, ValueError, TypeError):
            continue
        language = detail.get('language') or item.get('language')
        title = detail.get('name') or item.get('name') or ''
        description = detail.get('description') or item.get('description') or ''
        original_date = detail.get('originallyPublishedAt')
        if recent_only and (known_soundtrack_or_repost(title, description) or not fresh_source({'provider':'PeerTube','title':title,'source_content_date':original_date,'source_date_basis':'originally_published'})):
            continue
        if (language_state(language) == 'other' or unknown_language_risk(title, description, language)
                or archive_unverified_copy(title, url)):
            continue
        licence = detail.get('licence') or {}
        licence_id = licence.get('id')
        # PeerTube's CC BY identifier; no ND/NC or unknown licences.
        if licence_id != 1 or detail.get('downloadEnabled') is not True:
            continue
        files = list(detail.get('files') or [])
        for playlist in detail.get('streamingPlaylists') or []:
            files.extend(playlist.get('files') or [])
        valid = []
        for f in files:
            src = f.get('fileUrl') or f.get('fileDownloadUrl') or ''
            if f.get('hasAudio') is False or f.get('hasVideo') is False:
                continue
            if (u.urlsplit(src).scheme == 'https' and src.lower().split('?')[0].endswith('.mp4')
                    and 0 < (f.get('size') or 0) <= 60_000_000):
                valid.append({**f, 'fileUrl': src})
        if not valid:
            continue
        f = max(valid, key=lambda x: x.get('size', 0))
        license_url = 'https://creativecommons.org/licenses/by/4.0/'
        yield {'provider': 'PeerTube', 'source_url': f['fileUrl'],
               'title': str(detail.get('name') or item.get('name') or ''),
               'description': str(detail.get('description') or item.get('description') or ''),
               'attribution_url': url, 'creator': str((detail.get('account') or {}).get('displayName', '')),
               'license': license_url, 'license_url': license_url,
               'duration_seconds': item.get('duration'), 'has_audio': f.get('hasAudio'), 'language': language,
               'source_content_date':original_date,'source_date_basis':'originally_published'}


def discover(query, api, *, providers=None, deadline=None, diagnostics=None, recent_only=False):
    # Official sports footage inventory is separate from generic search candidates.
    # It cannot spend a render attempt or bypass a reviewed catalog recipe.
    if recent_only and diagnostics is not None and 'dvids_sports' not in diagnostics:
        import dvids_sports
        if dvids_sports.SPORT.search(str(query)) or re.search(r'\b(?:athlete|sports|postgame|coach)\b',str(query),re.I):
            diagnostics['dvids_sports'] = dvids_sports.scan(api, deadline=deadline)
    # Cache successful searches and empty results to avoid repeated free requests.
    for provider in providers if providers is not None else (peertube, archive, pixabay_video, nasa, gov_library):
        if deadline is not None and time.monotonic() >= deadline:
            break
        # Invalidate only the archive results affected by the diversity fix.
        cache_version = (('public-media-recent-v2' if provider.__name__=='peertube' else 'public-media-recent-v1') if recent_only else ('public-media-v13' if provider.__name__ == 'archive' else 'public-media-v7'))
        cache = api.WORK / cache_version / (hashlib.sha256((provider.__name__+'|'+query).encode()).hexdigest()+'.json')
        report = (diagnostics.setdefault(provider.__name__, {'calls': 0, 'cached': 0, 'errors': 0, 'empty': 0, 'records': 0})
                  if diagnostics is not None else None)
        old = api.load(cache,{})
        # Current-event searches must not reuse yesterday's unsuitable positive
        # results for a full day. Keep the free-provider cache and short empty
        # cache, but rescan positive recent metadata every 30 minutes.
        positive_ttl = 1800 if recent_only else 86400
        if old and time.time()-old.get('time',0)<(positive_ttl if old.get('items') else 900):
            if report is not None:
                report['cached'] += 1
                report['empty'] += int(not old.get('items'))
                report['records'] += len(old.get('items', []))
            yield from old.get('items',[])
            continue
        if report is not None:
            if report.get('consecutive_service_failures', 0) >= 2:
                report['circuit_skipped'] = report.get('circuit_skipped', 0) + 1
                continue
            report['calls'] += 1
        try:
            items = list(islice(provider(query, api, recent_only=True) if recent_only and provider in (archive, peertube, nasa) else provider(query, api), 8))
        except (api.Hold,api.Wait,ValueError,TypeError) as exc:
            if report is not None:
                report['errors'] += 1
                # Do not persist remote error URLs, credentials or response bodies.
                report['last_error_type'] = type(exc).__name__
                # A repeatedly unavailable service should not consume the entire
                # discovery window. No error details are persisted. The next run
                # probes afresh, and cached successful queries remain usable.
                if isinstance(exc, api.Wait) or re.match(r'Service HTTP (?:403|429|5\d\d)\b', str(exc)):
                    report['consecutive_service_failures'] = report.get('consecutive_service_failures', 0) + 1
                else:
                    report['consecutive_service_failures'] = 0
            continue
        if report is not None:
            report['consecutive_service_failures'] = 0
            report['empty'] += int(not items)
            report['records'] += len(items)
        api.atomic_json(cache,{'time':time.time(),'items':items})
        yield from items


def select(scene, entry, folder, budget, api):
    used = entry.setdefault('_used_stock',[])
    checked = set()
    for query in api.stock_queries(scene)[:2]:
        shortlist = []
        for media in discover(query,api):
            url = media['source_url']
            key = 'public:'+hashlib.sha256(url.encode()).hexdigest()[:20]
            if key in used or key in checked:
                continue
            checked.add(key)
            path = folder / (key.replace(':','-')+'.mp4')
            thumb = path.with_suffix('.jpg')
            try:
                if not path.is_file():
                    raw,_,kind = api.http(url,limit=60_000_000,retries=0)
                    if not (kind.startswith('video/') or 'octet-stream' in kind):
                        continue
                    path.write_bytes(raw)
                seconds = api.duration(path)
                if seconds+.05 < scene.get('_required_seconds',0):
                    continue
                api.run(['ffmpeg','-v','error','-y','-ss',str(min(1,seconds/2)),'-i',str(path),'-frames:v','1','-vf','scale=480:-2',str(thumb)])
            except (api.Hold,api.Wait):
                continue
            shortlist.append((path,thumb,key,media))
            if len(shortlist)>=4:
                break
        if shortlist:
            verdicts = api.review_stock_frames(scene,entry,folder,budget,[x[1] for x in shortlist])
            for (path,_,key,media),match in zip(shortlist,verdicts):
                if match.get('matches') is True:
                    used.append(key)
                    return path,{**media,'id':key,'illustrative':True,'match_check':match,'sha256':api.digest(path)}
    return None


SOCIAL_DOMAINS = ('instagram.com','tiktok.com','x.com','twitter.com','facebook.com','fb.watch')


def social_host(host):
    return any(host == domain or host.endswith('.'+domain) for domain in SOCIAL_DOMAINS)


def media_links(page_url, raw):
    """Find public publisher embeds and social links, without downloading them."""
    class Links(HTMLParser):
        def __init__(self):
            super().__init__()
            self.items = []
        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag in ('video','source','iframe','a'):
                value = attrs.get('src') or attrs.get('href')
            elif tag == 'meta' and attrs.get('property','') in ('og:video','og:video:url','og:video:secure_url','og:video:iframe'):
                value = attrs.get('content')
            else:
                return
            if not value:
                return
            url = u.urljoin(page_url,value)
            p = u.urlsplit(url)
            if p.scheme != 'https' or not p.hostname or p.username or p.password:
                return
            if social_host(p.hostname):
                # Skip account/profile, login, sharing and generic navigation links.
                if not (re.search(r'/(?:p|reel|reels|video|videos|status|watch|share/v)/[^/]+',p.path)
                        or (p.path == '/watch/' and 'v=' in p.query)
                        or p.hostname == 'fb.watch'):
                    return
                kind = 'Social media'
            elif tag in ('video','source') or (tag == 'meta' and p.path.lower().endswith(('.mp4','.webm'))):
                kind = 'Publisher video'
            elif tag == 'iframe' or tag == 'meta':
                kind = 'Publisher embed'
            else:
                return
            # Do not persist signed CDN links or tracking query parameters.
            query = p.query if p.hostname in ('www.facebook.com','facebook.com') and p.path == '/watch/' else ''
            clean = u.urlunsplit((p.scheme,p.netloc,p.path,query,''))
            if clean not in [x['source_url'] for x in self.items]:
                self.items.append({'source_url':clean,'provider':kind})
    parser = Links()
    parser.feed(raw)
    return parser.items[:12]


def publisher_leads(topics, api):
    """Research-only leads from accessible news pages and their video embeds."""
    seen = set()
    pages = 0
    for topic in topics:
        for url in (topic.get('source_urls') or [])[:2]:
            if pages >= 8:
                return
            if not isinstance(url,str) or url in seen:
                continue
            seen.add(url)
            pages += 1
            try:
                raw,final,kind = api.http(api.publisher_url(url),limit=3_000_000,retries=0)
                if 'html' not in kind:
                    continue
                links = media_links(final,raw.decode('utf-8',errors='replace'))
            except (api.Hold,api.Wait,ValueError,TypeError):
                continue
            for media in links:
                if media['source_url'] in seen:
                    continue
                seen.add(media['source_url'])
                yield {'title':'Media lead: '+topic['title'], 'category':'clipper',
                       'content_type':'clipper','discovery_only':True,
                       'discovered_at':api.now(),
                       'media':{**media,'attribution_url':final,'license':'unverified',
                                'rights_note':'Publisher or social link; verify permission and access before production'}}

