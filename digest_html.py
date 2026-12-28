"""Renders the digest: a short Telegram message and a self-contained, styled HTML file.

Everything is escaped; links are only http(s) and only those collected from posts by trusted code.
"""
import datetime as dt
import html
import urllib.parse

from digest import CATEGORY_LABELS

CLICKABLE={'ok','warn','unknown','ended','telegram'}
MONTHS=['января','февраля','марта','апреля','мая','июня','июля','августа','сентября','октября','ноября','декабря']
MOOD_CLASS={'тёплая':'good','дружеская':'good','радостная':'good','нейтральная':'calm','деловая':'calm',
            'напряжённая':'bad','грустная':'sad','смешанная':'mixed'}
LIMIT=3800


def esc(value):
    return html.escape(str(value if value is not None else ''),quote=True)


def safe_href(url):
    try:parts=urllib.parse.urlsplit(str(url))
    except ValueError:return None
    if parts.scheme not in ('http','https') or not parts.hostname or parts.username or parts.password:return None
    return str(url)


def fit(value,budget):
    text=' '.join(str(value or '').split())
    return text if len(text)<=budget else text[:budget-1].rstrip()+'…'


def human_date(iso):
    try:day=dt.date.fromisoformat(iso)
    except ValueError:return iso
    return f'{day.day} {MONTHS[day.month-1]}'


def visible_items(data):
    return [i for i in data['channels']['items'] if i['category']!='ad' and i['interest']>=3]


def dialogs_of(data):
    return data['chats'].get('dialogs') or []


def key_points(data):
    """The few things worth reading first, assembled by code from already verified parts."""
    points=[]
    dialogs=dialogs_of(data)
    for d in [d for d in dialogs if d['importance']=='высокая'][:3]:
        points.append(('Люди',f'{d["chat"]}: {d["summary"]}'))
    plans=[(d,p) for d in dialogs for p in d['plans'] if p['status'] in ('договорились','предложено')]
    for d,p in plans[:3]:
        points.append(('Встреча' if p['status']=='договорились' else 'Предложено',f'{p["what"]} · {p["when"]} · {d["chat"]}'))
    asks=[(d,q) for d in dialogs for q in d['open_questions']]
    for d,q in asks[:2]:
        points.append(('Ответить',f'{d["chat"]}: {q["text"]}'))
    ai=data['chats'].get('ai') or {}
    for h in [h for h in ai.get('highlights') or [] if h.get('urgency')=='high'][:1]:
        points.append(('Группы',h['title']))
    for item in [i for i in visible_items(data) if i['interest']>=4][:2]:
        points.append(('Халява' if item['category']=='freebie' else 'Каналы',item['title']))
    if not asks and data['chats']['waiting']:
        points.append(('Ответить',f'ждут ответа: {len(data["chats"]["waiting"])}'))
    return points[:7]


# ---------- Telegram ----------

def link_line_tg(check):
    href=safe_href(check['final_url'] if check['verdict'] in ('ok','warn','ended') else check['url'])
    host=check['host'] or urllib.parse.urlsplit(check['url']).hostname or 'ссылка'
    note=check['label']+(': '+'; '.join(check['notes'][:2]) if check['notes'] else '')
    if href and check['verdict'] in CLICKABLE:
        return f'<a href="{esc(href)}">{esc(host)}</a> · {esc(fit(note,120))}'
    return f'{esc(host)} · {esc(fit(note,120))} (ссылку не даю)'


def telegram_summary(data):
    """Owner-only message, HTML parse mode, built in priority order and kept under Telegram's limit."""
    blocks=[[f'<b>THelp · {esc(human_date(data["date"]))}</b>']]
    points=key_points(data)
    if points:
        blocks.append(['<b>Главное</b>']+[f'• <i>{esc(tag)}</i> · {esc(fit(text,170))}' for tag,text in points])
    dialogs=dialogs_of(data)
    if dialogs:
        lines=['<b>Люди</b>']
        for d in dialogs[:4]:
            lines.append(f'• <b>{esc(fit(d["chat"],40))}</b> · {esc(d["mood"])} · {esc(fit(d["summary"],170))}')
            for p in d['plans'][:1]:lines.append(f'   📅 {esc(fit(p["what"],80))} · {esc(fit(p["when"],40))} ({esc(p["status"])})')
        blocks.append(lines)
    items=visible_items(data)
    if items:
        lines=['<b>Каналы</b>']
        for n,item in enumerate(items[:5],1):
            lines.append(f'{n}. <b>{esc(fit(item["title"],100))}</b> · {esc(CATEGORY_LABELS[item["category"]])}')
            lines.append(esc(fit(item['summary'],200)))
            for check in item.get('links',[])[:1]:lines.append('🔗 '+link_line_tg(check))
        blocks.append(lines)
    else:
        blocks.append(['В каналах за день ничего стоящего не нашлось.'])
    waiting=data['chats']['waiting']
    if waiting:
        blocks.append([f'<b>Ждут ответа: {len(waiting)}</b>']+[f'• {esc(fit(w["chat"],40))}, {esc(w["time"])}: {esc(fit(w["text"],100))}' for w in waiting[:3]])
    if data['chats'].get('note'):blocks.append([f'<i>{esc(fit(data["chats"]["note"],200))}</i>'])
    footer='Полный разбор с цитатами — в HTML-файле ниже.'
    text=''
    for block in blocks:
        candidate=(text+'\n\n' if text else '')+'\n'.join(block)
        while len(candidate)+len(footer)+2>LIMIT and len(block)>1:
            block=block[:-1];candidate=(text+'\n\n' if text else '')+'\n'.join(block)
        if len(candidate)+len(footer)+2>LIMIT:continue
        text=candidate
    text=text+'\n\n'+footer
    if len(text)>3900:raise ValueError('Summary exceeds safe message length')
    return text


