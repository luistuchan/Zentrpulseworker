import unittest,datetime as dt,tempfile,pathlib
from unittest.mock import patch
import film_press_inventory as p
NOW=dt.datetime(2026,12,28,tzinfo=dt.timezone.utc)
FX=pathlib.Path(__file__).parent/'fixtures'
INDEX=(FX/'film_press_index.html').read_bytes()
ARTICLE=(FX/'film_press_article.html').read_bytes()
BLENDER=(FX/'blender_blog.html').read_bytes()
ALLOW=b'User-agent: *\nDisallow: /protected/\n'
DENY=b'User-agent: *\nDisallow: /\n'
TERMS=b'<p>Unless otherwise notified, Creative Commons Attribution 4.0.</p>'
class TestPress(unittest.TestCase):
    def fake(self,blender_robots=DENY,fi_robots=ALLOW):
        calls=[]
        def fetch(url,**kw):
            calls.append(url)
            if url==p.FI+'/robots.txt':return fi_robots
            if url==p.BLENDER+'/robots.txt':return blender_robots
            if url==p.FI_INDEX:return INDEX
            if url==p.FI+'/press-releases/director-honored/':return b'<h1>Director honored at future film award</h1>'
            if url==p.FI+'/press-releases/award-nominations/':return ARTICLE
            if url==p.BLENDER_BLOG:return BLENDER
            if url==p.BLENDER_TERMS:return TERMS
            raise AssertionError('Unexpected URL '+url)
        return p.discover(fetch=fetch,now=NOW),calls
    def test_current_pdf_only(self):
        result,calls=self.fake();self.assertEqual(len(result['sources']),2);self.assertEqual(result['render_eligible_count'],0)
        self.assertTrue(all(x['listed_assets']==['PDF'] for x in result['sources']))
        self.assertTrue(all(not x['render_eligible'] for x in result['sources']))
        self.assertTrue(all(x.startswith((p.FI,p.BLENDER)) for x in calls));self.assertFalse(any(x.endswith(('.pdf','.mp4')) for x in calls))
    def test_frame_view_only(self):
        result,_=self.fake();self.assertIn('Frame.io viewing link',result['sources'][1]['article_link_types'])
    def test_robots_block(self):
        result,calls=self.fake();self.assertNotIn(p.BLENDER_BLOG,calls);self.assertNotIn(p.BLENDER_TERMS,calls)
    def test_malformed_robots_fail_closed(self):
        result,calls=self.fake(fi_robots=b'<html>forbidden</html>');self.assertNotIn(p.FI_INDEX,calls);self.assertFalse(result['sources'])
    def test_unknown_robots_fail_closed(self):
        result,calls=self.fake(fi_robots=b'');self.assertNotIn(p.FI_INDEX,calls)
    def test_robots_rate_limit(self):
        result,calls=self.fake(fi_robots=b'User-agent: *\nCrawl-delay: 10\n');self.assertNotIn(p.FI_INDEX,calls)
    def test_blender_metadata_if_allowed(self):
        result,calls=self.fake(blender_robots=ALLOW);rows=[x for x in result['sources'] if x['publisher']=='Blender Studio'];self.assertEqual(len(rows),1);self.assertFalse(rows[0]['render_eligible'])
    def test_missing_licence_rejects(self):
        with self.assertRaises(p.Hold):p.blender_blog(BLENDER,b'<p>No rights found</p>',NOW)
    def test_redirect_rejected(self):
        with self.assertRaises(p.Hold):p.NoRedirect().redirect_request(None,None,None,None,None,None)
    def test_strict_urls(self):
        for x in ('https://evil.invalid/press-releases/foo/','https://www.filmindependent.org/press-releases/a.mp4','https://www.filmindependent.org/press-releases/good-name/?file=audio','https://www.filmindependent.org@evil.invalid/press-releases/good-name/'):
            self.assertFalse(p.permitted_url(x))
    def test_cache_six_hours(self):
        class API:
            OUTPUT=pathlib.Path('/tmp');atomic_json=lambda *x:None
        state={'film_press_inventory':{'version':p.VERSION,'checked_at':100, 'sources':[]}}
        with patch.object(p.time,'time',return_value=100+p.TTL-1),patch.object(p,'discover') as d:
            p.refresh(state,API,[]);d.assert_not_called()
        with patch.object(p.time,'time',return_value=100+p.TTL),patch.object(p,'discover',return_value={'sources':[]}) as d:
            p.refresh(state,API,[]);d.assert_called_once()
if __name__=='__main__':unittest.main()
