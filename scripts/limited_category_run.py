"""One explicitly authorized test: current culture and music only."""
import hashlib
import os
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import worker as w
import press_story
import clipper
import final_editor
import public_media

TARGETS = {
    'culture':'times-square-2027-numeral-installation',
    'music':'vibralizer-current-release-dec2026',
}
TECHNICAL_RETRY = {
    'culture': ('58984034d26d9cef', 'Press narration exceeds reviewed scene bounds'),
    'music': ('662c1cf51981da14', 'Framing gate: persistent black matte; rerender or replace footage'),
}
def retryable(prior, category, group, url, previous_run):
    job_id, blocker = TECHNICAL_RETRY[category]
    return (prior.get('id') == job_id and prior.get('editorial_category') == category
            and prior.get('status') == 'HOLD' and prior.get('blocker') == blocker
            and prior.get('attempts') == 1 and not prior.get('video_sha256') and not prior.get('completed_at')
            and prior.get('media', {}).get('source_group') == group
            and prior.get('media', {}).get('source_url') == url
            and job_id in previous_run.get('attempted_ids', [])
            and job_id not in previous_run.get('completed_ids', []))
def main():
    if os.getenv('PULSE_FINAL_EDITOR_REQUIRED')!='1':
        raise w.Hold('Final editor must be enabled')
    w.STATE.mkdir(exist_ok=True)
    state=w.load(w.STATE/'queue.json',{})
    if state.get('schema_version')!=w.SCHEMA_VERSION or not isinstance(state.get('jobs'),dict):
        raise w.Hold('Authoritative queue required')
    previous_run=state.get('last_run',{})
    state['last_run']=w.new_run()
    info=state['last_run'];budget=w.Budget(state);results=[]
    for category,group in TARGETS.items():
        records=[r for r in press_story.catalog() if r['curated_category']==category and r['source_group']==group]
        if len(records)!=1: raise w.Hold('Expected exactly one independently reviewed recipe')
        media=records[0];url=media['source_url']
        prior_jobs=[j for j in state['jobs'].values() if j.get('media',{}).get('source_group')==group or j.get('media',{}).get('source_url')==url]
        if len(prior_jobs)!=1 or not retryable(prior_jobs[0],category,group,url,previous_run):
            results.append({'category':category,'status':'SKIPPED','reason':'Not the exact prior uncompleted technical failure; no duplicate or editorial retry'})
            continue
        prior=prior_jobs[0]
        if not public_media.fresh_source(media) or w.local_fallback_rejection_reason(media,''):
            results.append({'category':category,'status':'HOLD','reason':'Source freshness or eligibility failed'})
            continue
        jid=hashlib.sha256(('local-fallback:'+url).encode()).hexdigest()[:16]
        job={'id':jid,'title':media['title'],'category':'local_fallback','content_type':press_story.CONTENT_TYPE,
             'editorial_category':category,'status':'PRODUCING','attempts':2,'last_attempt_at':w.now(),
             'recovery_reason':prior['blocker'],
             'created_at':prior.get('created_at',w.now()),'media':{**media,'rights_confirmed':True,'rights_note':'Provider item-level reuse license; human review required'},
             'editorial_checked_version':clipper.EDITORIAL_GATE_VERSION}
        if not clipper.editorial_allowed(job): raise w.Hold('Current editorial policy vetoed selected recipe')
        state['jobs'][jid]=job;info['attempted_ids'].append(jid);w.atomic_json(w.STATE/'queue.json',state)
        folder=w.OUTPUT/jid
        try:
            out=press_story.render(job,30,api=w,budget=budget)
            review=w.load(folder/'review.json',{})
            if job.get('status')!='REVIEW_REQUIRED' or not out.is_file() or review.get('video_sha256')!=w.digest(out):
                raise w.Hold('No matching review-ready MP4')
            final_editor.review_export(job,folder/'review.json',out,budget,w)
            review=w.load(folder/'review.json',{})
            if review.get('editorial_category')!=category or not final_editor.verified(review):
                raise w.Hold('Category or final video review mismatch')
            info['completed_ids'].append(jid)
        except w.Wait as exc:
            job.update(status='WAITING',blocker=str(exc))
        except w.Hold as exc:
            job.update(status='HOLD',blocker=str(exc))
        except Exception as exc:
            job.update(status='FAILED',blocker='Limited run error: '+type(exc).__name__)
        finally:
            if jid not in info['completed_ids'] and (folder/'review.json').is_file():
                (folder/'review.json').rename(folder/'review.held.json')
            info.update(attempted=len(info['attempted_ids']),completed=len(info['completed_ids']),finished_at=w.now())
            w.atomic_json(w.STATE/'queue.json',state)
            results.append({'category':category,'job_id':jid,'status':job['status'],'reason':job.get('blocker','')})
            print(category+': '+job['status']+' '+str(job.get('blocker','')),flush=True)
    w.atomic_json(w.OUTPUT/'limited-category-results.json',results)
    (w.OUTPUT/'status.md').write_text('# Limited culture and music run\n\n'+'\n'.join(f"- {r['category']}: {r['status']} {r['reason']}" for r in results)+'\n')
    return 0 if len(info['completed_ids'])==len(TARGETS) else 2
if __name__=='__main__':sys.exit(main())
