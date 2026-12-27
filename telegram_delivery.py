"""Deliver hash-verified draft MP4s to the explicitly configured Telegram chat."""
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid
import worker as w
import soundtrack

# Telegram counts UTF-16 units for message/caption limits. Reserve room for hashtags.
def text_units(text):
    return len(text.encode('utf-16-le')) // 2


def fit_text(text, limit):
    if text_units(text) <= limit:
        return text
    while text_units(text) > limit - 1:
        text = text[:-1]
    return text.rstrip() + '…'


def topic_hashtags(title, description=''):
    # Free, deterministic and grounded in the actual story, never a paid model call.
    keywords = (title + ' ' + description).lower()
    categories = [
        (r'\b(brain|neurology|cognitive)\b', 'BrainHealth'),
        (r'\b(dna|genetic|genetics|mitochondrial|inheritance)\b', 'Genetics'),
        (r'\b(science|research|researchers|scientists|protein|lipid|dna)\b', 'Science'),
        (r'\b(meta|facebook|instagram|whatsapp|technology|outage|software)\b', 'TechNews'),
        (r'\b(film|movie|cinema|director|actor)\b', 'Film'),
        (r'\b(writer|writing|novel|author|literature|poems)\b', 'Writing'),
        (r'\b(sports|football|basketball|soccer|athlete)\b', 'Sports'),
        (r'\b(president|government|election|politics|congress)\b', 'News'),
        (r'\b(music|musician|song|singer|concert)\b', 'Music'),
        (r'\b(podcast|interview|comedian|comedy)\b', 'Interview'),
    ]
    tags = [tag for pattern, tag in categories if re.search(pattern, keywords)]
    stop = set('about after before being could first from goes going have how into just like more most new original over part says short shows some than that their them then there these they this through today under very watch what when where which while will with would your unlock unlocking solving mystery video clip highlight interview explained explainer dark'.split())
    for word in re.findall(r'[^\W_]+', title, re.UNICODE):
        if len(word) >= 3 and word.lower() not in stop and not word.isdecimal():
            if word.lower() not in {tag.lower() for tag in tags}:
                tags.append(word[:28])
        if len(tags) >= 5:
            break
    return ' '.join('#' + tag for tag in (tags[:5] + ['ZENTRPulse']))


def post_caption(review, caption_path):
    plan = review.get('plan') or {}
    raw = caption_path.read_text(encoding='utf-8').strip() if caption_path.is_file() else ''
    # Generated draft artifacts are the authoritative source for credit lines.
    # Keep their provenance intact, but omit internal review reminders from copy-ready text.
    raw = raw.replace('Verify creator permission and any third-party music before publishing.', '').strip()
    title = str(plan.get('title') or (raw.splitlines()[0] if raw else '') or 'ZENTR Pulse video').strip()
    description = str(plan.get('description') or '').strip()
    attribution = review.get('attribution') or {}
    if not raw:
        raw = '\n\n'.join(x for x in (title, description) if x)
        if attribution:
            credit = '\n'.join(x for x in (
                'Credit: ' + str(attribution.get('creator') or 'Original creator'),
                'Original video: ' + str(attribution.get('url') or ''),
                'License: ' + str(attribution.get('license_url') or attribution.get('license') or ''),
                str(attribution.get('modifications') or '')) if x)
            raw += '\n\n' + credit
    # For a clip with no scripted description, use a brief, complete transcript
    # excerpt if available rather than inventing context or an emotional reaction.
    if review.get('content_type') == 'clipper' and not description:
        transcript = ' '.join(str(item.get('word', '')).strip()
                              for item in review.get('transcript_words', []) if isinstance(item, dict))
        for sentence in re.findall(r'[^.!?]+[.!?]', transcript):
            sentence = sentence.strip()
            if 6 <= len(sentence.split()) <= 22 and sentence[:1].isupper():
                description = 'From the clip: “' + sentence + '”'
                raw = raw.replace(title, title + '\n\n' + description, 1)
                break
    body = title + ('\n\n' + description if description and description != title else '')
    tags = topic_hashtags(title, description)
    full = raw + '\n\n' + tags
    if text_units(full) <= 1024:
        return full, []
    # The attached video caption stays short; the complete copy-ready post,
    # including source and license attribution, is sent as a reply.
    notice = '\n\nFull copy-ready caption in reply.'
    short = fit_text(body, 1024 - text_units('\n\n' + tags + notice)) + '\n\n' + tags + notice
    chunks = []
    current = ''
    for line in full.splitlines(keepends=True):
        if text_units(line) > 3900:
            # Unusually large lines: retain every character over multiple messages.
            while text_units(line) > 3900:
                piece = line[:3900]
                while text_units(piece) > 3900:
                    piece = piece[:-1]
                if current:
                    chunks.append(current.rstrip())
                    current = ''
                chunks.append(piece)
                line = line[len(piece):]
        if text_units(current + line) > 3900:
            chunks.append(current.rstrip())
            current = ''
        current += line
    if current.strip():
        chunks.append(current.rstrip())
    return short, chunks


