import json
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode

import publisher_press as p

TODAY=date(2026,12,28)
BASE='https://assets.platform.onetimessquare.com/ots/public/'
HUB=('<h1>Press</h1><p>'+p.RIGHTS+'</p><p>'+p.OWNER+'</p>').encode()

def page(rows):
    records=[]; links=[]
    for url,title,day,link in rows:
        fields={'title':title,'description':'The official recorded preparations for the ball drop.','date':day,'url':url,'format':'MOV','size':'25 MB'}
        item={}
        for k,val in fields.items():
            item[k]=len(records);records.append(val)
        records.append(item)
        if link:
            href='/new-years-eve-ball/press/preview?'+urlencode({'asset':url,'returnTo':'/new-years-eve-ball/press/b-roll'})
            links.append('<a data-analytics-target="'+url+'" data-analytics-context="ball-press-videos" href="'+href.replace('&','&amp;')+'">preview</a>')
    return (''.join(links)+'<script type="application/json" id="__NUXT_DATA__">'+json.dumps(records)+'</script>').encode()

class PublisherPressTests(unittest.TestCase):
    def test_exact_public_current_index_matches_only(self):
        data=page([
            (BASE+'2027_crystal.mov','Waterford Crystal B Roll','2026-12-27',True),
            (BASE+'2027_confetti.mov','Confetti Test','2026-12-29',True),
            (BASE+'2025_wishing.mov','Wishing Wall','2025-12-27',True),
            ('https://assets.platform.onetimessquare.com/private/secret.mov','Good Riddance','2026-12-27',True),
            ('https://evil.example/suspect.mov','Numeral Installation','2026-12-27',True),
            (BASE+'not_linked.mov','Numeral Installation','2026-12-27',False),
            (BASE+'unlicensed_audio.mov','Concert at the Wishing Wall','2026-12-27',True),
        ])
        found=p.times_square(HUB,data,today=TODAY)
        self.assertEqual(len(found),1)
        self.assertEqual(found[0]['direct_asset_url'],BASE+'2027_crystal.mov')
        self.assertFalse(found[0]['render_eligible'])
        self.assertTrue(found[0]['discovery_only'])
        self.assertNotIn('source_url',found[0]) # never a production media entry
        with self.assertRaises(ValueError):
            p.times_square(b'<p>News press hub with no current rights.</p>',data,today=TODAY)

    def test_exact_host_and_public_path_only(self):
        for url in (BASE+'../foo.mov',BASE+'%2e%2e/foo.mov',BASE+'file.mov?token=abc',
                    BASE+'%2ffile.mov','https://assets.platform.onetimessquare.com.evil.org/ots/public/foo.mov'):
            self.assertFalse(p.safe_direct_mov(url))
        self.assertTrue(p.safe_direct_mov(BASE+'Numeral%20Arrival_B-Roll.mov'))

    def test_research_never_downloads_media(self):
        pages={p.PRESS:HUB,p.BROLL:page([(BASE+'crystal.mov','Crystal B Roll','2026-12-27',True)]),
            p.BERLINALE:b'<p>late January 2027 to request access data. Rough cuts from selected events.</p>',
            p.GRIEF_FEST:b'<p>Grief Fest 2026 December 24, 2026 through January 3, 2027 official video announcement</p>'}
        class Hold(Exception):pass
        class Wait(Exception):pass
        calls=[]
        def get(url,**kw):
            calls.append(url)
            return pages[url],url,'text/html; charset=utf-8'
        result=p.discover(SimpleNamespace(http=get,Hold=Hold,Wait=Wait),today=TODAY)
        self.assertEqual(calls,list(pages))
        self.assertEqual(result['render_eligible_count'],0)
        self.assertEqual(len(result['sources']),3)
        self.assertTrue(all(s['render_eligible'] is False for s in result['sources']))
        self.assertFalse(result['blockers'])
