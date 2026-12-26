import tempfile
import unittest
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
        with patch.object(api,'json_http',side_effect=responses,create=True):
            result = list(p.archive('moon landing',api))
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