# ---------- HTML ----------

CSS='''
:root{--bg:#f5f5f2;--card:#fff;--line:#e4e4df;--text:#1c1c1e;--muted:#6b6b70;--accent:#3b5bdb;--chip:#efefea;
--good:#1f8a4c;--good-bg:#e5f5eb;--calm:#3b5bdb;--calm-bg:#e8edfc;--bad:#c92a2a;--bad-bg:#fdeaea;--sad:#7048e8;--sad-bg:#efeafd;--mixed:#b7791f;--mixed-bg:#fbf1dd}
@media (prefers-color-scheme:dark){:root{--bg:#121214;--card:#1c1c1f;--line:#2e2e33;--text:#ececef;--muted:#9a9aa2;--accent:#8ea2ff;--chip:#2a2a2f;
--good-bg:#173323;--calm-bg:#1d2544;--bad-bg:#3a1c1c;--sad-bg:#2a2140;--mixed-bg:#3a2e14;--good:#5fd38d;--calm:#8ea2ff;--bad:#ff8a8a;--sad:#b197fc;--mixed:#f0b75a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.55 -apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:880px;margin:0 auto;padding:28px 16px 80px}
header h1{font-size:28px;margin:0;letter-spacing:-.02em}header p{margin:4px 0 0;color:var(--muted);font-size:13px}
.pills{display:flex;flex-wrap:wrap;gap:8px;margin:16px 0 8px}.pill{background:var(--card);border:1px solid var(--line);border-radius:999px;padding:4px 12px;font-size:13px}
.pill b{font-weight:650}
nav{position:sticky;top:0;z-index:2;background:var(--bg);padding:10px 0;margin:0 0 8px;display:flex;gap:6px;flex-wrap:wrap;border-bottom:1px solid var(--line)}
nav a{font-size:13px;color:var(--muted);text-decoration:none;padding:3px 10px;border-radius:999px;background:var(--chip)}
h2{font-size:20px;margin:36px 0 12px;letter-spacing:-.01em}h3{font-size:16px;margin:0 0 6px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px 18px;margin:12px 0}
.hero{border-color:var(--accent);box-shadow:0 1px 0 var(--line)}.hero li{margin:6px 0}
.chip{display:inline-block;font-size:12px;line-height:18px;padding:0 8px;border-radius:999px;background:var(--chip);color:var(--muted);margin-right:6px;white-space:nowrap}
.mood-good{background:var(--good-bg);color:var(--good)}.mood-calm{background:var(--calm-bg);color:var(--calm)}.mood-bad{background:var(--bad-bg);color:var(--bad)}
.mood-sad{background:var(--sad-bg);color:var(--sad)}.mood-mixed{background:var(--mixed-bg);color:var(--mixed)}
.imp-high{background:var(--bad-bg);color:var(--bad)}
.row{display:flex;justify-content:space-between;gap:8px;align-items:baseline;flex-wrap:wrap}
.muted{color:var(--muted);font-size:13px}.label{font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);margin:12px 0 4px}
ul{padding-left:20px;margin:4px 0}.points{list-style:none;padding:0}.points li{padding:4px 0;border-bottom:1px dashed var(--line)}.points li:last-child{border:0}
blockquote{margin:6px 0;padding:6px 12px;border-left:3px solid var(--line);color:var(--muted);white-space:pre-wrap;font-size:14px}
details summary{cursor:pointer;color:var(--muted);font-size:13px;margin-top:8px}
a{color:var(--accent);word-break:break-word}
.v-ok{color:var(--good)}.v-warn,.v-ended,.v-unknown,.v-telegram{color:var(--mixed)}.v-risky,.v-dead{color:var(--bad)}
.tip{background:var(--chip);border-radius:10px;padding:8px 12px;margin-top:10px;font-size:14px}
footer{margin-top:40px;color:var(--muted);font-size:12px}
'''


