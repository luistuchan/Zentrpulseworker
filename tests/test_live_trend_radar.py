"""Production-path checks: trends guide rights-screened sources, not downloads."""
from datetime import datetime, timezone, timedelta
import os
import json
import sys
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import clipper
import public_media
import official_media
from test_worker import w
from test_local_fallback import media, state

TODAY = datetime.now(timezone.utc).date().isoformat()


def lead(title, category='creators', age=0, views=500000):
    query = w.RADAR_QUERIES[category]
    return {'title': 'Clip highlight: ' + title, 'category': 'clipper',
            'content_type': 'clipper', 'discovery_only': True,
            'source_video_id': 'abcdefghijk', 'discovery_query': query,
            'source_published_at': (datetime.now(timezone.utc).date()-timedelta(days=age)).isoformat(),
            'views': views, 'media': {'source_url': 'https://www.youtube.com/watch?v=abcdefghijk'}}


class LiveRadarTests(unittest.TestCase):
    def test_radar_refresh_is_metadata_only_cached_and_feeds_exact_queries(self):
        s = state()
        current = lead('Alex Rivera surprises marathon winner')
        old = lead('Old magician tells joke', age=20)
        with tempfile.TemporaryDirectory() as tmp, patch.object(w, 'OUTPUT', Path(tmp)), \
             patch.dict(os.environ, {'RUN_VIRAL_RADAR': 'true'}), \
             patch.object(clipper, 'youtube_trend_leads', return_value=[current, old]) as radar:
            headlines = [{'title': 'Local sports athlete wins championship - Publisher',
                          'category': 'sports', 'source_published_at': TODAY,
                          'source_urls': ['https://example.com/news']}]
            self.assertEqual(w.refresh_trend_research(s, object(), headlines, [], api=w), [current, old])
            w.refresh_trend_research(s, object(), headlines, [], api=w)
            radar.assert_called_once()
            self.assertTrue((Path(tmp)/'research'/'viral-radar.json').is_file())
        self.assertEqual(s['jobs'], {})
        self.assertEqual(s['trend_source_queries'][0]['query'], 'alex rivera surprises marathon winner')
        self.assertEqual({x['category'] for x in s['trend_source_queries']}, {'creators', 'sports'})

    def test_live_compilation_titles_cannot_drive_source_search(self):
        # Actual high-view but non-specific results returned by live #428–429.
        for title in ('Ranking the most hilarious fart moments Part 2 #trending #shorts',
                      'When Cats Meet Dogs! Funniest Animal Reactions Ever | Must Watch',
                      'ACTION MAN - Unexpected Funny Moment #kungfu #martialarts',
                      'Ranking the Unexpected Gilla VR Moments'):
            self.assertIsNone(w.trend_query_text(title, True), title)
        self.assertEqual(w.trend_query_text('Alex Rivera surprises marathon winner #shorts', True),
                         'alex rivera surprises marathon winner')

    def test_query_upgrade_refreshes_once_then_rotates_after_six_hours(self):
        s = state()
        s['viral_radar'] = {'checked_at': time.time(), 'leads': []}
        with tempfile.TemporaryDirectory() as tmp, patch.object(w, 'OUTPUT', Path(tmp)), \
             patch.dict(os.environ, {'RUN_VIRAL_RADAR': 'true'}), \
             patch.object(clipper, 'youtube_trend_leads', return_value=[]) as radar:
            w.refresh_trend_research(s, object(), [], [], api=w)
            w.refresh_trend_research(s, object(), [], [], api=w)
            radar.assert_called_once()
            self.assertIn('IShowSpeed funny moment', radar.call_args.kwargs['queries'])
            s['viral_radar']['checked_at'] -= 21601
            w.refresh_trend_research(s, object(), [], [], api=w)
            self.assertEqual(radar.call_count, 2)
            self.assertIn('songwriter interview creative process', radar.call_args.kwargs['queries'])

    def test_radar_rotates_all_priority_categories_without_increasing_search_budget(self):
        rounds = [w.radar_queries_for_round(i, defer_science=True) for i in range(3)]
        self.assertTrue(all(len(q)==3 for q in rounds))
        self.assertEqual({w.RADAR_QUERY_CATEGORIES[q] for queries in rounds for q in queries},
                         set(w.LOCAL_FALLBACK_QUERY_GROUPS)-{'science'})
        self.assertIsNotNone(w.trend_query_text('Courtney Patton explains AI voice theft', True, 'music'))
        self.assertIsNone(w.trend_query_text('Artist latest music video', True, 'music'))
        self.assertIsNone(w.trend_query_text('Artist new song release', True, 'music'))
        self.assertIsNone(w.trend_query_text('Artist exciting new album release', True, 'music'))
        self.assertIsNotNone(w.trend_query_text('Artist explains why she wrote the song', True, 'music'))

    def test_current_publisher_categories_survive_queue_dedup(self):
        s = state()
        headlines = [{'title': 'Local athlete celebrates championship victory', 'category': 'sports',
                      'source_published_at': TODAY}, {'title': 'Actor surprises film festival audience',
                      'category': 'movies', 'source_published_at': TODAY}]
        with tempfile.TemporaryDirectory() as tmp, patch.object(w, 'OUTPUT', Path(tmp)), \
             patch.dict(os.environ, {'RUN_VIRAL_RADAR': 'false'}):
            w.refresh_trend_research(s, object(), headlines, [], api=w)
            w.refresh_trend_research(s, object(), [], [], api=w)
        self.assertEqual({x['category'] for x in s['trend_source_queries']}, {'sports', 'movies'})

    def test_production_searches_exact_trend_through_approved_providers_only(self):
        s = state()
        s['trend_source_queries'] = [{'query': 'alex rivera surprises marathon winner',
                                     'category': 'creators', 'published_at': TODAY}]
        matching = media('matching', title='Alex Rivera surprises marathon winner', description='Actual athlete exchange')
        unrelated = media('unrelated', title='Alex Rivera interview', description='Unrelated discussion')
        protected = media('protected', title=matching['title'], license_url='https://creativecommons.org/licenses/by-nc/4.0/')
        youtube = media('youtube', title=matching['title'], provider='YouTube',
                        source_url='https://www.youtube.com/watch?v=abcdefghijk')
        def discover(query, api, **kwargs):
            self.assertEqual(set(kwargs['providers']), {public_media.peertube, public_media.archive, public_media.nasa})
            self.assertTrue(kwargs['recent_only'])
            return iter([unrelated, protected, youtube, matching]) if query.startswith('alex rivera') else iter([])
        with tempfile.TemporaryDirectory() as tmp, patch.object(w, 'STATE', Path(tmp)), \
             patch.object(public_media, 'verified_dvids_candidates', return_value=iter([])), \
             patch('press_story.catalog', return_value=[]), \
             patch.object(public_media, 'discover', side_effect=discover) as searches, \
             patch.object(clipper, 'process', side_effect=w.Hold('No worthwhile moment')) as process:
            w.produce_local_fallback(s, 30, time.monotonic()+60, api=w)
        self.assertEqual(searches.call_args_list[0].args[0], 'alex rivera surprises marathon winner')
        process.assert_called_once()
        self.assertEqual(process.call_args.args[0]['media']['source_url'], matching['source_url'])
        self.assertEqual(process.call_args.args[0]['editorial_category'], 'creators')
        self.assertEqual(s['last_run']['local_fallback_diagnostics']['trend_eligible'], 1)
        self.assertEqual(s['last_run']['completed'], 0)
        self.assertEqual(s['local_query_cursor'], 24)

    def test_live_main_connects_radar_without_queuing_research_video(self):
        current = lead('Alex Rivera surprises marathon winner')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'queue.json').write_text('[]')
            def production(s, budget, target, deadline):
                self.assertEqual(s['trend_source_queries'][0]['query'],
                                 'alex rivera surprises marathon winner')
                self.assertFalse(any(j.get('source_video_id') for j in s['jobs'].values()))
                s['last_run'] = w.new_run()
                return None
            with patch.object(w, 'ROOT', root), patch.object(w, 'STATE', root/'state'), \
                 patch.object(w, 'OUTPUT', root/'output'), patch.object(w, 'WORK', root/'work'), \
                 patch.object(w, 'discover', return_value=([], [])), \
                 patch.object(official_media, 'discover', return_value=[]) as official, \
                 patch('publisher_press.discover', return_value={'sources':[],'blockers':[],'research_only':True,'render_eligible_count':0}), \
                 patch('peertube_inventory.discover', return_value={'sources':[],'rejected':[],'research_only':True,'render_eligible_count':0}) as pt, \
                 patch('film_press_inventory.discover', return_value={'sources':[],'checks':[],'research_only':True,'render_eligible_count':0}) as fp, \
                 patch.object(clipper, 'youtube_trend_leads', return_value=[current]) as radar, \
                 patch.object(w, 'run_production_routes', side_effect=production), \
                 patch.dict(sys.modules, {w.__name__: w}), \
                 patch.dict(os.environ, {'RUN_VIRAL_RADAR': 'true'}), \
                 patch.object(sys, 'argv', ['worker.py', '--discover']):
                self.assertEqual(w.main(), 2)
            radar.assert_called_once()
            official.assert_called_once()
            pt.assert_called_once()
            fp.assert_called_once()
            self.assertTrue((root/'output'/'research'/'film-press-inventory.json').is_file())
            self.assertTrue((root/'output'/'research'/'peertube-inventory.json').is_file())
            self.assertTrue((root/'output'/'research'/'official-media-inventory.json').is_file())
            report = json.loads((root/'output'/'research'/'viral-radar.json').read_text())
            self.assertTrue(report['research_only'])
            self.assertEqual(report['youtube_leads'][0]['media']['source_url'],
                             current['media']['source_url'])

    def test_trend_label_cannot_bypass_science_or_age(self):
        m = media(title='Biologist surprises marathon winner', trend_editorial_category='creators')
        self.assertEqual(w.local_editorial_category('marathon winner', m), 'science')
        old = media(source_content_date=(datetime.now(timezone.utc).date()-timedelta(days=45)).isoformat(),
                    trend_editorial_category='creators')
        self.assertEqual(w.local_fallback_rejection_reason(old), 'trend_source_not_current')

    def test_radar_off_still_uses_current_rss(self):
        s = state()
        with tempfile.TemporaryDirectory() as tmp, patch.object(w, 'OUTPUT', Path(tmp)), \
             patch.dict(os.environ, {'RUN_VIRAL_RADAR': 'false'}), \
             patch.object(clipper, 'youtube_trend_leads') as radar:
            w.refresh_trend_research(s, object(), [{'title': 'Athlete celebrates championship win',
                'category': 'sports', 'source_published_at': TODAY}], [])
            radar.assert_not_called()
        self.assertEqual(s['trend_source_queries'][0]['category'], 'sports')


if __name__ == '__main__':
    unittest.main()
