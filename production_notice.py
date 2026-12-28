"""One direct Telegram alert per actual failed production attempt."""
import json
import os
import re
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen

def classify(state, started, stage):
    if stage=='delivery':
        return 'A draft rendered, but Telegram delivery or its checks failed.'
    if stage=='tests':
        return 'Worker verification failed before production.'
    if stage=='configuration':
        return 'Production configuration check failed.'
    if stage!='production':
        return 'Runner setup or checkpoint/artifact step failed; inspect the run.'
    run=state.get('last_run',{})
    try:
        if datetime.fromisoformat(run['started_at'])<datetime.fromisoformat(started):
            return 'Production stopped before a current queue report was written.'
    except (ValueError,TypeError,KeyError):
        return 'Production stopped before a current queue report was written.'
    diag=run.get('local_fallback_diagnostics',{})
    attempted=int(run.get('attempted',0))
    if not attempted and run.get('local_fallback')=='no_review_ready_source':
        n=int(diag.get('search_filtered',0))
        return f'No footage passed the source checks ({n} search matches rejected). No draft was sent.'
    reasons=[]
    for ident in run.get('attempted_ids',[])[:5]:
        blocker=str(state.get('jobs',{}).get(ident,{}).get('blocker','')).lower()
        for needle,label in [('speech','speech integrity'),('framing','framing'),('rights','source rights'),('source','source availability or match'),('audio','audio integrity'),('quota','free quota'),('media command','media processing'),('editorial','editorial quality')]:
            if needle in blocker:
                reasons.append(label);break
    if reasons:
        return f'{attempted} candidate(s) did not pass: '+', '.join(dict.fromkeys(reasons))+'.'
    return f'Production failed after {attempted} candidate attempt(s). Inspect the run for the exact blocker.'


def message(stage,state,started,number,attempt,link,autorun):
    reason=classify(state,started,stage)
    continuation='Automatic recovery remains enabled.' if autorun!='0' else 'Automatic continuation is paused.'
    return f'❌ ZENTR Pulse production #{number} (attempt {attempt}) FAILED\n{reason}\n{continuation}\n{link}'


def send(text,token,chat):
    if not token or not chat:raise RuntimeError('Telegram notification configuration missing')
    try:
        with urlopen(f'https://api.telegram.org/bot{token}/getMe',timeout=15) as response:
            bot=json.load(response)['result']
        names=[re.sub(r'[^a-z0-9]','',str(bot.get(k,'')).lower()) for k in ('first_name','username')]
        if not any('zentrdisplay' in x for x in names):raise RuntimeError()
        body=json.dumps({'chat_id':chat,'text':text,'disable_web_page_preview':True}).encode()
        request=Request(f'https://api.telegram.org/bot{token}/sendMessage',data=body,headers={'Content-Type':'application/json'})
        with urlopen(request,timeout=15) as response:
            result=json.load(response)
        if not result.get('ok') or not result.get('result',{}).get('message_id'):raise RuntimeError()
        print('Telegram production failure notice delivered.')
    except Exception:
        raise SystemExit('Telegram production failure notice could not be confirmed; inspect the run.') from None


if __name__=='__main__':
    state={}
    try:state=json.loads(Path('state/queue.json').read_text())
    except (OSError,ValueError):pass
    try:started=Path('state/production-start.txt').read_text().strip()
    except OSError:started=''
    stage=next((key for key in ('tests','configuration','production','delivery') if os.getenv('STEP_'+key.upper())=='failure'),'setup/checkpoint')
    text=message(stage,state,started,os.getenv('RUN_NUMBER','?'),os.getenv('RUN_ATTEMPT','?'),os.getenv('RUN_LINK',''),os.getenv('AUTORUN','1'))
    send(text,os.getenv('TELEGRAM_BOT_TOKEN',''),os.getenv('TELEGRAM_CHAT_ID',''))
