"""Current content rules: a new upload never revives an old source."""
from datetime import date, datetime, timedelta, timezone
import tempfile
import time
from pathlib import Path
import unittest
from unittest.mock import patch
import urllib.parse

import clipper
import public_media as p
import telegram_delivery as tg
from test_worker import w
from test_local_fallback import media, state


def day(age=0):
    return (datetime.now(timezone.utc).date()-timedelta(days=age)).isoformat()


class RecentEditorialPolicyTests(unittest.TestCase):
    def test_content_age_boundaries_and_upload_is_not_source_date(self):
        self.assertTrue(p.fresh_source(media(source_content_date=day(30))))
        self.assertTrue(p.fresh_source(media(source_content_date=day(90))))
        for fields in ({'source_content_date':day(91)}, {'source_content_date':'1920'},
                       {'source_content_date':'1920-03-11','uploaded_at':day()},
                       {'source_content_date':None,'uploaded_at':day()},
                       {'source_content_date':day(-1)},
                       {'source_date_basis':'uploaded_at'}, {'title':'Archival footage of an old event'}):
            self.assertFalse(p.fresh_source(media(**fields)),fields)
        self.assertLess(p.source_priority(media(source_content_date=day(1))),
                        p.source_priority(media(source_content_date=day(31))))

    def test_recent_authentic_creator_reaction_is_eligible_but_not_gameplay(self):
        recent=media(title='Creator reaction after winning the challenge', description='Creator reaction interview about winning the challenge.')
        self.assertTrue(w.local_fallback_eligible(recent,'creator reaction'))
        self.assertFalse(w.local_fallback_eligible({**recent,'title':'Creator gameplay reaction compilation'},'creator reaction'))
        self.assertFalse(w.local_fallback_eligible({**recent,'title':'Official music video'},'creator reaction'))

    def test_actual_historical_catalog_entries_cannot_enter_live_production(self):
        old=[r for r in p.dvids_catalog() if r.get('recorded_on')=='1920']
        self.assertEqual(len(old),2)
        s=state()
        for i,r in enumerate(old):
            s['jobs'][str(i)]={'id':str(i),'category':'local_fallback',
                'content_type':'verified_action_story','status':'WAITING','attempts':1,'media':r}
        s['local_source_bank']=[{'media':r,'query':''} for r in old]
        with tempfile.TemporaryDirectory() as folder, patch.object(w,'STATE',Path(folder)), \
             patch.object(p,'dvids_catalog',return_value=old), patch('press_story.catalog',return_value=[]), patch.object(p,'discover',return_value=iter([])), \
             patch.object(w,'http') as http, patch('action_story.render') as render:
            w.produce_local_fallback(s,30,time.monotonic()+30,api=w)
            http.assert_not_called()
            render.assert_not_called()
        self.assertEqual(s['last_run']['attempted_ids'],[])
        self.assertEqual(s['local_source_bank'],[])
        self.assertTrue(all(j['status']=='HOLD' and j['blocker']==w.STALE_FOOTAGE for j in s['jobs'].values()))

    def test_archive_queries_original_date_not_recent_upload_and_checks_item_date(self):
        search={'response':{'docs':[{'identifier':'fake','title':'Funny interview'},
                                    {'identifier':'real','title':'Funny interview'}]}}
        def item(date):
            return {'metadata':{'title':'Funny interview','date':date,
                'publicdate':day(), 'licenseurl':'https://creativecommons.org/licenses/by/4.0/'},
                'files':[{'name':'clip.mp4','size':'100'}]}
        with patch.object(w,'json_http',side_effect=[search,item('1920-01-01'),item(day(2))]) as http:
            records=list(p.archive('funny interview',w,recent_only=True))
        query=urllib.parse.parse_qs(urllib.parse.urlsplit(http.call_args_list[0].args[0]).query)
        self.assertIn('date:[',query['q'][0])
        self.assertEqual(query['sort[]'],['date desc'])
        self.assertEqual(len(records),1)
        self.assertIn('/real/',records[0]['source_url'])
        self.assertTrue(p.fresh_source(records[0]))

    def test_peertube_recent_constraints_before_cap_with_independent_detail_check(self):
        uid='12345678-1234-1234-1234-123456789abc'
        valid={'url':'https://video.example/w/abc','uuid':uid,'duration':60,
            'name':'Creator reaction interview','language':'en','originallyPublishedAt':day(3),
            'licence':{'id':1}}
        risky={**valid,'name':'Kids Funny Cartoon Songs and Nursery Rhymes'}
        detail={'name':valid['name'],'originallyPublishedAt':day(3),'language':'en','licence':{'id':1},
            'downloadEnabled':True,'files':[{'fileUrl':'https://video.example/clip.mp4','size':2000}]}
        with patch.object(w,'json_http',side_effect=[{'data':[risky,valid]},detail]) as request:
            records=list(p.peertube('creator reaction',w,recent_only=True))
        params=urllib.parse.parse_qs(urllib.parse.urlsplit(request.call_args_list[0].args[0]).query)
        self.assertIn('originallyPublishedStartDate',params)
        self.assertIn('startDate',params)
        self.assertEqual(params['licenceOneOf'],['1'])
        self.assertEqual(len(records),1)
        self.assertEqual(request.call_count,2) # no detail fetch for music/repost
        for rejected in ({**detail,'originallyPublishedAt':'1920-01-01'},
                         {**detail,'description':'Music by a commercial artist'},
                         {**detail,'licence':{'id':3}}):
            with patch.object(w,'json_http',side_effect=[{'data':[valid]},rejected]):
                self.assertEqual(list(p.peertube('creator reaction',w,recent_only=True)),[])
        self.assertFalse(p.known_soundtrack_or_repost('Musician interview about writing songs'))

    def test_auto_stock_only_and_undated_story_rejected_before_planning(self):
        current={'id':'x','title':'New science discovery','category':'science',
                 'content_type':'explainer','discovered_at':w.now(),'source_published_at':w.now()}
        self.assertTrue(w.primary_footage_required(current))
        with patch.object(w,'collect_sources') as collect:
            with self.assertRaisesRegex(w.Hold,'actual subject footage'):
                w.process(current,None,30)
            collect.assert_not_called()
        self.assertEqual(w.production_freshness_blocker({**current,'source_published_at':None}),w.STALE_STORY)

    def test_delivery_refuses_stale_newly_restored_review_even_on_current_gate(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            video=root/'draft'/'video.mp4';video.parent.mkdir();video.write_bytes(b'fixture')
            w.atomic_json(video.parent/'review.json',{'job_id':'old','status':'REVIEW_REQUIRED',
                'video_sha256':w.digest(video),'editorial_gate_version':w.EDITORIAL_GATE_VERSION,
                'automated_editorial_check':{'pass':True,'issues':[]}})
            s={'jobs':{'old':{'category':'local_fallback','media':media(source_content_date='1920-01-01')}}}
            with patch.dict('os.environ',{'TELEGRAM_BOT_TOKEN':'1:test','TELEGRAM_CHAT_ID':'2'}), \
                 patch.object(tg.w,'OUTPUT',root),patch.object(tg,'upload') as upload:
                with self.assertRaises(tg.w.Hold): tg.deliver(s)
                upload.assert_not_called()


class WatchdogContinuationTests(unittest.TestCase):
    def test_isolated_failure_continues_but_repeated_failure_and_pending_run_do_not(self):
        import os, subprocess, json, shutil
        if not shutil.which('jq') or not shutil.which('bash'):
            self.skipTest('GitHub runner shell dependencies not installed locally')
        workflow=(Path(__file__).resolve().parents[1]/'.github/workflows/pulse.yml').read_text()
        body=workflow.split('      - name: Continue autonomous production',1)[1].split('        run: |\n',1)[1]
        script='\n'.join(line[10:] for line in body.splitlines())
        created=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            fake=root/'gh'
            fake.write_text("""#!/usr/bin/env python3
import os,sys
args=sys.argv[1:]
if args[:2]==['repo','view']: print('PUBLIC')
elif args[0]=='api': print(os.environ.get('MOCK_HEAD','new'))
elif args[:2]==['run','list']:
    print(os.environ['MOCK_RUNS'] if 'conclusion' in args[args.index('--json')+1] else os.environ.get('MOCK_PENDING','0'))
elif args[:2]==['workflow','run']:
    with open(os.environ['MOCK_SENT'],'a') as f: f.write('dispatch\n')
else: raise SystemExit(2)
""".replace("dispatch\n')","dispatch\\n')"))
            fake.chmod(0o755)
            sent=root/'dispatch'
            base={**os.environ,'PATH':str(root)+':'+os.environ['PATH'],'GITHUB_REF':'refs/heads/main',
                  'GITHUB_RUN_ID':'401','GITHUB_SHA':'new','GITHUB_REPOSITORY':'test/repo',
                  'AUTORUN':'1','GAMEPLAY_URL':'','PREVIOUS_RESULT':'failure','MOCK_SENT':str(sent)}
            def run(records,pending='0',head='new'):
                sent.unlink(missing_ok=True)
                result=subprocess.run(['bash','-c',script],env={**base,'MOCK_RUNS':json.dumps(records),
                    'MOCK_PENDING':pending,'MOCK_HEAD':head},capture_output=True,text=True)
                self.assertEqual(result.returncode,0,result.stderr)
                return sent.exists()
            self.assertTrue(run([]))
            self.assertFalse(run([{'databaseId':400,'status':'completed','conclusion':'failure','createdAt':created}]))
            self.assertFalse(run([],pending='1'))
            self.assertFalse(run([],head='other'))
            self.assertTrue(run([{'databaseId':401,'status':'completed','conclusion':'failure','createdAt':created}]))
