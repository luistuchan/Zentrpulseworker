import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import telegram_delivery as tg

class TelegramDeliveryTests(unittest.TestCase):
    def test_missing_credentials_does_not_send(self):
        with patch.dict(os.environ, {'TELEGRAM_BOT_TOKEN': '', 'TELEGRAM_CHAT_ID': ''}), patch.object(tg, 'upload') as send:
            with self.assertRaises(tg.w.Hold):
                tg.deliver({})
            send.assert_not_called()

    def test_confirmed_video_is_not_sent_twice(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            video = root / 'output' / 'draft' / 'video.mp4'
            video.parent.mkdir(parents=True)
            video.write_bytes(b'fixture')
            tg.w.atomic_json(video.parent / 'review.json',
                             {'status': 'REVIEW_REQUIRED', 'editorial_gate_version': tg.w.EDITORIAL_GATE_VERSION, 'automated_editorial_check': {'pass': True, 'issues': []}, 'video_sha256': tg.w.digest(video)})
            state = {'jobs': {}}
            with patch.dict(os.environ, {'TELEGRAM_BOT_TOKEN': '1:test', 'TELEGRAM_CHAT_ID': '2'}), \
                 patch.object(tg.w, 'OUTPUT', root / 'output'), patch.object(tg.w, 'STATE', root / 'state'), \
                 patch.object(tg.w, 'framing_quality', return_value={'matte_check': 'passed'}), patch('speech_integrity.verified', return_value=True), \
                 patch.object(tg, 'upload', return_value={'ok': True, 'result': {'message_id': 7, 'video': {'file_id': 'test'}}}) as send:
                self.assertEqual(tg.deliver(state), 1)
                self.assertEqual(tg.deliver(state), 0)
                self.assertEqual(send.call_count, 1)

    def test_required_final_video_editor_cannot_be_bypassed_by_script_checks(self):
        import final_editor
        from test_final_editor import result
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);video=root/'output'/'draft'/'video.mp4';video.parent.mkdir(parents=True);video.write_bytes(b'fixture')
            sha=tg.w.digest(video)
            review={'status':'REVIEW_REQUIRED','editorial_gate_version':tg.w.EDITORIAL_GATE_VERSION,'automated_editorial_check':{'pass':True,'issues':[]},'video_sha256':sha,'quality':{'duration_seconds':20}}
            state={'jobs':{}}
            with patch.dict(os.environ,{'TELEGRAM_BOT_TOKEN':'1:test','TELEGRAM_CHAT_ID':'2','PULSE_FINAL_EDITOR_REQUIRED':'1'}),patch.object(tg.w,'OUTPUT',root/'output'),patch.object(tg.w,'STATE',root/'state'),patch.object(tg.w,'framing_quality'),patch('speech_integrity.verified',return_value=True),patch.object(tg,'upload',return_value={'ok':True,'result':{'message_id':7,'video':{'width':1080,'height':1920}}}) as send:
                tg.w.atomic_json(video.parent/'review.json',review)
                with self.assertRaisesRegex(tg.w.Hold,'Final video/audio editor'):
                    tg.deliver(state)
                send.assert_not_called()
                review['final_editor_review']={'version':final_editor.VERSION,'method':'complete encoded video and audio proxy','video_sha256':sha,'proxy_sha256':'b'*64,'pass':True,'result':result()}
                tg.w.atomic_json(video.parent/'review.json',review)
                self.assertEqual(tg.deliver(state),1)
                send.assert_called_once()

    def test_old_review_cannot_bypass_editorial_gate(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            video = root / 'output' / 'old' / 'video.mp4'
            video.parent.mkdir(parents=True)
            video.write_bytes(b'fixture')
            tg.w.atomic_json(video.parent / 'review.json',
                             {'status': 'REVIEW_REQUIRED', 'video_sha256': tg.w.digest(video), 'content_type': 'clipper'})
            with patch.dict(os.environ, {'TELEGRAM_BOT_TOKEN': '1:test', 'TELEGRAM_CHAT_ID': '2'}), \
                 patch.object(tg.w, 'OUTPUT', root / 'output'), patch.object(tg, 'upload') as send:
                with self.assertRaises(tg.w.Hold):
                    tg.deliver({'jobs': {}})
                send.assert_not_called()

    def test_original_hook_cannot_bypass_manifest_or_final_speech(self):
        import clipper
        from test_editorial_intro import words
        raw = words('The pressure dropped from ninety to twenty in seconds. The team checked the damaged valve and traced the leak to a cracked seal inside the pump assembly before replacing it.')
        intro = clipper.original_opening(raw, 0., clipper.editorial_teaser(raw, tg.w))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            video = root / 'output' / 'draft' / 'video.mp4'
            video.parent.mkdir(parents=True)
            video.write_bytes(b'fixture')
            review = {'status': 'REVIEW_REQUIRED', 'editorial_gate_version': tg.w.EDITORIAL_GATE_VERSION,
                      'video_sha256': tg.w.digest(video), 'content_type': 'clipper',
                      'intro': {**intro, 'evidence': 'Fabricated setup'}, 'transcript_words': raw,
                      'source_range': {'start': 0., 'end': raw[-1]['end']}}
            with patch.dict(os.environ, {'TELEGRAM_BOT_TOKEN': '1:test', 'TELEGRAM_CHAT_ID': '2'}), \
                 patch.object(tg.w, 'OUTPUT', root / 'output'), patch.object(tg.w, 'STATE', root / 'state'), \
                 patch.object(tg.w, 'framing_quality'), patch('speech_integrity.verified', return_value=False) as proof, \
                 patch.object(tg, 'upload') as send:
                tg.w.atomic_json(video.parent / 'review.json', review)
                with self.assertRaises(tg.w.Hold):
                    tg.deliver({'jobs': {}})
                proof.assert_not_called()
                review['intro'] = intro
                tg.w.atomic_json(video.parent / 'review.json', review)
                with self.assertRaises(tg.w.Hold):
                    tg.deliver({'jobs': {}})
                proof.assert_called_once()
                send.assert_not_called()

    def test_framing_rejection_prevents_upload(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            video = root / 'output' / 'draft' / 'video.mp4'
            video.parent.mkdir(parents=True)
            video.write_bytes(b'fixture')
            tg.w.atomic_json(video.parent / 'review.json',
                             {'status': 'REVIEW_REQUIRED', 'editorial_gate_version': tg.w.EDITORIAL_GATE_VERSION, 'automated_editorial_check': {'pass': True, 'issues': []}, 'video_sha256': tg.w.digest(video)})
            with patch.dict(os.environ, {'TELEGRAM_BOT_TOKEN': '1:test', 'TELEGRAM_CHAT_ID': '2'}), \
                 patch.object(tg.w, 'OUTPUT', root / 'output'), \
                 patch.object(tg.w, 'framing_quality', side_effect=tg.w.FramingHold('matte')), \
                 patch.object(tg, 'upload') as send:
                with self.assertRaises(tg.w.FramingHold):
                    tg.deliver({'jobs': {}})
                send.assert_not_called()


    def test_uncertain_upload_does_not_block_other_drafts_or_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ('a', 'b'):
                video = root / 'output' / name / 'video.mp4'
                video.parent.mkdir(parents=True)
                video.write_bytes(name.encode())
                tg.w.atomic_json(video.parent / 'review.json',
                                 {'status': 'REVIEW_REQUIRED', 'editorial_gate_version': tg.w.EDITORIAL_GATE_VERSION, 'automated_editorial_check': {'pass': True, 'issues': []}, 'video_sha256': tg.w.digest(video)})
            state = {'jobs': {}}
            with patch.dict(os.environ, {'TELEGRAM_BOT_TOKEN': '1:test', 'TELEGRAM_CHAT_ID': '2'}), \
                 patch.object(tg.w, 'OUTPUT', root / 'output'), patch.object(tg.w, 'STATE', root / 'state'), \
                 patch.object(tg.w, 'framing_quality'), patch('speech_integrity.verified', return_value=True), \
                 patch.object(tg, 'upload', side_effect=[tg.w.Hold('Unconfirmed'),
                    {'ok': True, 'result': {'message_id': 8, 'video': {'width': 1080, 'height': 1920}}}]) as send:
                with self.assertRaises(tg.w.Hold):
                    tg.deliver(state)
                self.assertEqual(send.call_count, 2)
                with self.assertRaises(tg.w.Hold):
                    tg.deliver(state)
                self.assertEqual(send.call_count, 2)
                self.assertEqual({entry['status'] for entry in state['telegram_deliveries'].values()},
                                 {'DELIVERED', 'UNCONFIRMED'})

    def test_ready_caption_has_description_and_relevant_hashtags(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'caption.txt'
            path.write_text('Brain health discovery\n\nHow a protein transports lipids.\n\nSources:\nhttps://example.com/source')
            review = {'plan': {'title': 'Brain health discovery', 'description': 'How a protein transports lipids.'}}
            caption, replies = tg.post_caption(review, path)
            self.assertIn('How a protein transports lipids.', caption)
            self.assertIn('#BrainHealth', caption)
            self.assertIn('#Science', caption)
            self.assertIn('#ZENTRPulse', caption)
            self.assertIn('https://example.com/source', caption)
            self.assertEqual(replies, [])
            self.assertNotIn('Draft for your review', caption)

    def test_long_caption_keeps_full_credits_in_reply_and_no_duplicate_video(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            video = root / 'output' / 'draft' / 'video.mp4'
            video.parent.mkdir(parents=True)
            video.write_bytes(b'fixture')
            credits = 'Source creator | https://example.com/asset\n' * 32
            (video.parent / 'caption.txt').write_text('Meta outage\n\nWhat happened to Instagram.\n\nFootage credits:\n' + credits)
            tg.w.atomic_json(video.parent / 'review.json', {'status': 'REVIEW_REQUIRED', 'editorial_gate_version': tg.w.EDITORIAL_GATE_VERSION, 'automated_editorial_check': {'pass': True, 'issues': []},
                'video_sha256': tg.w.digest(video), 'plan': {'title': 'Meta outage', 'description': 'What happened to Instagram.'}})
            state = {'jobs': {}}
            video_receipt = {'ok': True, 'result': {'message_id': 7, 'video': {'width': 1080, 'height': 1920}}}
            with patch.dict(os.environ, {'TELEGRAM_BOT_TOKEN': '1:test', 'TELEGRAM_CHAT_ID': '2'}), \
                 patch.object(tg.w, 'OUTPUT', root / 'output'), patch.object(tg.w, 'STATE', root / 'state'), \
                 patch.object(tg.w, 'framing_quality'), patch('speech_integrity.verified', return_value=True), patch.object(tg, 'upload', return_value=video_receipt) as send, \
                 patch.object(tg, 'send_caption_reply', side_effect=[{'ok': False, 'error_code': 429},
                     {'ok': True, 'result': {'message_id': 8}}]) as reply:
                with self.assertRaises(tg.w.Hold):
                    tg.deliver(state)
                self.assertLessEqual(tg.text_units(send.call_args.args[3]), 1024)
                self.assertIn('What happened to Instagram.', send.call_args.args[3])
                self.assertEqual(tg.deliver(state), 0)
                self.assertEqual(send.call_count, 1)
                self.assertEqual(reply.call_count, 2)
                self.assertEqual(reply.call_args.args[2], 7)
                self.assertIn(credits.strip(), reply.call_args.args[3])
                self.assertIn('#TechNews', reply.call_args.args[3])
                self.assertEqual(tg.deliver(state), 0)
                self.assertEqual(reply.call_count, 2)

    def test_clipper_caption_uses_transcript_and_original_credit(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'caption.txt'
            path.write_text('Paul Auster Interview\n\nCredit: Original creator\nOriginal video: https://example.com/clip')
            review = {'content_type': 'clipper', 'transcript_words': [{'word': w} for w in
                'This is how I learned to write sentences.'.split()]}
            caption, replies = tg.post_caption(review, path)
            self.assertIn('This is how I learned to write sentences.', caption)
            self.assertIn('Credit: Original creator', caption)
            self.assertIn('#Interview', caption)
            self.assertEqual(replies, [])

    def test_official_caption_has_no_editing_notes_or_filler_tags(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'caption.txt'
            desc='Trump says Israel no longer needs U.S. aid. No AI voice, no music.'
            path.write_text('Trump says Israel no longer needs U.S. aid\n\n'+desc+'\n\nSource: https://www.whitehouse.gov/videos/meeting/\nContext: https://example.com/context\nCredit: The White House')
            review={'content_type':'verified_exchange','editorial_category':'president','plan':{'title':'Trump says Israel no longer needs U.S. aid','description':desc},'attribution':{'creator':'The White House','official_url':'https://www.whitehouse.gov/videos/meeting/','license':'Public domain (official government)'}}
            caption,replies=tg.post_caption(review,path)
            self.assertNotIn('No AI voice',caption)
            self.assertNotIn('music',caption.lower())
            self.assertNotIn('#longer',caption)
            self.assertNotIn('#needs',caption)
            self.assertIn('#Trump',caption)
            self.assertIn('#Israel',caption)
            self.assertIn('#USAid',caption)
            self.assertIn('Credit: The White House',caption)
            self.assertNotIn('https://example.com/context',caption)
            self.assertIn('https://example.com/context',replies[0])
            self.assertNotIn('No AI voice',replies[0])

    def test_music_topic_is_not_removed_by_caption_cleanup(self):
        from caption_policy import public_text
        message='A musician talks about music and AI in her new interview. No music or AI narration.'
        self.assertIn('talks about music and AI',public_text(message))
        self.assertNotIn('No music or AI narration',public_text(message))
        self.assertIn('#Music',tg.topic_hashtags('Musician interview',message))
        self.assertEqual(public_text('No music was allowed at the event.'),'No music was allowed at the event.')
