"""Checks links from channel posts before they are shown. Runs in a workflow step with no secrets.

The check is evidence, not proof: a live official page does not mean the offer works for the owner.
"""
import concurrent.futures
import html
import ipaddress
import re
import urllib.error
import urllib.parse
import urllib.request

OFFICIAL={
    'openai':['openai.com','chatgpt.com'],'chatgpt':['openai.com','chatgpt.com'],
    'anthropic':['anthropic.com','claude.ai','claude.com'],'claude':['anthropic.com','claude.ai','claude.com'],
    'google':['google.com','blog.google','withgoogle.com','g.co','googleblog.com'],'gemini':['google.com','blog.google','g.co'],
    'microsoft':['microsoft.com','bing.com','live.com'],'copilot':['microsoft.com','github.com','bing.com'],
    'github':['github.com','github.blog'],'perplexity':['perplexity.ai'],'cursor':['cursor.com','cursor.sh'],
    'notion':['notion.so','notion.com'],'figma':['figma.com'],'canva':['canva.com'],'spotify':['spotify.com'],
    'youtube':['youtube.com','youtu.be'],'adobe':['adobe.com'],'jetbrains':['jetbrains.com'],
    'midjourney':['midjourney.com'],'grok':['x.ai','grok.com','x.com'],'deepseek':['deepseek.com'],
    'apple':['apple.com'],'yandex':['yandex.ru','ya.ru','yandex.kz','yandex.com'],'kaspi':['kaspi.kz'],
    'steam':['steampowered.com','steamcommunity.com'],'epic games':['epicgames.com'],'netflix':['netflix.com'],
    'mistral':['mistral.ai'],'hugging face':['huggingface.co'],'huggingface':['huggingface.co'],'replit':['replit.com'],
    'vercel':['vercel.com'],'elevenlabs':['elevenlabs.io'],'duolingo':['duolingo.com'],'coursera':['coursera.org'],
    'udemy':['udemy.com'],'telegram':['telegram.org','t.me'],
}
ALIASES={'гугл':'google','ютуб':'youtube','спотифай':'spotify','яндекс':'yandex','каспи':'kaspi','чатгпт':'chatgpt',
         'клод':'claude','гитхаб':'github','перплексити':'perplexity','курсор':'cursor','нетфликс':'netflix','стим':'steam'}
HOSTING={'github.io','vercel.app','netlify.app','pages.dev','web.app','firebaseapp.com','glitch.me','onrender.com','tilda.ws','taplink.cc'}
SHORTENERS={'bit.ly','tinyurl.com','t.co','goo.gl','cutt.ly','clck.ru','is.gd','rb.gy','shorturl.at','vk.cc','ow.ly','tiny.cc'}
TWO_PART={'co.uk','com.kz','org.kz','com.ru','com.ua','com.br','co.jp','com.au','co.in','com.tr'}
SCAM_WORDS=['seed phrase','recovery phrase','secret phrase','connect wallet','connect your wallet','private key',
            'сид-фраз','сид фраз','секретную фразу','подключите кошел','подключи кошел','приватный ключ']
CARD_WORDS=['card number','cvv','cvc','номер карты','данные карты','привяжите карту','привязать карту']
ENDED_WORDS=['акция завершена','акция закончилась','предложение закончилось','раздача завершена','промокод недействителен',
             'промокод истёк','промокод истек','offer has ended','offer expired','promotion has ended','promotion is over',
             'this offer is no longer','offer is no longer available','giveaway has ended']
LABELS={'ok':'проверено','warn':'осторожно','risky':'похоже на скам','dead':'не открывается','ended':'похоже, закончилось',
        'unknown':'сайт не дал проверить','telegram':'ведёт в Telegram'}
UA='Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'


def registrable(host):
    labels=host.lower().strip('.').split('.')
    if len(labels)>=3 and '.'.join(labels[-2:]) in TWO_PART:return '.'.join(labels[-3:])
    return '.'.join(labels[-2:])


def belongs(host,domains):
    host=host.lower()
    return any(host==d or host.endswith('.'+d) for d in domains)


def brands_in(text):
    text=(text or '').lower()
    found=[]
    for word,brand in ALIASES.items():
        if re.search(r'(?<![а-яё])'+word,text):found.append(brand)
    for brand in OFFICIAL:
        if re.search(r'(?<![a-z0-9])'+re.escape(brand)+r'(?![a-z0-9])',text):found.append(brand)
    return list(dict.fromkeys(found))


def static_flags(url):
    """Problems visible from the address alone, before any network request."""
    try:parts=urllib.parse.urlsplit(url)
    except ValueError:return 'risky',['адрес не разбирается']
    host=(parts.hostname or '').lower()
    if parts.scheme not in ('http','https') or not host:return 'risky',['не веб-ссылка']
    try:
        ipaddress.ip_address(host)
        return 'risky',['ссылка на голый IP-адрес']
    except ValueError:pass
    if 'xn--' in host:return 'risky',['домен с подменой букв (punycode)']
    if parts.username or parts.password:return 'risky',['в адресе спрятан логин']
    return None,[]


