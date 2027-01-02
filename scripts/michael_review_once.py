"""One owner-authorized bounded music test, retrying the exact speech-integrity hold only."""
import hashlib
import os
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import worker as w
import press_story
import clipper
import final_editor
import public_media

CATEGORY = 'music'
GROUP = 'vibralizer-current-release-dec2026'
JOB_ID = '662c1cf51981da14'
PRIOR_BLOCKER = 'Final speech integrity: missing or mismatched words at 4.66s; reject draft rather than deliver'

def eligible(prior, previous, media):
    return (prior.get('id') == JOB_ID and prior.get('editorial_category') == CATEGORY
            and prior.get('status') == 'HOLD' and prior.get('attempts') == 3
            and prior.get('blocker') == PRIOR_BLOCKER
            and not prior.get('video_sha256') and not prior.get('completed_at')
            and prior.get('media', {}).get('source_group') == GROUP
            and prior.get('media', {}).get('source_url') == media['source_url']
            and JOB_ID in previous.get('attempted_ids', [])
            and JOB_ID not in previous.get('completed_ids', [])
            and hashlib.sha256(('local-fallback:'+media['source_url']).encode()).hexdigest()[:16] == JOB_ID)

def main():
    if os.getenv('PULSE_FINAL_EDITOR_REQUIRED') != '1' or os.getenv('PULSE_OFFLINE_TTS_VOICE') != 'am_michael':
        raise w.Hold('The final editor and owner-selected Michael fallback are required')
    if os.getenv('FREE_TIER_CONFIRMED') != '1':
        raise w.Hold('Confirmed free-tier Gemini access required')
    w.STATE.mkdir(exist_ok=True)
    state=w.load(w.STATE/'queue.json', {})
    if state.get('schema_version') != w.SCHEMA_VERSION or not isinstance(state.get('jobs'),dict):
        raise w.Hold('Authoritative queue required')
    records=[r for r in press_story.catalog() if r['curated_category']==CATEGORY and r['source_group']==GROUP]
    if len(records)!=1: raise w.Hold('Expected exactly one independently reviewed recipe')
    media=records[0]
    prior_jobs=[j for j in state['jobs'].values() if j.get('media',{}).get('source_group')==GROUP or j.get('media',{}).get('source_url')==media['source_url']]
    if len(prior_jobs)!=1 or not eligible(prior_jobs[0],state.get('last_run',{}),media):
        raise w.Hold('Not the exact uncompleted technical failure; refuse duplicate or editorial retry')
    prior=prior_jobs[0]
    if not public_media.fresh_source(media) or w.local_fallback_rejection_reason(media,''):
        raise w.Hold('Source freshness or eligibility failed')
    # Reject any existing delivery receipt for the exact job, including uncertain sends.
    if any(JOB_ID in str(key) or receipt.get('job_id')==JOB_ID
           for key,receipt in state.get('telegram_deliveries',{}).items() if isinstance(receipt,dict)):
        raise w.Hold('Existing delivery receipt for candidate; no repeat')
    budget=w.Budget(state)
    state['last_run']=w.new_run()
    info=state['last_run']
    job={'id':JOB_ID,'title':media['title'],'category':'local_fallback','content_type':press_story.CONTENT_TYPE,
         'editorial_category':CATEGORY,'status':'PRODUCING','attempts':4,'last_attempt_at':w.now(),
         'recovery_reason':PRIOR_BLOCKER,'created_at':prior.get('created_at',w.now()),
         'media':{**media,'rights_confirmed':True,'rights_note':'Provider item-level reuse license; human review required'},
         'editorial_checked_version':clipper.EDITORIAL_GATE_VERSION}
    if not clipper.editorial_allowed(job): raise w.Hold('Current editorial policy vetoed candidate')
    state['jobs'][JOB_ID]=job;info['attempted_ids'].append(JOB_ID);w.atomic_json(w.STATE/'queue.json',state)
    folder=w.OUTPUT/JOB_ID
    try:
        out=press_story.render(job,30,api=w,budget=budget)
        review=w.load(folder/'review.json',{})
        if job.get('status')!='REVIEW_REQUIRED' or not out.is_file() or review.get('video_sha256')!=w.digest(out):
            raise w.Hold('No matching review-ready MP4')
        final_editor.review_export(job,folder/'review.json',out,budget,w)
        review=w.load(folder/'review.json',{})
        if review.get('editorial_category')!=CATEGORY or not final_editor.verified(review):
            raise w.Hold('Category or final video review mismatch')
        info['completed_ids'].append(JOB_ID)
    except w.Wait as exc:
        job.update(status='WAITING',blocker=str(exc))
    except w.Hold as exc:
        job.update(status='HOLD',blocker=str(exc))
    except Exception as exc:
        job.update(status='FAILED',blocker='Bounded test error: '+type(exc).__name__)
    finally:
        if JOB_ID not in info['completed_ids']:
            job.pop('completed_at',None);job.pop('video_sha256',None)
            if (folder/'review.json').is_file(): (folder/'review.json').rename(folder/'review.held.json')
        info.update(attempted=len(info['attempted_ids']),completed=len(info['completed_ids']),finished_at=w.now())
        w.atomic_json(w.STATE/'queue.json',state)
        w.OUTPUT.mkdir(exist_ok=True)
        result={'category':CATEGORY,'job_id':JOB_ID,'status':job['status'],'reason':job.get('blocker',''),'tts_calls':budget.run_counts['tts'],'local_tts_calls':budget.run_counts['local_tts']}
        w.atomic_json(w.OUTPUT/'michael-review-result.json',result)
        (w.OUTPUT/'status.md').write_text('# One bounded Michael fallback test\n\n'+str(result)+'\n')
        print(CATEGORY+': '+job['status']+' '+str(job.get('blocker','')),flush=True)
    return 0 if info['completed_ids']==[JOB_ID] else 2

if __name__=='__main__': sys.exit(main())
