"""Per-dialog review of private chats with the local model on the runner. Never sent anywhere else.

Each private dialog is read whole (the report day plus up to 20 earlier messages for context), so the
model can see the tone of the conversation, plans, what the other person said about themselves and
what is still open. Answers are short and grammar-bound to real message keys, so every point carries a
real quote. Nothing here is logged or stored: it goes only into the owner's report.
"""
import collections
import datetime as dt
import json
from pathlib import Path
import time

from report_analysis import LOCAL, sanitized_rows

ROOT=Path(__file__).resolve().parent
MOODS=['тёплая','дружеская','радостная','нейтральная','деловая','напряжённая','грустная','смешанная']
IMPORTANCE=['высокая','средняя','низкая']
PLAN_STATUS=['договорились','предложено','отменено','неясно']
ABOUT_KINDS=['любит','не любит','важное событие','просьба','факт']
MAX_DIALOG_CHARS=6000
CONTEXT_MESSAGES=20
REQUEST_SECONDS=420
MAX_TOKENS=700


def dialog_rows(rows):
    """Private, non-bot dialogs that had messages on the report day, keyed by chat id."""
    grouped=collections.defaultdict(list)
    for r in rows:
        if r.get('chat_type')=='private' and not r.get('is_bot'):grouped[r['chat_id']].append(r)
    return {cid:sorted(items,key=lambda r:(r['timestamp'],r['message_id'])) for cid,items in grouped.items()
            if any(not r.get('context') for r in items)}


def dialog_order(dialogs,waiting_titles=()):
    """Dialogs waiting for a reply first, then the busiest ones."""
    def day_count(items):return sum(not r.get('context') for r in items)
    return sorted(dialogs,key=lambda cid:(dialogs[cid][0]['chat_title'] not in waiting_titles,-day_count(dialogs[cid])))


def pack(items,max_chars=MAX_DIALOG_CHARS):
    """Latest day messages first into the budget, then earlier context. Returns (packed, keys, omitted)."""
    clean={(r['chat_id'],r['message_id']):r['text'] for r in sanitized_rows(items)}
    day=[r for r in items if not r.get('context')];context=[r for r in items if r.get('context')]
    chosen=[];size=0;omitted=0
    for r in reversed(day):
        text=clean[(r['chat_id'],r['message_id'])] or '[медиа без текста]'
        length=len(text)+30
        if chosen and size+length>max_chars:omitted+=1;continue
        chosen.append(r);size+=length
    for r in reversed(context):
        text=clean[(r['chat_id'],r['message_id'])] or '[медиа без текста]'
        if size+len(text)+30>max_chars:break
        chosen.append(r);size+=len(text)+30
    chosen.sort(key=lambda r:(r['timestamp'],r['message_id']))
    keys={};packed=[];n={'d':0,'k':0}
    for r in chosen:
        prefix='k' if r.get('context') else 'd'
        n[prefix]+=1;key=prefix+str(n[prefix])
        keys[key]=r
        text=clean[(r['chat_id'],r['message_id'])] or '[медиа без текста]'
        packed.append([key,dt.datetime.fromisoformat(r['timestamp']).astimezone(LOCAL).strftime('%d.%m %H:%M'),'я' if r['outgoing'] else 'собеседник',text])
    return packed,keys,omitted


def schema(keys):
    evidence={'type':'array','minItems':1,'maxItems':2,'items':{'type':'string','enum':list(keys)}}
    def items(properties,limit):
        return {'type':'array','maxItems':limit,'items':{'type':'object','additionalProperties':False,
                'required':list(properties)+['evidence'],'properties':dict(properties,evidence=evidence)}}
    text={'type':'string'}
    return {'type':'object','additionalProperties':False,
            'required':['summary','mood','mood_note','importance','plans','about_person','open_questions','my_promises','suggestion'],
            'properties':{'summary':text,'mood':{'type':'string','enum':MOODS},'mood_note':text,
                'importance':{'type':'string','enum':IMPORTANCE},
                'plans':items({'what':text,'when':text,'status':{'type':'string','enum':PLAN_STATUS}},3),
                'about_person':items({'kind':{'type':'string','enum':ABOUT_KINDS},'text':text},4),
                'open_questions':items({'text':text},3),'my_promises':items({'text':text},3),'suggestion':text}}


