"""Renders the v2 digest: a short Telegram message and a self-contained HTML file."""
import html
import urllib.parse

from digest import CATEGORY_LABELS

SHOWN_IN_MESSAGE=6
CLICKABLE={'ok','warn','unknown','ended','telegram'}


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


def visible_items(data):
    return [i for i in data['channels']['items'] if i['category']!='ad' and i['interest']>=3]


def link_line_tg(check):
    href=safe_href(check['final_url'] if check['verdict'] in ('ok','warn','ended') else check['url'])
    host=check['host'] or urllib.parse.urlsplit(check['url']).hostname or 'ссылка'
    note=check['label']+(': '+'; '.join(check['notes'][:2]) if check['notes'] else '')
    if href and check['verdict'] in CLICKABLE:
        return f'<a href="{esc(href)}">{esc(host)}</a> · {esc(fit(note,140))}'
    return f'{esc(host)} · {esc(fit(note,140))} (ссылку не даю)'


def telegram_summary(data):
    """Owner-only message, HTML parse mode, kept well under Telegram's 4096 limit."""
    lines=[f'<b>THelp · {esc(data["date"])}</b>','']
    items=visible_items(data)
    if items:
        lines.append('<b>Главное из каналов</b>')
        for n,item in enumerate(items[:SHOWN_IN_MESSAGE],1):
            block=[f'{n}. <b>{esc(fit(item["title"],110))}</b> · {esc(CATEGORY_LABELS[item["category"]])}',esc(fit(item['summary'],260))]
            for check in item.get('links',[])[:2]:block.append('🔗 '+link_line_tg(check))
            post=next((p for p in item['posts'] if safe_href(p['link'])),None)
            if post:block.append(f'Пост: <a href="{esc(post["link"])}">{esc(fit(post["channel"],60))}</a>')
            block.append('')
            if len('\n'.join(lines+block))>3300:break
            lines.extend(block)
    else:
        lines.extend(['В каналах за день ничего стоящего не нашлось.',''])
    waiting=data['chats']['waiting']
    if waiting:
        lines.append(f'<b>Ждут ответа: {len(waiting)}</b>')
        for w in waiting[:5]:
            line=f'• {esc(fit(w["chat"],50))}, {esc(w["time"])}: {esc(fit(w["text"],120))}'
            if len('\n'.join(lines+[line]))>3700:break
            lines.append(line)
        lines.append('')
    ai=data['chats'].get('ai')
    if ai and ai.get('highlights'):
        lines.append('<b>В чатах</b>')
        for h in ai['highlights'][:3]:
            line=f'• {esc(fit(h["title"],120))}'
            if len('\n'.join(lines+[line]))>3750:break
            lines.append(line)
        lines.append('')
    elif data['chats'].get('note'):
        lines.extend([esc(fit(data['chats']['note'],200)),''])
    lines.append('Полный разбор — в HTML-файле ниже.')
    text='\n'.join(lines)
    if len(text)>3900:raise ValueError('Summary exceeds safe message length')
    return text


CSS='''body{font:15px/1.5 -apple-system,Segoe UI,Roboto,sans-serif;margin:0;background:#f6f6f4;color:#1d1d1f}
main{max-width:860px;margin:0 auto;padding:24px 16px 64px}h1{font-size:24px;margin:0 0 4px}h2{font-size:19px;margin:32px 0 10px}
.muted{color:#6e6e73;font-size:13px}.card{background:#fff;border:1px solid #e3e3e0;border-radius:12px;padding:14px 16px;margin:10px 0}
.tag{display:inline-block;font-size:12px;padding:1px 8px;border-radius:99px;background:#ececea;margin-right:6px}
.v-ok{color:#1a7f37}.v-warn,.v-ended,.v-unknown,.v-telegram{color:#9a6700}.v-risky,.v-dead{color:#cf222e}
a{color:#0a58ca;word-break:break-all}blockquote{margin:6px 0;padding:4px 10px;border-left:3px solid #ddd;color:#444;white-space:pre-wrap}
details summary{cursor:pointer;color:#6e6e73;font-size:13px}ul{padding-left:20px}
@media (prefers-color-scheme:dark){body{background:#151516;color:#eee}.card{background:#1f1f21;border-color:#333}.tag{background:#333}blockquote{color:#bbb;border-color:#444}a{color:#6ea8fe}}'''


def link_html(check):
    href=safe_href(check['final_url'] if check['verdict'] in ('ok','warn','ended') else check['url'])
    host=esc(check['host'] or 'ссылка')
    target=f'<a href="{esc(href)}" rel="noopener noreferrer" target="_blank">{host}</a>' if href and check['verdict'] in CLICKABLE else host+' (ссылка скрыта)'
    notes='; '.join(check['notes'])
    return f'<li>{target} · <b class="v-{esc(check["verdict"])}">{esc(check["label"])}</b>{(" — "+esc(notes)) if notes else ""}</li>'


