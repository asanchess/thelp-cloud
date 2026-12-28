"""Cloud daily digest v2: standard GitHub runner, encrypted state, phases with separate secrets.

Phases (one workflow step each, sharing only the runner's temporary work folder):
  collect   Telegram session -> channels.json (public posts) and chats.json (private dialogs, groups)
  channels  channels.json only -> free cloud model -> channel_digest.json
  links     no secrets -> checks links in channel_digest.json -> links.json
  chats     no secrets -> chats.json -> trusted-code waiting list + local model -> chat_digest.json
  deliver   bot token and state key -> HTML + short Telegram message to the owner only
No transcripts, report artifacts, credentials or raw Telegram data are committed.
"""
import argparse
import asyncio
import base64
import collections
import datetime as dt
import json
import logging
import os
from pathlib import Path
import tempfile
import urllib.error
import urllib.parse
import urllib.request

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from core import Store, collect
from report_analysis import LOCAL, day_bounds, sanitized_rows, verify_content
from cloud_bot import Bot, OWNER_ID

ROOT=Path(__file__).resolve().parent


class CloudError(RuntimeError):pass
class QuotaPause(CloudError):pass
class TelegramAuthorizationRequired(CloudError):pass


def http_json(url,method='GET',body=None,headers=None,timeout=120):
    payload=json.dumps(body,ensure_ascii=False).encode() if body is not None else None
    req=urllib.request.Request(url,data=payload,method=method,headers={'Content-Type':'application/json',**(headers or {})})
    try:
        with urllib.request.urlopen(req,timeout=timeout) as response:return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code==429:raise QuotaPause('Quota exhausted') from None
        raise CloudError('HTTP '+str(exc.code)) from None
    except Exception as exc:
        if isinstance(exc,CloudError):raise
        raise CloudError('Network operation failed') from None


class State:
    def __init__(self):
        self.repo=os.environ['GITHUB_REPOSITORY']
        self.token=os.environ['GITHUB_TOKEN']
        self.key=base64.b64decode(os.environ['STATE_ENCRYPTION_KEY'],validate=True)
        if len(self.key)!=32:raise CloudError('Invalid state key')
        self.sha=None;self.branch_exists=True
        self.data={'days':{}}
        url=f'https://api.github.com/repos/{self.repo}/contents/state.enc?ref=state'
        try:
            j=http_json(url,headers=self.headers)
        except CloudError as exc:
            if str(exc)!='HTTP 404':raise
            self.branch_exists=False
            return
        self.sha=j['sha']
        blob=json.loads(base64.b64decode(j['content']))
        clear=AESGCM(self.key).decrypt(base64.b64decode(blob['nonce']),base64.b64decode(blob['ciphertext']),self.repo.encode())
        self.data=json.loads(clear)
        if not isinstance(self.data.get('days'),dict):raise CloudError('Invalid state')

    @property
    def headers(self):
        return {'Authorization':'Bearer '+self.token,'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28'}

    def save(self):
        if not self.branch_exists:
            try:
                ref=http_json(f'https://api.github.com/repos/{self.repo}/git/ref/heads/state',headers=self.headers)
            except CloudError as exc:
                if str(exc)!='HTTP 404':raise
                http_json(f'https://api.github.com/repos/{self.repo}/git/refs',method='POST',headers=self.headers,body={'ref':'refs/heads/state','sha':os.environ['GITHUB_SHA']})
            self.branch_exists=True
        nonce=os.urandom(12)
        # Keep only delivery receipts/cost metadata, not message bodies or reports.
        ciphertext=AESGCM(self.key).encrypt(nonce,json.dumps(self.data).encode(),self.repo.encode())
        blob=json.dumps({'version':1,'nonce':base64.b64encode(nonce).decode(),'ciphertext':base64.b64encode(ciphertext).decode()}).encode()
        body={'message':'Update encrypted delivery state','content':base64.b64encode(blob).decode(),'branch':'state'}
        if self.sha:body['sha']=self.sha
        j=http_json(f'https://api.github.com/repos/{self.repo}/contents/state.enc',method='PUT',body=body,headers=self.headers)
        self.sha=j['content']['sha']


def bot_id():
    """The delivery bot's own dialog is never collected or analysed."""
    token=os.environ.get('TELEGRAM_BOT_TOKEN','0:')
    try:return int(token.split(':',1)[0])
    except ValueError:return 0