def send_caption_reply(token, chat, message_id, text):
    request = urllib.request.Request('https://api.telegram.org/bot' + token + '/sendMessage',
        data=json.dumps({'chat_id': chat, 'text': text,
                         'reply_parameters': {'message_id': message_id},
                         'link_preview_options': {'is_disabled': True}}).encode(),
        headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read(2_000_000))
    except urllib.error.HTTPError as exc:
        if exc.code >= 500:
            raise w.Hold('Telegram caption delivery unconfirmed; inspect chat before retrying') from None
        return {'ok': False, 'error_code': exc.code}
    except (OSError, ValueError):
        raise w.Hold('Telegram caption delivery unconfirmed; inspect chat before retrying') from None


def deliver_caption_replies(token, chat, record, state, problems):
    # Persist before each request. Never resend an uncertain reply or video.
    for item in record.get('caption_replies', []):
        if item.get('status') == 'DELIVERED':
            continue
        if item.get('status') == 'UNCONFIRMED':
            problems.append('Prior Telegram caption delivery unconfirmed; inspect chat before retrying')
            return
        item['status'] = 'UNCONFIRMED'
        w.atomic_json(w.STATE / 'queue.json', state)
        try:
            result = send_caption_reply(token, chat, record['message_id'], item['text'])
        except w.Hold as exc:
            problems.append(str(exc))
            return
        if result.get('ok') is not True:
            item['status'] = 'PENDING'
            w.atomic_json(w.STATE / 'queue.json', state)
            problems.append('Telegram rejected caption reply; HTTP ' + str(result.get('error_code', 'unknown')))
            return
        if not result.get('result', {}).get('message_id'):
            problems.append('Telegram response did not confirm caption reply')
            return
        item.update(status='DELIVERED', message_id=result['result']['message_id'])
        w.atomic_json(w.STATE / 'queue.json', state)


def upload(token, chat, video, caption):
    boundary = 'Pulse' + uuid.uuid4().hex
    chunks = []
    for key, value in {'chat_id': chat, 'caption': fit_text(caption, 1024), 'supports_streaming': 'true', 'width': '1080', 'height': '1920'}.items():
        chunks.append(('--'+boundary+'\r\nContent-Disposition: form-data; name="'+key+
                       '"\r\n\r\n'+value+'\r\n').encode())
    chunks.append(('--'+boundary+'\r\nContent-Disposition: form-data; name="video"; filename="ZENTR_Pulse.mp4"'
                   '\r\nContent-Type: video/mp4\r\n\r\n').encode())
    chunks += [video.read_bytes(), ('\r\n--'+boundary+'--\r\n').encode()]
    request = urllib.request.Request('https://api.telegram.org/bot'+token+'/sendVideo',
        data=b''.join(chunks), headers={'Content-Type': 'multipart/form-data; boundary='+boundary})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                return json.loads(response.read(2_000_000))
        except urllib.error.HTTPError as exc:
            with exc:
                if exc.code >= 500:
                    raise w.Hold('Telegram delivery unconfirmed; inspect chat before retrying') from None
                if exc.code != 429 or attempt == 2:
                    return {'ok': False, 'error_code': exc.code}
                try:
                    delay = json.loads(exc.read(65_536))['parameters']['retry_after']
                except (KeyError, TypeError, ValueError):
                    return {'ok': False, 'error_code': 429}
            if type(delay) is not int or not 1 <= delay <= 20:
                return {'ok': False, 'error_code': 429}
            time.sleep(delay)
        except (OSError, ValueError):
            raise w.Hold('Telegram delivery unconfirmed; inspect chat before retrying') from None

