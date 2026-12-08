"""Regression tests for broad viral clip discovery (no API key/network required)."""
import os
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import unittest

import clipper
import public_media


class Budget:
    def __init__(self):
        self.calls = 0
        self.counts = {}

    def take(self, name):
        assert name == 'youtube'
        self.calls += 1
        self.counts[name] = self.calls
        return True


class API:
    class Hold(Exception):
        pass

    class Wait(Hold):
        pass

    def __init__(self):
        self.searches = []

    def now(self):
        return '2026-11-17T00:00:00Z'

    def http(self, url, limit=2000000, retries=0):
        # Keep regression tests offline. Google returns no results unless
        # a test explicitly supplies a search-result fixture.
        assert urlsplit(url).hostname == 'www.google.com'
        return b'<html></html>', url, 'text/html'

    def public_url(self, url):
        assert urlsplit(url).scheme == 'https'

    def json_http(self, url, retries=0):
        parsed = urlsplit(url)
        params = parse_qs(parsed.query)
        if parsed.hostname == 'commons.wikimedia.org':
            return {'query': {'pages': {}}}
        if '/search' in url:
            self.searches.append(params)
            return {'items': [{'id': {'videoId': 'abcdefghijk'}},
                              {'id': {'videoId': 'lmnopqrstuv'}}]}
        if '/videos' in url:
            return {'items': [
                {'id': 'abcdefghijk', 'snippet': {'title': 'Funny streamer moment',
                   'channelTitle': 'Creator One', 'publishedAt': '2026-11-16T00:00:00Z'},
                 'status': {'license': 'youtube'}, 'statistics': {'viewCount': '2000000',
                                                                 'likeCount': '350000'}},
                {'id': 'lmnopqrstuv', 'snippet': {'title': 'Funny pets moment',
                   'channelTitle': 'Creator Two', 'publishedAt': '2026-11-15T00:00:00Z'},
                 'status': {'license': 'creativeCommon'}, 'statistics': {'viewCount': '30000',
                                                                        'likeCount': '1500'}},
            ]}
        raise AssertionError('Unexpected API request: ' + url)


class ViralDiscoveryTests(unittest.TestCase):
    def setUp(self):
        # These tests exercise YouTube discovery only; public adapters have their own fixtures.
        for name in ('discover', 'publisher_leads'):
            mock = patch.object(public_media, name, return_value=[])
            mock.start()
            self.addCleanup(mock.stop)

    def test_discovers_regular_creator_videos_with_broad_search(self):
        api = API()
        with patch.dict(os.environ, {'YOUTUBE_API_KEY': 'test-api-key'}):
            leads = clipper.discover(Budget(), api=api)
        self.assertEqual(len(leads), 2)
        self.assertTrue(any('videoLicense' not in q for q in api.searches))
        self.assertTrue(any(q.get('videoLicense') == ['creativeCommon'] for q in api.searches))
        self.assertEqual(leads[0]['source_video_id'], 'abcdefghijk')
        self.assertTrue(leads[0]['discovery_only'])
        # Even CC-labelled YouTube clips are research-only under the download policy.
        self.assertTrue(leads[1]['discovery_only'])
        with self.assertRaisesRegex(API.Hold, 'trend discovery only'):
            clipper.source_media(leads[1], None, api)
        self.assertEqual(leads[0]['media']['creator'], 'Creator One')

    def test_gta_vi_stream_is_excluded(self):
        api = API()
        fetch = api.json_http

        def gta_response(url, retries=0):
            result = fetch(url, retries)
            if '/videos' in url:
                result['items'][0]['snippet']['title'] = 'GTA VI stream highlights'
            return result

        with patch.dict(os.environ, {'YOUTUBE_API_KEY': 'test-api-key'}):
            with patch.object(api, 'json_http', side_effect=gta_response):
                leads = clipper.discover(Budget(), api=api)
        self.assertFalse(any('GTA VI' in lead['title'] for lead in leads))
        self.assertTrue(any('Funny pets' in lead['title'] for lead in leads))

    def test_google_facebook_lead_requires_permission(self):
        api = API()
        page = b'<a href="https://www.facebook.com/watch/?v=123456">Clip</a>'
        with patch.object(api, 'http', return_value=(page, 'https://www.google.com/search', 'text/html')):
            leads = list(clipper.web_video_leads(['funny streamer'], api, []))
        self.assertEqual(len(leads), 1)
        self.assertTrue(leads[0]['discovery_only'])
        self.assertEqual(leads[0]['media']['provider'], 'Facebook via Google')
        with patch.dict(os.environ, {'PULSE_AUTHORIZED_VIDEO_URLS': '[]'}):
            with patch.object(clipper.subprocess, 'run', side_effect=OSError):
                clipper.promote_web_leads(leads, api, [])
        self.assertTrue(leads[0]['discovery_only'])

    def test_authorized_facebook_lead_enters_download_queue(self):
        api = API()
        url = 'https://www.facebook.com/watch/?v=123456'
        leads = [{'discovery_only': True, 'media': {'source_url': url}}]
        with patch.dict(os.environ, {'PULSE_AUTHORIZED_VIDEO_URLS': '["' + url + '"]'}):
            clipper.promote_web_leads(leads, api, [])
        self.assertFalse(leads[0]['discovery_only'])
        self.assertTrue(leads[0]['media']['rights_confirmed'])

    def test_research_does_not_imply_reuse_permission(self):
        api = API()
        with patch.dict(os.environ, {'YOUTUBE_API_KEY': 'test-api-key'}):
            leads = clipper.discover(Budget(), api=api)
        self.assertTrue(leads[0]['discovery_only'])
        with self.assertRaisesRegex(API.Hold, 'owned/authorized footage'):
            clipper.source_media(leads[0], None, api)


if __name__ == '__main__':
    unittest.main()