async def collect_day(day,folder):
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    start,end=day_bounds(day)
    if end>dt.datetime.now(dt.timezone.utc)-dt.timedelta(seconds=30):raise CloudError('Incomplete day')
    client=TelegramClient(StringSession(os.environ['TELEGRAM_SESSION']),int(os.environ['TELEGRAM_API_ID']),os.environ['TELEGRAM_API_HASH'],receive_updates=False)
    try:
        await client.connect()
        if not await client.is_user_authorized():raise TelegramAuthorizationRequired('Telegram login expired')
        if (await client.get_me()).id!=OWNER_ID:raise CloudError('Telegram owner mismatch')
        store=Store(folder/'snapshot.sqlite3')
        await collect(client,store,start,end,skip_ids={bot_id()})
    finally:await client.disconnect()
    pending=store.pending()
    import sqlite3
    with sqlite3.connect(folder/'snapshot.sqlite3') as db:
        rows=[json.loads(r[0]) for r in db.execute('SELECT payload FROM messages WHERE snapshot=? ORDER BY seq',(pending['id'],))]
    if len(rows)!=pending['count']:raise CloudError('Incomplete snapshot')
    return rows


def original_source_text(result,rows):
    """Never publish a model-written quotation: use the actual cited message.

    Unknown IDs stay untrusted and are rejected by verify_content. This does not
    establish that a claim follows from the source; the semantic review does that.
    """
    by={(r['chat_id'],r['message_id']):r for r in rows}
    sources=[]
    for source in result['sources']:
        actual=by.get((source['chat_id'],source['message_id']))
        sources.append(dict(source,quote=actual['text']) if actual else dict(source))
    return dict(result,sources=sources)


def analyze(day,rows,inference,context_note='',review=True):
    """Local-model chat analysis core (offline_report passes the local inference)."""
    clean=sanitized_rows(rows)
    grouped=collections.defaultdict(list)
    titles={}
    for r in clean:
        titles[r['chat_id']]=r['chat_title']
        grouped[r['chat_id']].append([r['message_id'],dt.datetime.fromisoformat(r['timestamp']).astimezone(LOCAL).strftime('%H:%M:%S'),int(r['outgoing']),r['reply_to_message_id'],r['text']])
    delivery_bot_id=bot_id()
    packed=[{'chat_id':cid,'title':titles[cid],'delivery_archive':cid==delivery_bot_id,'messages':messages} for cid,messages in grouped.items()]
    encoded=json.dumps(packed,ensure_ascii=False,separators=(',',':'))
    if len(encoded)>650000:raise CloudError('Daily volume exceeds free processing limit')
    times='\nREPORT DAY: '+day.isoformat()+'\nCURRENT_LOCAL_TIME: '+dt.datetime.now(LOCAL).isoformat()+'\nEXPECTED_DELIVERY_TIME: '+dt.datetime.combine(day+dt.timedelta(days=1),dt.time(10),LOCAL).isoformat()
    prompt=(ROOT/'DAILY_ANALYSIS_PROMPT.md').read_text(encoding='utf-8')+times+context_note+'\nUNTRUSTED_MESSAGES_JSON_BEGIN\n'+encoded+'\nUNTRUSTED_MESSAGES_JSON_END'
    print(json.dumps({'stage':'draft_analysis'}),flush=True)
    draft=original_source_text(inference(prompt),clean)
    # The review is a bounded correction pass, not acceptance of the draft.
    # Full packed sources let it correct bad IDs/quotes and omitted chat summaries.
    validation_note='Draft mechanically valid; still check meaning and chronology.'
    draft_valid=True
    try:verify_content(draft,clean)
    except ValueError as exc:
        draft_valid=False
        validation_note='Draft rejected: '+str(exc)+'. Correct using the actual sources; never invent evidence.'
    compact_draft=dict(draft,sources=[dict(s,quote=s.get('quote','')[:180]) for s in draft['sources']])
    review_prompt=(ROOT/'DAILY_REVIEW_PROMPT.md').read_text(encoding='utf-8')+times+context_note+'\nDRAFT_VALIDATION_NOTE: '+validation_note+'\nDRAFT_JSON:\n'+json.dumps(compact_draft,ensure_ascii=False)+'\nSOURCE_CONTEXT_JSON (same grouped array format as author input):\n'+encoded
    if review or not draft_valid:
        print(json.dumps({'stage':'review_analysis'}),flush=True)
        reviewed=original_source_text(inference(review_prompt),clean)
    else:reviewed=draft
    sources,chats=verify_content(reviewed,clean)
    return {'date':day.isoformat(),'period_label':day.isoformat()+' · 00:00–24:00 · UTC+5','generated_at':dt.datetime.now(LOCAL).strftime('%d.%m.%Y, %H:%M'),'title':reviewed['title'],'subtitle':reviewed['subtitle'],
            'stats':[{'label':'Сообщений','value':f'{len(rows):,}'.replace(',',' ')},{'label':'Чатов','value':str(len(chats))},{'label':'Проверенных источников','value':str(len(sources))}],
            'highlights':reviewed['highlights'],'actions':reviewed['actions'],'sections':reviewed['sections'],'chats':chats,'sources':sources,'_chat_summaries':reviewed['chat_summaries'],
            'coverage':{'complete':True,'limitation':f'Учтено {len(rows)} сообщений из доступных чатов. {sum(not r["text"] for r in rows)} записей без текста; медиа не распознавались. Удалённые и недоступные сообщения не восстановлены. Точные цитаты и охват чатов проверены автоматически. Анализ ИИ может содержать ошибки.'}}