def item_html(item):
    parts=[f'<div class="card"><span class="tag">{esc(CATEGORY_LABELS[item["category"]])}</span><span class="tag">интерес {int(item["interest"])}/5</span>',
           f'<h3>{esc(item["title"])}</h3><p>{esc(item["summary"])}</p>']
    if item.get('why'):parts.append(f'<p class="muted">{esc(item["why"])}</p>')
    if item.get('links'):parts.append('<ul>'+''.join(link_html(c) for c in item['links'])+'</ul>')
    elif item.get('urls'):parts.append('<p class="muted">Ссылки не проверялись.</p>')
    posts=''.join((f'<li><a href="{esc(p["link"])}" rel="noopener noreferrer" target="_blank">{esc(p["channel"])}</a>' if safe_href(p['link']) else f'<li>{esc(p["channel"])}')+f' · {esc(p["time"])}<blockquote>{esc(p["text"])}</blockquote></li>' for p in item['posts'])
    parts.append(f'<details><summary>Посты ({len(item["posts"])})</summary><ul>{posts}</ul></details></div>')
    return ''.join(parts)


def render_html(data):
    ch=data['channels'];chats=data['chats']
    items=visible_items(data)
    rest=[i for i in ch['items'] if i not in items]
    body=[f'<h1>THelp · {esc(data["date"])}</h1>',
          f'<p class="muted">Собрано {esc(data["generated_at"])}. Каналы: {ch["stats"].get("channels",0)}, постов {ch["stats"].get("posts",0)}. '
          f'Чаты: {chats["stats"].get("chats",0)}, сообщений {chats["stats"].get("messages",0)}, из них касаются тебя {chats["stats"].get("focused",0)}.</p>']
    freebies=[i for i in items if i['category']=='freebie']
    if freebies:
        body.append('<h2>Халява</h2><p class="muted">Ссылки проверены автоматически: открывается ли сайт, официальный ли домен, нет ли признаков скама. Это не гарантия, что предложение сработает именно у тебя.</p>')
        body.extend(item_html(i) for i in freebies)
    others=[i for i in items if i['category']!='freebie']
    body.append('<h2>Главное из каналов</h2>')
    body.extend(item_html(i) for i in others) if others else body.append('<p class="muted">Ничего стоящего.</p>')
    body.append('<h2>Чаты</h2>')
    if chats['waiting']:
        body.append('<h3>Ждут ответа</h3><p class="muted">Последнее сообщение дня от собеседника, или упоминание и ответ тебе в группе после твоего последнего сообщения. Собрано кодом, без модели.</p><ul>')
        for w in chats['waiting']:
            where=f'<a href="{esc(w["link"])}" rel="noopener noreferrer" target="_blank">{esc(w["chat"])}</a>' if safe_href(w.get('link')) else esc(w['chat'])
            body.append(f'<li>{where} · {esc(w["time"])}<blockquote>{esc(w["text"])}</blockquote></li>')
        body.append('</ul>')
    ai=chats.get('ai')
    if ai:
        sources={s['key']:s for s in ai.get('sources') or []}
        def cites(keys):
            found=[sources[k] for k in keys if k in sources]
            return ''.join(f'<blockquote>{esc(s.get("title",""))} · {esc(s.get("time",""))}: {esc(s.get("quote",""))}</blockquote>' for s in found[:2])
        body.append('<h3>Разбор чатов</h3><p class="muted">Сделан локальной моделью на сервере GitHub; сообщения чатов никуда не отправлялись. Модель небольшая и может ошибаться.</p>')
        for h in ai.get('highlights') or []:
            body.append(f'<div class="card"><b>{esc(h["title"])}</b><p>{esc(h["summary"])}</p><p class="muted">{esc(h.get("where",""))} · {esc(h.get("when",""))}</p>{cites(h.get("evidence",[]))}</div>')
        if ai.get('actions'):
            body.append('<h3>Что можно сделать</h3><ul>'+''.join(f'<li>{esc(a["text"])} <span class="muted">· {esc(a.get("when",""))}</span>{cites(a.get("evidence",[]))}</li>' for a in ai['actions'])+'</ul>')
        for s in ai.get('sections') or []:
            body.append(f'<details><summary>{esc(s["title"])}</summary><blockquote>{esc(s["body"])}</blockquote></details>')
    if chats.get('note'):body.append(f'<p class="muted">{esc(chats["note"])}</p>')
    if rest:
        body.append(f'<h2>Остальное из каналов ({len(rest)})</h2><details><summary>Показать</summary>')
        body.extend(item_html(i) for i in rest)
        body.append('</details>')
    if ch['stats'].get('unanalyzed_posts'):
        body.append(f'<p class="muted">Модель не смогла разобрать {int(ch["stats"]["unanalyzed_posts"])} постов каналов; в отчёт они не попали.</p>')
    for note in data.get('notes',[]):body.append(f'<p class="muted">{esc(note)}</p>')
    models=', '.join(ch.get('models') or []) or 'нет'
    body.append(f'<p class="muted">Каналы разобрала бесплатная модель ({esc(models)}). Посты каналов публичные. Медиа не распознавались.</p>')
    return ('<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data:">'
            '<meta name="referrer" content="no-referrer">'
            f'<title>THelp · {esc(data["date"])}</title><style>{CSS}</style></head><body><main>'+''.join(body)+'</main></body></html>')