def deliver(state):
    token, chat = os.getenv('TELEGRAM_BOT_TOKEN', '').strip(), os.getenv('TELEGRAM_CHAT_ID', '').strip()
    missing = [name for name, value in [('TELEGRAM_BOT_TOKEN', token), ('TELEGRAM_CHAT_ID', chat)] if not value]
    if missing:
        raise w.Hold('Telegram configuration missing: '+', '.join(missing))
    sent = 0
    problems = []
    ledger = state.setdefault('telegram_deliveries', {})
    destination = hashlib.sha256((token.split(':')[0] + '|' + chat).encode()).hexdigest()
    for record in ledger.values():
        if record.get('status') == 'DELIVERED' and record.get('caption_destination') == destination:
            deliver_caption_replies(token, chat, record, state, problems)
    for review_path in sorted(w.OUTPUT.glob('*/review.json')):
        review = w.load(review_path, {})
        video = review_path.parent / 'video.mp4'
        if review.get('status') != 'REVIEW_REQUIRED' or not video.is_file():
            continue
        sha = w.digest(video)
        if review.get('video_sha256') != sha:
            raise w.Hold('Telegram draft hash does not match review')
        if video.stat().st_size > 49_000_000:
            raise w.Hold('Telegram draft exceeds configured 49 MB upload limit')
        key = hashlib.sha256((token.split(':')[0]+'|'+chat+'|'+sha).encode()).hexdigest()
        prior = ledger.get(key, {})
        if prior.get('status') == 'DELIVERED':
            print('Telegram: draft already delivered')
            continue
        if prior.get('status') == 'UNCONFIRMED':
            problems.append('Prior Telegram delivery unconfirmed; inspect chat before retrying')
            continue
        # An old or manually restored artifact cannot bypass the current editorial contract.
        if review.get('editorial_gate_version') != w.EDITORIAL_GATE_VERSION:
            problems.append('Draft requires current editorial gate; regenerate before delivery')
            continue
        job = state.get('jobs', {}).get(review.get('job_id'), {})
        if job and (reason := w.production_freshness_blocker(job)):
            problems.append(reason)
            continue
        if review.get('content_type') == 'verified_action_story':
            import action_story
            if not action_story.verify_delivery_manifest(review, w):
                problems.append('Action draft is missing the exact independently checked source recipe or visual quality evidence')
                continue
        elif review.get('content_type') == 'verified_exchange':
            import exchange_story
            if not exchange_story.verify_delivery_manifest(review,w):
                problems.append('Exchange draft is missing exact source, continuous speech, and reviewed reaction proof')
                continue
        elif review.get('content_type') == 'clipper':
            intro = review.get('intro', {})
            if intro.get('mode') == 'original_source':
                import clipper
                opening_ok = clipper.verified_original_opening(review, w)
            else:
                opening_ok = intro.get('status') == 'passed' and bool(intro.get('narration') and intro.get('evidence'))
            if not opening_ok:
                problems.append('Creator clip missing verified original or narrated hook; regenerate before delivery')
                continue
        elif review.get('automated_editorial_check', {}).get('pass') is not True or review.get('automated_editorial_check', {}).get('issues'):
            problems.append('Draft missing successful independent editorial review')
            continue
        # Recheck real pixels and playback geometry immediately before upload,
        # including previously generated drafts submitted via manual delivery.
        w.framing_quality(video)
        import speech_integrity
        if not speech_integrity.verified(review):
            problems.append('Final rendered speech integrity missing or failed; regenerate before delivery')
            continue
        caption, replies = post_caption(review, review_path.parent / 'caption.txt')
        music_note = soundtrack.review_note(review.get('soundtrack'))
        if music_note:
            replies.append(music_note)
        ledger[key] = {'status': 'UNCONFIRMED', 'video_sha256': sha, 'started_at': w.now()}
        w.atomic_json(w.STATE / 'queue.json', state)
        try:
            result = upload(token, chat, video, caption)
        except w.Hold as exc:
            # An uncertain upload may have actually arrived. Preserve the ledger
            # and send other independent drafts, but never silently mark success.
            problems.append(str(exc))
            continue
        if result.get('ok') is not True:
            ledger[key]['status'] = 'REJECTED'
            ledger[key]['error_code'] = result.get('error_code')
            w.atomic_json(w.STATE / 'queue.json', state)
            problems.append('Telegram rejected delivery; HTTP '+str(result.get('error_code', 'unknown')))
            continue
        message = result.get('result', {})
        if not message.get('message_id') or not message.get('video'):
            problems.append('Telegram response did not confirm a video message')
            continue
        video_receipt = message['video']
        ledger[key].update(status='DELIVERED', message_id=message['message_id'], completed_at=w.now(),
                           telegram_width=video_receipt.get('width'), telegram_height=video_receipt.get('height'),
                           caption_destination=destination,
                           caption_replies=[{'text': text, 'status': 'PENDING'} for text in replies])
        if video_receipt.get('width') not in (None, 1080) or video_receipt.get('height') not in (None, 1920):
            w.atomic_json(w.STATE / 'queue.json', state)
            raise w.Hold('Telegram accepted the video but reported unexpected playback dimensions; inspect the delivered message')
        w.atomic_json(w.STATE / 'queue.json', state)
        print('TELEGRAM VIDEO DELIVERED: message '+str(message['message_id']) +
              '; dimensions '+str(video_receipt.get('width'))+'x'+str(video_receipt.get('height')))
        sent += 1
        deliver_caption_replies(token, chat, ledger[key], state, problems)
    if problems:
        raise w.Hold('; '.join(dict.fromkeys(problems)))
    return sent

if __name__ == '__main__':
    try:
        w.STATE.mkdir(exist_ok=True)
        state = w.load(w.STATE / 'queue.json', {'schema_version': 3, 'jobs': {}})
        print('Telegram newly delivered drafts: '+str(deliver(state)))
    except w.Hold as exc:
        print(str(exc))
        raise SystemExit(2)

