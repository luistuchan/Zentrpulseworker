import tempfile
import unittest
from urllib.parse import urlsplit, parse_qs
from pathlib import Path
from unittest.mock import patch
import public_media as p


class API:
    class Hold(Exception):
        pass
    class Wait(Hold):
        pass
    def load(self, path, default):
        return default
    def atomic_json(self, path, value):
        pass


class PublicMediaTests(unittest.TestCase):
    def test_license_filters(self):
        self.assertTrue(p.permitted_license('https://creativecommons.org/licenses/by/4.0/'))
        self.assertFalse(p.permitted_license('https://creativecommons.org/licenses/by-nc/4.0/'))
        self.assertFalse(p.permitted_license('https://creativecommons.org/licenses/by-nd/4.0/'))

    def test_editorial_query_requires_coherent_metadata(self):
        self.assertTrue(p.editorial_query_relevant('music producer interview', 'Meet a music producer', 'An interview about creating a record.'))
        self.assertFalse(p.editorial_query_relevant('music producer interview', 'Unrelated film',
            'The music was composed by someone. ' + 'unrelated details '*40 + 'An interview with the producer.'))
        self.assertFalse(p.editorial_query_relevant('international press conference', 'An architecture event',
            'Published by Mattering Press. ' + 'unrelated details '*40 + 'International conference.'))
        self.assertFalse(p.editorial_query_relevant('sports interview', 'Sports team', '<a href="https://example.org/interview/">website</a>'))

    def test_service_failure_circuit_skips_only_repeated_outage(self):
        api = API()
        calls = []
        def failing(query, api):
            calls.append(query)
            raise api.Hold('Service HTTP 403; no paid fallback attempted')
        def healthy(query, api):
            return iter([{'source_url': 'https://example.org/video.mp4'}])
        with tempfile.TemporaryDirectory() as tmp:
            api.WORK = Path(tmp)
            report = {}
            for q in ('one', 'two', 'three', 'four'):
                self.assertEqual(len(list(p.discover(q, api, providers=[failing, healthy], diagnostics=report))), 1)
            self.assertEqual(calls, ['one', 'two'])
            self.assertEqual(report['failing']['circuit_skipped'], 2)
            self.assertEqual(report['healthy']['calls'], 4)
            list(p.discover('next run', api, providers=[failing], diagnostics={}))
            self.assertEqual(calls[-1], 'next run')

    def test_dvids_catalog_only_accepts_verified_item_and_exact_public_embed(self):
        from datetime import datetime, timezone
        record = dict(p.dvids_catalog()[0])
        record['rights_checked_on'] = datetime.now(timezone.utc).date().isoformat()
        api = API()
        with patch.object(p, 'dvids_catalog', return_value=[record]):
            self.assertTrue(p.verified_dvids_source(record))
            self.assertFalse(p.verified_dvids_source({**record,'source_url':'https://example.org/clip.mp4'}))
            self.assertFalse(p.verified_dvids_source({**record,'license':'Public domain'}))
            with patch.object(api,'http',create=True,return_value=(record['source_url'].encode(),record['embed_url'],'text/html')):
                self.assertEqual(list(p.verified_dvids_candidates(api)),[record])
                self.assertEqual(list(p.verified_dvids_candidates(api,excluded_urls={record['source_url']})),[])
            with patch.object(api,'http',create=True,return_value=(b'login required',record['embed_url'],'text/html')):
                self.assertEqual(list(p.verified_dvids_candidates(api)),[])
        with patch.object(p,'dvids_catalog',return_value=[{**record,'rights_checked_on':'2020-01-01'}]):
            self.assertFalse(p.verified_dvids_source({**record,'rights_checked_on':'2020-01-01'}))

    def test_provider_fallback(self):
        api = API()
        with tempfile.TemporaryDirectory() as tmp:
            api.WORK = Path(tmp)
            with patch.object(p, 'peertube', side_effect=api.Wait('unavailable')) as peer, \
                 patch.object(p, 'pixabay_video', return_value=[]) as pixabay, \
                 patch.object(p, 'archive', side_effect=api.Wait('unavailable')) as archive, \
                 patch.object(p, 'nasa', return_value=[{'source_url':'https://images-assets.nasa.gov/test.mp4'}]) as nasa, \
                 patch.object(p, 'gov_library', return_value=[]) as gov, \
                 patch.object(p, 'commons', return_value=[]) as commons:
                for mock, name in ((peer,'peertube'),(pixabay,'pixabay_video'),(archive,'archive'),(nasa,'nasa'),(gov,'gov_library'),(commons,'commons')):
                    mock.__name__ = name
                self.assertEqual(len(list(p.discover('moon landing', api))), 1)
                peer.assert_called_once()
                nasa.assert_called_once()
                commons.assert_not_called()

    def test_publisher_video_and_social_links(self):
        links = p.media_links('https://example.org/article',
            '<video src="/clip.mp4"></video><a href="https://www.tiktok.com/@user/video/123">clip</a>'
            '<a href="https://www.instagram.com/user/">profile</a>')
        self.assertEqual(len(links),2)
        self.assertEqual(links[0]['source_url'],'https://example.org/clip.mp4')
        self.assertEqual(links[1]['provider'],'Social media')

    def test_archive_rights_and_download_metadata(self):
        api = API()
        responses = [
            {'response':{'docs':[{'identifier':'moon-film','title':'Moon landing'}]}},
            {'metadata':{'title':'Moon landing','licenseurl':'https://creativecommons.org/licenses/by/4.0/'},
             'files':[{'name':'film.mp4','size':'2000'}]}
        ]
        with patch.object(api,'json_http',side_effect=responses,create=True) as request:
            result = list(p.archive('moon landing',api))
        query = parse_qs(urlsplit(request.call_args_list[0].args[0]).query)['q'][0]
        self.assertIn('AND licenseurl:(', query)
        self.assertIn('"https://creativecommons.org/licenses/by/4.0/"', query)
        self.assertIn('"http://creativecommons.org/publicdomain/zero/1.0/"', query)
        self.assertNotIn('by-nc', query)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]['source_url'],'https://archive.org/download/moon-film/film.mp4')

    def test_peertube_direct_reusable_video(self):
        api = API()
        uid = '12345678-1234-1234-1234-123456789abc'
        item = {'url':'https://video.example/w/abc','uuid':uid,'duration':60}
        detail = {'licence':{'id':1},'downloadEnabled':True,'name':'Gaming highlight',
                  'files':[{'fileUrl':'https://video.example/clip.mp4','size':2000}]}
        with patch.object(api,'json_http',side_effect=[{'data':[item]},detail],create=True):
            result = list(p.peertube('gaming',api))
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]['source_url'],'https://video.example/clip.mp4')
        for denied in ({**detail,'downloadEnabled':False},{**detail,'licence':{'id':3}}):
            with patch.object(api,'json_http',side_effect=[{'data':[item]},denied],create=True):
                self.assertEqual(list(p.peertube('gaming',api)),[])

    def test_archive_does_not_let_one_reel_hide_other_items(self):
        api = API()
        search = {'response': {'docs': [{'identifier': f'item-{i}', 'title': 'Science interview'} for i in range(9)]}}
        def detail(i):
            return {'metadata': {'title': f'Science interview {i}', 'licenseurl': 'https://creativecommons.org/licenses/by/4.0/'},
                    'files': [{'name': f'encode-{n}.mp4', 'size': '123', 'audio_codec': 'none'} for n in range(12)] +
                             [{'name': 'speech.mp4', 'size': '456', 'audio_codec': 'aac'}]}
        with tempfile.TemporaryDirectory() as tmp:
            api.WORK = Path(tmp)
            with patch.object(api, 'json_http', create=True, side_effect=[search] + [detail(i) for i in range(9)]) as query:
                records = list(p.discover('science interview', api, providers=[p.archive]))
        self.assertEqual(len(records), 8)
        self.assertEqual(len({record['attribution_url'] for record in records}), 8)
        self.assertTrue(all(record['has_audio'] is True for record in records))
        self.assertEqual(query.call_count, 9) # search plus eight distinct item lookups

    def test_discovery_diagnostics_distinguish_provider_errors_from_empty_results(self):
        api = API()
        with tempfile.TemporaryDirectory() as tmp:
            api.WORK = Path(tmp)
            def unavailable(query, api):
                raise api.Wait('private response detail')
            def empty(query, api):
                return iter([])
            def successful(query, api):
                return iter([{'source_url': 'https://example.org/video.mp4'}])
            report = {}
            result = list(p.discover('science interview', api,
                providers=[unavailable, empty, successful], diagnostics=report))
        self.assertEqual(len(result), 1)
        self.assertEqual(report['unavailable']['errors'], 1)
        self.assertEqual(report['unavailable']['empty'], 0)
        self.assertEqual(report['unavailable']['last_error_type'], 'Wait')
        self.assertEqual(report['empty']['empty'], 1)
        self.assertEqual(report['successful']['records'], 1)
        self.assertNotIn('private response detail', str(report))

    def test_recent_positive_metadata_refreshes_without_disabling_cache(self):
        api = API()
        api.WORK = Path('/unused')
        calls = []
        def provider(query, api):
            calls.append(query)
            return iter([{'source_url': 'https://example.org/new.mp4'}])
        old = {'items':[{'source_url': 'https://example.org/old.mp4'}], 'time': 10000}
        with patch.object(api, 'load', return_value=old), patch.object(p.time, 'time', return_value=11799):
            self.assertIn('old.mp4', list(p.discover('new event', api, providers=[provider], recent_only=True))[0]['source_url'])
        self.assertEqual(calls, [])
        with patch.object(api, 'load', return_value=old), patch.object(p.time, 'time', return_value=11800):
            self.assertIn('new.mp4', list(p.discover('new event', api, providers=[provider], recent_only=True))[0]['source_url'])
            self.assertIn('old.mp4', list(p.discover('older archive', api, providers=[provider]))[0]['source_url'])
        self.assertEqual(calls, ['new event'])
        with patch.object(api, 'load', return_value={'items': [], 'time': 10000}), patch.object(p.time,'time',return_value=10899):
            self.assertEqual(list(p.discover('empty', api, providers=[provider], recent_only=True)), [])
        self.assertEqual(calls, ['new event'])

    def test_archive_search_license_never_overrides_item_license(self):
        api = API()
        search = {'response': {'docs': [{'identifier': 'mismatch', 'title': 'Science interview',
                   'licenseurl': 'https://creativecommons.org/licenses/by/4.0/'}]}}
        detail = {'metadata': {'title': 'Science interview', 'licenseurl': 'https://creativecommons.org/licenses/by-nc/4.0/'},
                   'files': [{'name': 'video.mp4', 'size': 2000}]}
        with patch.object(api, 'json_http', create=True, side_effect=[search, detail]):
            self.assertEqual(list(p.archive('science interview', api)), [])

    def test_related_archive_urls_do_not_match_actual_clip(self):
        text = 'Selected objects from the museum. Related: https://archive.org/details/nps-museum-interview'
        self.assertFalse(p.relevant('museum interview', text))
        self.assertTrue(p.relevant('museum interview', 'Interview with a museum curator'))
        self.assertFalse(p.relevant('engineering interview', '<a href="https://example.org/engineering-interview">Other video</a>'))

    def test_unverified_third_party_mirror_not_auto_ingested(self):
        api = API()
        search = {'response': {'docs': [{'identifier': 'mirror', 'title': 'Science interview'}]}}
        details = {'metadata': {'title': 'Science interview', 'licenseurl': 'https://creativecommons.org/licenses/by/3.0/',
                                'collection': ['altcensored', 'fringe']},
                   'files': [{'name': 'video.mp4', 'size': 2000}]}
        with patch.object(api, 'json_http', create=True, side_effect=[search, details]):
            self.assertEqual(list(p.archive('science interview', api)), [])

    def test_archive_group_is_stable_across_creator_aliases_without_raw_uploader(self):
        api = API()
        docs = {'response': {'docs': [{'identifier': k, 'title': 'Science interview'} for k in ('first', 'second')]}}
        def detail(creator):
            return {'metadata': {'title': 'Science interview', 'licenseurl': 'https://creativecommons.org/licenses/by/4.0/',
                                'creator': creator, 'uploader': 'fixture@example.invalid'},
                    'files': [{'name': 'speech.mp4', 'size': 2000}]}
        with patch.object(api, 'json_http', create=True, side_effect=[docs, detail('Alias A'), detail('Alias B')]):
            records = list(p.archive('science interview', api))
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]['source_group'], records[1]['source_group'])
        self.assertNotIn('fixture@example.invalid', str(records))

    def test_public_domain_mark_requires_matching_official_provenance(self):
        self.assertTrue(p.archive_mark_supported('NOAA Ocean Exploration', 'Public domain. Source https://oceanexplorer.noaa.gov/video'))
        self.assertFalse(p.archive_mark_supported('Private documentary producer', 'Public domain'))
        self.assertFalse(p.archive_mark_supported('NOAA Ocean Exploration', 'Public domain https://noaa.gov.example.com/video'))
        self.assertFalse(p.archive_mark_supported('NOAA Ocean Exploration', 'Source https://oceanexplorer.noaa.gov/video'))

    def test_archive_mirrored_commercial_interview_not_automatically_ingested(self):
        self.assertTrue(p.archive_unverified_copy('Madonna & Maluma Rollingstone Interview','https://archive.org/details/example'))
        self.assertTrue(p.archive_unverified_copy('Creator interview','https://archive.org/details/youtube-example'))
        self.assertFalse(p.archive_unverified_copy('Original creator interview','https://archive.org/details/creator-original'))
