import unittest
from datetime import date
from unittest.mock import Mock, patch
import dvids_sports as d

URL=d.SEED_PAGES[0]
FILE='https://d34w7g4gy10iej.cloudfront.net/video/2612/DOD_112219090/DOD_112219090.mp4'
DAY=date(2026,12,28)

def page(title='127th Army-Navy Game B-Roll', description='U.S. cadets play football. No Audio.', day='12.12.2026', rights='PUBLIC DOMAIN', url=URL, ident='1033325'):
    return f'''<meta property="og:title" content="{title}"><meta property="og:description" content="{description}"><meta property="og:url" content="{url}"><video><source src="{FILE}" type="video/mp4"></video><table><tr><td>Date Taken:</td><td>{day}</td></tr><tr><td>Video ID:</td><td>{ident}</td></tr><tr><td>Filename:</td><td>DOD_112219090</td></tr></table><h4 class="public-domain">{rights}</h4>'''.encode()

class SportsSources(unittest.TestCase):
    def test_real_source_but_no_audio_evidence_never_downloaded(self):
        self.assertEqual(d.parse_item(URL,page(title='Army-Navy football game B-Roll',description='Cadets play football.'),today=DAY)['audio_status'],'audio_unverified_do_not_fetch')
        r=d.parse_item(URL,page(title='Army-Navy football game B-Roll'),today=DAY)
        self.assertEqual(r['audio_status'],'source_silent_metadata_review_required')
        self.assertFalse(r['production_eligible'])
        self.assertEqual(r['source_urls'],[FILE])
    def test_title_actual_army_navy_game_and_excluded_fitness(self):
        # The real source title implies the well-known football matchup, even
        # if the word football only appears in its description.
        self.assertFalse(d.sport_action('Army-Navy football pep rally','Football team wins'))
        self.assertFalse(d.sport_action('Army-Navy physical training competition','Football game'))
        self.assertFalse(d.sport_action('Guardian Strike Lanes No Audio','Athletic competition'))
    def test_explicit_rights_stale_and_identity_gates(self):
        base={'title':'Army-Navy football game B-Roll'}
        self.assertIsNone(d.parse_item(URL,page(**base,day='11.12.2026'),today=DAY))
        self.assertIsNone(d.parse_item(URL,page(**base,ident='123'),today=DAY))
        self.assertEqual(d.parse_item(URL,page(**base,rights='COPYRIGHTED'),today=DAY)['audio_status'],'rights_or_source_unverified')
        self.assertEqual(d.parse_item(URL,page(**base,description='No Audio? click to unmute'),today=DAY)['audio_status'],'audio_unverified_do_not_fetch')
        self.assertEqual(d.parse_item(URL,page(**base,description='No audio. Background music by others.'),today=DAY)['audio_status'],'audio_unverified_do_not_fetch')
    def test_scan_only_requests_official_metadata(self):
        api=Mock(); api.Hold=type('Hold',(Exception,),{}); api.Wait=type('Wait',(Exception,),{})
        xml=f'<rss><channel><item><title>Army-Navy football game</title><link>{URL}</link></item><item><title>Basketball game</title><link>https://bad.test/video/123/test</link></item></channel></rss>'.encode()
        api.http.side_effect=lambda u,**k:(xml,u,'application/xml') if u==d.RSS else (page(title='Army-Navy football game B-Roll'),u,'text/html')
        with patch.dict('os.environ',{'DVIDS_API_KEY':''}): report=d.scan(api,today=DAY,seed_pages=())
        self.assertEqual([c.args[0] for c in api.http.call_args_list],[d.RSS,URL])
        self.assertEqual(report['feed_status'],'checked'); self.assertEqual(len(report['items']),1)
        self.assertFalse(report['items'][0]['production_eligible'])
        api.json_http.assert_not_called()

if __name__=='__main__': unittest.main()