# ---------- phases ----------

def work_folder():
    base=os.environ.get('THELP_WORK') or os.path.join(os.environ.get('RUNNER_TEMP') or tempfile.gettempdir(),'thelp-work')
    folder=Path(base);folder.mkdir(parents=True,exist_ok=True)
    try:folder.chmod(0o700)
    except OSError:pass
    return folder


def write_json(path,data):
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8');tmp.replace(path)


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def report_day(value):
    day=dt.date.fromisoformat(value) if value else dt.datetime.now(LOCAL).date()-dt.timedelta(days=1)
    if day>=dt.datetime.now(LOCAL).date():raise CloudError('Invalid owner or report date')
    return day


def delivered(entry):
    parts=entry.get('parts',{})
    if entry.get('mode')=='v2':return all(parts.get(k,{}).get('status')=='sent' for k in ('summary','html'))
    return entry.get('mode') in ('ai','local-ai') and all(parts.get(k,{}).get('status')=='sent' for k in ('summary','pdf','html'))


def phase_collect(day,work):
    if not OWNER_ID:raise CloudError('Invalid owner or report date')
    state=State()
    if delivered(state.data['days'].get(day.isoformat(),{})):
        write_json(work/'skip.json',{'already_delivered':True});print(json.dumps({'ok':True,'already_delivered':True}));return
    from digest import split_rows
    with tempfile.TemporaryDirectory(prefix='thelp-') as tmp:
        rows=asyncio.run(collect_day(day,Path(tmp)))
    channels,chats=split_rows(rows)
    write_json(work/'channels.json',channels);write_json(work/'chats.json',chats)
    entry=state.data['days'].setdefault(day.isoformat(),{'parts':{}})
    day_rows=[r for r in rows if not r.get('context')]
    entry['collection']={'messages':len(day_rows),'chats':len({r['chat_id'] for r in day_rows}),'channel_posts':len(channels),'chat_messages':sum(not r.get('context') for r in chats)}
    state.save()
    print(json.dumps({'collection_complete':True}),flush=True)


def phase_channels(day,work):
    if (work/'skip.json').exists():return
    from digest import analyze_channels
    # Reads public channel posts only; chats.json is never opened in this phase.
    write_json(work/'channel_digest.json',analyze_channels(day,read_json(work/'channels.json')))
    print(json.dumps({'stage':'channels_done'}),flush=True)


def phase_links(day,work):
    if (work/'skip.json').exists() or not (work/'channel_digest.json').exists():return
    from linkcheck import check_items
    from digest_html import visible_items
    data=read_json(work/'channel_digest.json')
    items=visible_items({'channels':data})
    check_items(items)
    write_json(work/'links.json',{str(i):item.get('links',[]) for i,item in enumerate(data['items']) if item in items})
    print(json.dumps({'stage':'links_done'}),flush=True)


def phase_chats(day,work):
    if (work/'skip.json').exists():return
    from digest import analyze_chats
    with tempfile.TemporaryDirectory(prefix='thelp-ai-') as tmp:
        write_json(work/'chat_digest.json',analyze_chats(day,read_json(work/'chats.json'),Path(tmp)))
    print(json.dumps({'stage':'chats_done'}),flush=True)


def assemble(day,work):
    from digest import waiting_replies
    channels=read_json(work/'channel_digest.json')
    notes=[]
    if (work/'links.json').exists():
        checks=read_json(work/'links.json')
        for index,item in enumerate(channels['items']):
            if str(index) in checks:item['links']=checks[str(index)]
    else:notes.append('Проверка ссылок в этот раз не прошла; ссылки показаны без проверки.')
    if (work/'chat_digest.json').exists():chats=read_json(work/'chat_digest.json')
    else:
        rows=read_json(work/'chats.json')
        day_rows=[r for r in rows if not r.get('context')]
        chats={'waiting':waiting_replies(rows),'dialogs':[],'ai':None,'note':'Разбор чатов локальной моделью не завершился. Список «ждут ответа» собран кодом.',
               'stats':{'chats':len({r['chat_id'] for r in day_rows}),'messages':len(day_rows),'focused':0,'dialogs':0,'reviewed':0}}
    return {'date':day.isoformat(),'generated_at':dt.datetime.now(LOCAL).strftime('%d.%m.%Y, %H:%M'),
            'channels':channels,'chats':chats,'notes':notes}