def quotes_html(quotes):
    if not quotes:return ''
    inner=''.join(f'<blockquote>{esc(q["who"])} · {esc(q["time"])}{" · раньше" if q.get("context") else ""}\n{esc(q["text"])}</blockquote>' for q in quotes)
    return f'<details><summary>цитаты</summary>{inner}</details>'


def link_html(check):
    href=safe_href(check['final_url'] if check['verdict'] in ('ok','warn','ended') else check['url'])
    host=esc(check['host'] or 'ссылка')
    target=f'<a href="{esc(href)}" rel="noopener noreferrer" target="_blank">{host}</a>' if href and check['verdict'] in CLICKABLE else host+' (ссылка скрыта)'
    notes='; '.join(check['notes'])
    return f'<li>{target} · <b class="v-{esc(check["verdict"])}">{esc(check["label"])}</b>{(" — "+esc(notes)) if notes else ""}</li>'


def item_html(item):
    parts=[f'<div class="card"><div class="row"><h3>{esc(item["title"])}</h3><span><span class="chip">{esc(CATEGORY_LABELS[item["category"]])}</span>'
           f'<span class="chip">интерес {int(item["interest"])}/5</span></span></div><p>{esc(item["summary"])}</p>']
    if item.get('why'):parts.append(f'<p class="muted">{esc(item["why"])}</p>')
    if item.get('links'):parts.append('<ul>'+''.join(link_html(c) for c in item['links'])+'</ul>')
    elif item.get('urls'):parts.append('<p class="muted">Ссылки не проверялись.</p>')
    posts=''.join((f'<li><a href="{esc(p["link"])}" rel="noopener noreferrer" target="_blank">{esc(p["channel"])}</a>' if safe_href(p['link']) else f'<li>{esc(p["channel"])}')
                  +f' · {esc(p["time"])}<blockquote>{esc(p["text"])}</blockquote></li>' for p in item['posts'])
    parts.append(f'<details><summary>посты ({len(item["posts"])})</summary><ul>{posts}</ul></details></div>')
    return ''.join(parts)


def dialog_html(d):
    mood=MOOD_CLASS.get(d['mood'],'calm')
    importance='high' if d['importance']=='высокая' else 'normal'
    out=[f'<div class="card"><div class="row"><h3>{esc(d["chat"])}</h3><span>'
         f'<span class="chip mood-{mood}">{esc(d["mood"])}</span><span class="chip imp-{importance}">важность: {esc(d["importance"])}</span>'
         f'<span class="chip">{int(d["count"])} сообщ. · до {esc(d["last_time"])}</span></span></div>',
         f'<p>{esc(d["summary"])}</p>']
    if d.get('mood_note'):out.append(f'<p class="muted">Атмосфера: {esc(d["mood_note"])}</p>')
    def section(title,items,render):
        if not items:return
        out.append(f'<div class="label">{esc(title)}</div><ul>'+''.join(f'<li>{render(i)}{quotes_html(i["quotes"])}</li>' for i in items)+'</ul>')
    section('Встречи и договорённости',d['plans'],lambda p:f'{esc(p["what"])} · <b>{esc(p["when"])}</b> <span class="chip">{esc(p["status"])}</span>')
    section('О собеседнике',d['about'],lambda a:f'<span class="chip">{esc(a["kind"])}</span>{esc(a["text"])}')
    section('Ждёт от тебя ответа',d['open_questions'],lambda q:esc(q['text']))
    section('Ты обещал',d['promises'],lambda q:esc(q['text']))
    if d.get('suggestion'):out.append(f'<div class="tip">Можно: {esc(d["suggestion"])}</div>')
    if d.get('omitted'):out.append(f'<p class="muted">Ещё {int(d["omitted"])} более ранних сообщений дня не поместились в разбор.</p>')
    out.append('</div>')
    return ''.join(out)