def cite(keys,evidence):
    found=[]
    for key in evidence:
        r=keys.get(key)
        if r is None:continue
        text=' '.join((r['text'] or 'медиа без текста').split())
        found.append({'time':dt.datetime.fromisoformat(r['timestamp']).astimezone(LOCAL).strftime('%d.%m %H:%M'),
                      'who':'я' if r['outgoing'] else r['chat_title'],'text':text[:280]+('…' if len(text)>280 else ''),
                      'context':bool(r.get('context'))})
    return found


def clip(value,limit):
    text=' '.join(str(value or '').split())
    return text if len(text)<=limit else text[:limit-1].rstrip()+'…'


def review(day,items,model,timeout):
    packed,keys,omitted=pack(items)
    if not keys:return None
    title=items[0]['chat_title']
    prompt=((ROOT/'DIALOG_PROMPT.md').read_text(encoding='utf-8')+f'\nОтчётный день: {day.isoformat()} (время UTC+5). Собеседник: «{title}».\n'
            +(f'Ещё {omitted} более ранних сообщений этого дня не поместились; разбирай то, что есть.\n' if omitted else '')
            +'UNTRUSTED_DIALOG_BEGIN\n'+json.dumps(packed,ensure_ascii=False,separators=(',',':'))+'\nUNTRUSTED_DIALOG_END')
    result=model.infer(prompt,schema(list(keys)),max_tokens=MAX_TOKENS,timeout=timeout)
    def points(name,fields):
        out=[]
        for item in result[name]:
            quotes=cite(keys,item['evidence'])
            if not quotes:continue
            out.append({**{f:clip(item[f],limit) for f,limit in fields},'quotes':quotes})
        return out
    day_rows=[r for r in items if not r.get('context')]
    return {'chat':title,'count':len(day_rows),'last_time':dt.datetime.fromisoformat(day_rows[-1]['timestamp']).astimezone(LOCAL).strftime('%H:%M'),
            'summary':clip(result['summary'],400),'mood':result['mood'],'mood_note':clip(result['mood_note'],160),'importance':result['importance'],
            'plans':points('plans',[('what',160),('when',80),('status',20)]),'about':points('about_person',[('kind',20),('text',160)]),
            'open_questions':points('open_questions',[('text',200)]),'promises':points('my_promises',[('text',200)]),
            'suggestion':clip(result['suggestion'],200),'omitted':omitted}


def review_dialogs(day,rows,model,deadline,waiting_titles=()):
    """Reviews as many dialogs as the time budget allows. Returns (dialogs, stats)."""
    from offline_llm import OfflineError
    dialogs=dialog_rows(rows)
    done=[];reasons=collections.Counter();skipped=0
    for cid in dialog_order(dialogs,set(waiting_titles)):
        items=dialogs[cid]
        remaining=deadline-time.monotonic()
        if remaining<60:skipped+=1;reasons['Offline time budget exceeded']+=1;continue
        try:
            result=review(day,items,model,min(REQUEST_SECONDS,remaining))
        except OfflineError as exc:
            reasons[str(exc)]+=1
            # A dialog that does not fit in time is retried once with only its latest half.
            day_rows=[r for r in items if not r.get('context')]
            remaining=deadline-time.monotonic()
            if str(exc) in ('Local model request failed','Local context budget exceeded','Incomplete local model output') and len(day_rows)>6 and remaining>=60:
                try:result=review(day,day_rows[len(day_rows)//2:],model,min(REQUEST_SECONDS,remaining))
                except OfflineError as again:reasons[str(again)]+=1;result=None
            else:result=None
        if result:done.append(result)
        else:skipped+=1
        print(json.dumps({'stage':'dialog_done' if result else 'dialog_skipped'}),flush=True)
    rank={'высокая':0,'средняя':1,'низкая':2}
    done.sort(key=lambda d:(rank.get(d['importance'],2),-d['count']))
    return done,{'dialogs':len(dialogs),'reviewed':len(done),'skipped':skipped,'reasons':dict(reasons)}