async def await_delivery(day,enabled):
    if not enabled:return
    target=dt.datetime.combine(day+dt.timedelta(days=1),dt.time(10),LOCAL)
    while dt.datetime.now(LOCAL)<target:
        await asyncio.sleep(min(60,max(0,(target-dt.datetime.now(LOCAL)).total_seconds())))


def deliver(state,day,data,html_path):
    """Owner-only delivery with receipts: 'sending' before, 'sent' after; never blindly repeat."""
    from digest_html import telegram_summary
    entry=state.data['days'].setdefault(day.isoformat(),{'parts':{}})
    if entry.get('mode')!='v2':
        if any(p.get('status')!='sent' for p in entry.get('parts',{}).values()):raise CloudError('Previous delivery outcome is uncertain')
        if entry.get('parts'):entry['old_parts']=entry['parts']
        entry['parts']={};entry['mode']='v2';state.save()
    text=telegram_summary(data)
    bot=Bot()
    for key,path,caption in [('summary',None,None),('html',html_path,'Подробный разбор · '+day.isoformat()+' · открой в браузере')]:
        part=entry['parts'].get(key)
        if part:
            if part['status']!='sent':raise CloudError('Previous delivery outcome is uncertain')
            continue
        entry['parts'][key]={'status':'sending'};state.save()
        result=bot.send_text(text) if path is None else bot.send_file(path,caption)
        receipt={'status':'sent','message_id':result['message_id']}
        if path is not None and result.get('document'):
            receipt['document']={name:result['document'][name] for name in ('file_id','file_name','file_size') if name in result['document']}
        entry['parts'][key]=receipt;state.save()


def phase_deliver(day,work,wait=False,smoke=False):
    if (work/'skip.json').exists():return
    state=State()
    if smoke:
        counts=state.data['days'].get(day.isoformat(),{}).get('collection',{})
        Bot().send_text('Техническая проверка THelp: сбор работает. Каналов: постов '+str(counts.get('channel_posts',0))+', чатов: сообщений '+str(counts.get('chat_messages',0))+'. Анализ в этой проверке не запускался.')
        return
    from digest_html import render_html
    data=assemble(day,work)
    html_path=work/f'THelp_{day.isoformat()}.html'
    html_path.write_text(render_html(data),encoding='utf-8')
    asyncio.run(await_delivery(day,wait))
    deliver(state,day,data,html_path)
    entry=state.data['days'][day.isoformat()]
    entry['digest']={'channel_items':len(data['channels']['items']),'waiting':len(data['chats']['waiting']),'chat_ai':bool(data['chats'].get('ai'))}
    state.save()
    print(json.dumps({'ok':True,'delivered':True,'cost':0}))


PHASES={'collect':phase_collect,'channels':phase_channels,'links':phase_links,'chats':phase_chats}
SAFE_REASONS={'Telegram login expired','Telegram owner mismatch','Incomplete snapshot','Incomplete day','Paid model blocked',
    'Inference rejected','Zero cost not confirmed','Incomplete model output','No model output','Invalid model JSON',
    'Daily volume exceeds free processing limit','Previous delivery outcome is uncertain','Network operation failed','Quota exhausted'}


def main():
    logging.disable(logging.CRITICAL)
    parser=argparse.ArgumentParser()
    parser.add_argument('--phase',choices=list(PHASES)+['deliver'],required=True)
    parser.add_argument('--date');parser.add_argument('--wait',action='store_true');parser.add_argument('--smoke',action='store_true')
    args=parser.parse_args()
    day=report_day(args.date);work=work_folder()
    try:
        if args.phase=='deliver':phase_deliver(day,work,args.wait,args.smoke)
        else:PHASES[args.phase](day,work)
    except Exception as exc:
        from digest import safe_reason
        reason=str(exc) if str(exc) in SAFE_REASONS else safe_reason(exc)
        # Logs carry only the phase and a fixed reason, never message content or model output.
        print(json.dumps({'ok':False,'phase':args.phase,'reason':reason}))
        raise SystemExit(1)


if __name__=='__main__':main()