def render_html(data):
    ch=data['channels'];chats=data['chats'];st=chats['stats']
    items=visible_items(data);rest=[i for i in ch['items'] if i not in items]
    freebies=[i for i in items if i['category']=='freebie'];others=[i for i in items if i['category']!='freebie']
    dialogs=dialogs_of(data);ai=chats.get('ai')
    sections=[]
    body=[f'<header><h1>THelp · {esc(human_date(data["date"]))}</h1><p>Отчёт за {esc(data["date"])}, собран {esc(data["generated_at"])} (UTC+5)</p></header>',
          '<div class="pills">'
          f'<span class="pill">Каналы: <b>{int(ch["stats"].get("channels",0))}</b>, постов {int(ch["stats"].get("posts",0))}</span>'
          f'<span class="pill">Переписки: <b>{int(st.get("reviewed",len(dialogs)))}</b> из {int(st.get("dialogs",len(dialogs)))} разобрано</span>'
          f'<span class="pill">Ждут ответа: <b>{len(chats["waiting"])}</b></span>'
          f'<span class="pill">Сообщений в чатах: {int(st.get("messages",0))}</span></div>']
    nav=[('main','Главное')]+([('people','Люди')] if dialogs else [])+([('free','Халява')] if freebies else [])+[('channels','Каналы')]+([('groups','Группы')] if ai else [])+([('waiting','Ждут ответа')] if chats['waiting'] else [])
    body.append('<nav>'+''.join(f'<a href="#{a}">{esc(t)}</a>' for a,t in nav)+'</nav>')
    points=key_points(data)
    sections.append('<h2 id="main">Главное</h2><div class="card hero">'+('<ul class="points">'+''.join(f'<li><span class="chip">{esc(t)}</span>{esc(x)}</li>' for t,x in points)+'</ul>' if points else '<p>Ничего срочного за день.</p>')+'</div>')
    if dialogs:
        sections.append('<h2 id="people">Люди</h2><p class="muted">Каждая личная переписка разобрана целиком локальной моделью на сервере GitHub, вместе с последними сообщениями до этого дня. Сообщения никуда не отправлялись. Модель небольшая: проверяй по цитатам.</p>')
        sections.extend(dialog_html(d) for d in dialogs)
    if freebies:
        sections.append('<h2 id="free">Халява</h2><p class="muted">Ссылки проверены автоматически: открывается ли сайт, официальный ли домен, нет ли признаков скама. Это не гарантия, что предложение сработает у тебя.</p>')
        sections.extend(item_html(i) for i in freebies)
    sections.append('<h2 id="channels">Каналы</h2>')
    if others:sections.extend(item_html(i) for i in others)
    else:sections.append('<p class="muted">Ничего стоящего.</p>')
    if rest:
        sections.append(f'<details><summary>Остальное из каналов ({len(rest)})</summary>'+''.join(item_html(i) for i in rest)+'</details>')
    if ai:
        src={s['key']:s for s in ai.get('sources') or []}
        def cites(keys):
            return quotes_html([{'who':src[k].get('title',''),'time':src[k].get('time',''),'text':src[k].get('quote','')} for k in keys if k in src][:2])
        sections.append('<h2 id="groups">Группы</h2><p class="muted">Только сообщения, где тебя упомянули, ответили тебе или писал ты сам. Разобрано локально.</p>')
        for h in ai.get('highlights') or []:
            sections.append(f'<div class="card"><h3>{esc(h["title"])}</h3><p>{esc(h["summary"])}</p><p class="muted">{esc(h.get("where",""))} · {esc(h.get("when",""))}</p>{cites(h.get("evidence",[]))}</div>')
        if ai.get('actions'):
            sections.append('<div class="card"><div class="label">Что можно сделать</div><ul>'+''.join(f'<li>{esc(a["text"])} <span class="muted">· {esc(a.get("when",""))}</span>{cites(a.get("evidence",[]))}</li>' for a in ai['actions'])+'</ul></div>')
    if chats['waiting']:
        sections.append('<h2 id="waiting">Ждут ответа</h2><p class="muted">Последнее сообщение дня от собеседника, или упоминание и ответ тебе в группе после твоего последнего сообщения. Собрано кодом.</p><div class="card"><ul>')
        for w in chats['waiting']:
            where=f'<a href="{esc(w["link"])}" rel="noopener noreferrer" target="_blank">{esc(w["chat"])}</a>' if safe_href(w.get('link')) else esc(w['chat'])
            sections.append(f'<li>{where} · {esc(w["time"])}<blockquote>{esc(w["text"])}</blockquote></li>')
        sections.append('</ul></div>')
    body.extend(sections)
    foot=[]
    if chats.get('note'):foot.append(esc(chats['note']))
    if ch['stats'].get('unanalyzed_posts'):foot.append(f'Модель не смогла разобрать {int(ch["stats"]["unanalyzed_posts"])} постов каналов.')
    foot.extend(esc(n) for n in data.get('notes',[]))
    foot.append(f'Каналы (публичные посты) разобрала бесплатная модель: {esc(", ".join(ch.get("models") or []) or "нет")}. Медиа не распознавались.')
    body.append('<footer>'+'<br>'.join(foot)+'</footer>')
    return ('<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data:">'
            '<meta name="referrer" content="no-referrer">'
            f'<title>THelp · {esc(data["date"])}</title><style>{CSS}</style></head><body><main>'+''.join(body)+'</main></body></html>')