def page_text(raw):
    text=re.sub(r'(?is)<(script|style)[^>]*>.*?</\1>',' ',raw)
    text=re.sub(r'(?s)<[^>]+>',' ',text)
    return ' '.join(html.unescape(text).split()).lower()


def fetch(url,timeout=12,limit=300_000):
    """GET without cookies or credentials. Returns (status, final_url, lowercase page text)."""
    request=urllib.request.Request(url,headers={'User-Agent':UA,'Accept-Language':'ru,en;q=0.8','Accept':'text/html,*/*;q=0.5'})
    opener=urllib.request.build_opener(urllib.request.HTTPRedirectHandler())
    try:
        with opener.open(request,timeout=timeout) as response:
            raw=response.read(limit)
            charset=response.headers.get_content_charset() or 'utf-8'
            kind=response.headers.get_content_type()
            text=page_text(raw.decode(charset,'replace')) if 'html' in kind or 'text' in kind else ''
            return response.status,response.geturl(),text
    except urllib.error.HTTPError as exc:
        return exc.code,exc.geturl() or url,''
    except Exception:
        return None,url,''


def check_url(url,context='',fetcher=None):
    fetcher=fetcher or fetch
    result={'url':url,'final_url':url,'host':'','status':None,'verdict':'ok','notes':[]}
    verdict,notes=static_flags(url)
    host=(urllib.parse.urlsplit(url).hostname or '').lower() if verdict is None else ''
    result['host']=host
    if verdict:
        result.update(verdict=verdict,notes=notes);return label(result)
    if belongs(host,['t.me','telegram.me','telegram.dog']):
        result.update(verdict='telegram',notes=['раздачи через Telegram-ботов часто бывают скамом, не проверялось'])
        return label(result)
    if belongs(host,SHORTENERS):result['notes'].append('сокращённая ссылка')
    status,final,text=fetcher(url)
    result['status']=status;result['final_url']=final
    final_host=(urllib.parse.urlsplit(final).hostname or '').lower()
    result['host']=final_host or host
    if final_host and final_host!=host and not belongs(final_host,[registrable(host)]):
        result['notes'].append('переадресация на '+registrable(final_host))
    verdict,notes=static_flags(final)
    if verdict:
        result.update(verdict=verdict);result['notes']+=notes;return label(result)
    if status is None:
        result['verdict']='dead';result['notes'].append('сайт не ответил');return label(result)
    if status in (404,410) or status>=500:
        result['verdict']='dead';result['notes'].append('ошибка '+str(status));return label(result)
    if status in (401,403,429,503) or status>=400:
        result['verdict']='unknown';result['notes'].append('сайт закрыт от автоматической проверки')
    if any(w in text for w in SCAM_WORDS):
        result['verdict']='risky';result['notes'].append('страница просит кошелёк или секретную фразу');return label(result)
    site=registrable(result['host'])
    if site in HOSTING:result['notes'].append('страница на бесплатном хостинге')
    for brand in brands_in(context):
        official=OFFICIAL[brand]
        if belongs(result['host'],official):
            result['notes'].append('официальный сайт '+brand)
            break
        if site in HOSTING:
            continue
        if brand.replace(' ','') in site.replace('-',''):
            result['verdict']='risky';result['notes'].append(f'домен похож на {brand}, но не официальный');return label(result)
    else:
        if brands_in(context):
            if result['verdict']=='ok':result['verdict']='warn'
            result['notes'].append('не официальный сайт '+', '.join(brands_in(context))+'; проверь условия')
    if any(w in text for w in ENDED_WORDS):
        result['verdict']='ended';result['notes'].append('на странице сказано, что предложение закончилось')
    if any(w in text for w in CARD_WORDS):
        if result['verdict']=='ok':result['verdict']='warn'
        result['notes'].append('просит данные карты')
    return label(result)


def label(result):
    result['label']=LABELS[result['verdict']]
    return result


def check_items(items,max_urls=60,fetcher=None,workers=6):
    """Adds checks to each item's links; freebies and top items first."""
    order=sorted(range(len(items)),key=lambda i:(items[i]['category']!='freebie',i))
    jobs=[];seen={}
    for index in order:
        item=items[index]
        context=item['title']+' '+item['summary']
        for url in item.get('urls',[])[:4]:
            if url in seen or len(seen)>=max_urls:continue
            seen[url]=context;jobs.append(url)
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        checked=dict(zip(jobs,pool.map(lambda u:check_url(u,seen[u],fetcher),jobs)))
    for item in items:
        item['links']=[checked[u] for u in item.get('urls',[]) if u in checked]
    return items
