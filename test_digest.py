"""Synthetic tests for the v2 digest. No network, no Telegram, no secrets."""
import datetime
import json
import os
import unittest
from unittest.mock import patch

os.environ.setdefault('TELEGRAM_OWNER_ID','123456')
import cloud_run
import digest
import digest_html
import linkcheck

DAY=datetime.date(2026,12,20)


def row(chat,mid,time,text,kind='channel',out=False,title=None,**extra):
    return {'chat_id':chat,'chat_title':title or f'Chat {chat}','chat_type':kind,'message_id':mid,
            'timestamp':f'2026-12-20T{time}:00+00:00','text':text,'outgoing':out,'reply_to_message_id':extra.pop('reply',None),
            'mentioned':extra.pop('mentioned',False),'urls':extra.pop('urls',[]),'chat_username':extra.pop('username',None),
            'is_bot':extra.pop('is_bot',False),'sender_id':None}


class SplitAndChats(unittest.TestCase):
    def test_channels_and_chats_never_mix(self):
        rows=[row(-1001,1,'05:00','post'),row(5,2,'05:01','hi','private'),row(-77,3,'05:02','group','group')]
        channels,chats=digest.split_rows(rows)
        self.assertEqual([r['chat_id'] for r in channels],[-1001])
        self.assertEqual({r['chat_id'] for r in chats},{5,-77})

    def test_channel_phase_reads_only_channel_file(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp)
            cloud_run.write_json(work/'channels.json',[row(-1001,1,'05:00','Новая модель вышла, доступ бесплатный на неделю для всех пользователей')])
            (work/'chats.json').write_text('{not json: private chats must not be read here')
            seen=[]
            def fake(prompt,schema):
                seen.append(prompt)
                return {'items':[{'title':'t','summary':'s','category':'ai_news','interest':3,'why':'w','evidence':['p1']}]},'x:free'
            with patch('digest.cloud_inference',fake):
                cloud_run.phase_channels(DAY,work)
            self.assertNotIn('private chats',''.join(seen))
            self.assertEqual(cloud_run.read_json(work/'channel_digest.json')['items'][0]['title'],'t')

    def test_waiting_replies_from_trusted_code(self):
        rows=[row(5,1,'05:00','Ты придёшь завтра?','private',title='Друг'),
              row(6,2,'05:00','Привет','private'),row(6,3,'05:05','Привет!','private',out=True),
              row(7,4,'05:00','Ваш код 1234','private',is_bot=True),
              row(-9,10,'05:00','мой вопрос','group',out=True),row(-9,11,'05:10','ответ тебе','group',reply=10),
              row(-9,12,'05:11','болтовня','group'),
              row(-8,20,'05:00','@me глянь','group',mentioned=True),row(-8,21,'05:20','ок','group',out=True)]
        waiting=digest.waiting_replies(rows)
        chats={w['chat'] for w in waiting}
        self.assertEqual(chats,{'Друг','Chat -9'})

    def test_group_chatter_without_owner_is_not_given_to_model(self):
        rows=[row(-9,i,f'05:{i:02d}',f'чужое {i}','group') for i in range(1,20)]
        rows.append(row(-9,30,'05:40','@me','group',mentioned=True))
        rows.append(row(5,1,'06:00','личное','private'))
        focused=digest.focus_chat_rows(rows,context=2)
        ids={(r['chat_id'],r['message_id']) for r in focused}
        self.assertIn((-9,30),ids);self.assertNotIn((5,1),ids)
        self.assertNotIn((-9,1),ids)
        self.assertEqual(len([i for i in ids if i[0]==-9]),3)

    def test_chat_model_failure_keeps_waiting_list(self):
        rows=[row(5,1,'05:00','Ответишь?','private')]
        def broken():raise RuntimeError('Offline time budget exceeded')
        result=digest.analyze_chats(DAY,rows,'/tmp',budget_minutes=1,model_factory=broken)
        self.assertEqual(len(result['waiting']),1)
        self.assertEqual(result['dialogs'],[])
        self.assertIn('прервался',result['note'])


class Channels(unittest.TestCase):
    def test_reposts_fold_and_links_come_from_code(self):
        text='Бесплатный месяц подписки для студентов, нужно войти через университетскую почту до конца декабря'
        rows=[row(-1001,1,'05:00',text,urls=['https://example.com/promo'],username='aichan'),
              row(-1001234,7,'06:00',text,urls=['https://example.com/promo'])]
        def fake(prompt,schema):
            self.assertIn('UNTRUSTED_POSTS_JSON_BEGIN',prompt)
            self.assertEqual(schema['properties']['items']['items']['properties']['evidence']['items']['enum'],['p1'])
            return {'items':[{'title':'Месяц бесплатно','summary':'s','category':'freebie','interest':5,'why':'w','evidence':['p1','p404']}]},'m:free'
        result=digest.analyze_channels(DAY,rows,inference=fake,sleep=lambda s:None)
        item=result['items'][0]
        self.assertEqual(item['urls'],['https://example.com/promo'])
        self.assertEqual(item['channels'],2)
        self.assertEqual(item['posts'][0]['link'],'https://t.me/aichan/1')
        self.assertEqual(item['posts'][1]['link'],'https://t.me/c/1234/7')

    def test_items_sharing_a_link_merge(self):
        by_key={'p1':{'row':row(-1001,1,'05:00','a'),'text':'a','urls':['https://www.site.com/x/'],'copies':[]},
                'p2':{'row':row(-1002,2,'05:00','b'),'text':'b','urls':['https://site.com/x'],'copies':[]}}
        items=[{'title':'A','summary':'s','category':'ai_tool','interest':3,'why':'','evidence':['p1']},
               {'title':'B','summary':'s','category':'ai_tool','interest':4,'why':'','evidence':['p2']}]
        merged=digest.merge_items(items,by_key)
        self.assertEqual(len(merged),1);self.assertEqual(merged[0]['title'],'B');self.assertEqual(merged[0]['channels'],2)

    def test_free_request_guards(self):
        response={'model':'some/model:free','usage':{'cost':0},'choices':[{'finish_reason':'stop','message':{'content':'{"items":[]}'}}]}
        schema=digest.channel_schema(['p1'])
        with patch.dict(os.environ,{'OPENROUTER_API_KEY':'k','OPENROUTER_MODEL':''}),patch('digest.http_post',return_value=response) as http:
            self.assertEqual(digest.cloud_inference('x',schema)[0],{'items':[]})
            body=http.call_args.args[1]
            self.assertEqual(body['model'],'openrouter/free')
            self.assertEqual(body['provider']['max_price'],{'prompt':0,'completion':0})
            self.assertNotIn('tools',body)
        for bad in [dict(response,usage={'cost':0.01}),dict(response,usage={}),dict(response,model='paid/model')]:
            with patch.dict(os.environ,{'OPENROUTER_API_KEY':'k','OPENROUTER_MODEL':''}),patch('digest.http_post',return_value=bad):
                with self.assertRaises(cloud_run.CloudError):digest.cloud_inference('x',schema)

    def test_paid_model_blocked_before_network(self):
        with patch.dict(os.environ,{'OPENROUTER_API_KEY':'k','OPENROUTER_MODEL':'vendor/paid'}),patch('digest.http_post') as http:
            with self.assertRaises(cloud_run.CloudError):digest.cloud_inference('x',{})
            http.assert_not_called()

    def test_invalid_model_json_rejected(self):
        response={'model':'m:free','usage':{'cost':0},'choices':[{'finish_reason':'stop','message':{'content':'{"items":[{"title":1}]}'}}]}
        with patch.dict(os.environ,{'OPENROUTER_API_KEY':'k','OPENROUTER_MODEL':''}),patch('digest.http_post',return_value=response):
            with self.assertRaises(cloud_run.CloudError):digest.cloud_inference('x',digest.channel_schema(['p1']))


class Links(unittest.TestCase):
    def fetcher(self,status=200,final=None,text=''):
        return lambda url:(status,final or url,text)

    def test_official_domain_is_ok(self):
        r=linkcheck.check_url('https://chatgpt.com/promo','ChatGPT Plus бесплатно',self.fetcher())
        self.assertEqual(r['verdict'],'ok');self.assertIn('официальный сайт',' '.join(r['notes']))

    def test_lookalike_brand_domain_is_risky(self):
        r=linkcheck.check_url('https://chatgpt-free-plus.app/get','ChatGPT Plus бесплатно',self.fetcher())
        self.assertEqual(r['verdict'],'risky')

    def test_punycode_and_ip_are_risky_without_network(self):
        def never(url):raise AssertionError('no request expected')
        self.assertEqual(linkcheck.check_url('https://xn--pple-43d.com','apple',never)['verdict'],'risky')
        self.assertEqual(linkcheck.check_url('http://10.0.0.1/x','',never)['verdict'],'risky')

    def test_seed_phrase_page_is_risky(self):
        r=linkcheck.check_url('https://claim-airdrop.xyz','раздача',self.fetcher(text='enter your seed phrase to claim'))
        self.assertEqual(r['verdict'],'risky')

    def test_dead_and_ended_and_blocked(self):
        self.assertEqual(linkcheck.check_url('https://site.com','',self.fetcher(status=404))['verdict'],'dead')
        self.assertEqual(linkcheck.check_url('https://site.com','',self.fetcher(text='акция завершена'))['verdict'],'ended')
        self.assertEqual(linkcheck.check_url('https://site.com','',self.fetcher(status=403))['verdict'],'unknown')
        self.assertEqual(linkcheck.check_url('https://t.me/freebot','',self.fetcher())['verdict'],'telegram')

    def test_partner_site_for_brand_is_warned(self):
        r=linkcheck.check_url('https://telecom.example/perplexity','Perplexity Pro на год бесплатно',self.fetcher())
        self.assertEqual(r['verdict'],'warn')

    def test_redirect_to_lookalike_is_caught(self):
        r=linkcheck.check_url('https://bit.ly/x','Claude Pro',self.fetcher(final='https://claude-pro-gift.com/login'))
        self.assertEqual(r['verdict'],'risky')


class Rendering(unittest.TestCase):
    def data(self,items=None,waiting=None):
        items=items if items is not None else [{'title':'<b>Free</b>','summary':'<script>x</script>'*50,'category':'freebie','interest':5,'why':'w',
            'posts':[{'channel':'Ch','time':'10:00','link':'https://t.me/ch/1','text':'<img src=x>'}],'urls':['javascript:alert(1)'],
            'channels':1,'links':[{'url':'javascript:alert(1)','final_url':'javascript:alert(1)','host':'','verdict':'risky','label':'похоже на скам','notes':['не веб-ссылка'],'status':None}]}]*8
        return {'date':'2026-12-20','generated_at':'21.12.2026, 10:00','notes':[],
                'channels':{'items':items,'models':['m:free'],'stats':{'channels':3,'posts':10}},
                'chats':{'waiting':waiting if waiting is not None else [{'chat':'<i>Друг</i>','time':'18:00','text':'&'*400,'link':None}]*10,'ai':None,'note':'','stats':{'chats':2,'messages':5,'focused':3}}}

    def test_summary_is_bounded_and_escaped(self):
        text=digest_html.telegram_summary(self.data())
        self.assertLess(len(text),3900)
        self.assertNotIn('<script>',text);self.assertNotIn('javascript:',text);self.assertNotIn('<i>Друг',text)
        self.assertIn('ссылку не даю',text)

    def test_html_escapes_and_blocks_unsafe_links(self):
        page=digest_html.render_html(self.data())
        self.assertIn('Content-Security-Policy',page)
        self.assertNotIn('<script>',page);self.assertNotIn('href="javascript',page);self.assertNotIn('<img src=x>',page)

    def test_quiet_day(self):
        text=digest_html.telegram_summary(self.data(items=[],waiting=[]))
        self.assertIn('ничего стоящего',text)
        digest_html.render_html(self.data(items=[],waiting=[]))

    def test_people_and_key_points_are_escaped_and_bounded(self):
        dialog={'chat':'<b>Аня</b>','count':3,'last_time':'20:00','summary':'<script>'*80,'mood':'тёплая','mood_note':'<i>шутки</i>','importance':'высокая',
                'plans':[{'what':'<a href=x>кофе</a>','when':'завтра','status':'договорились','quotes':[{'who':'я','time':'01.01 10:00','text':'<img src=x>','context':False}]}]*3,
                'about':[{'kind':'любит','text':'<u>латте</u>','quotes':[]}],'open_questions':[{'text':'во сколько?','quotes':[]}],'promises':[],'suggestion':'<b>да</b>','omitted':2}
        data=self.data()
        data['chats']['dialogs']=[dialog]*10
        text=digest_html.telegram_summary(data)
        self.assertLess(len(text),3900);self.assertIn('Главное',text);self.assertIn('Люди',text)
        self.assertNotIn('<script>',text);self.assertNotIn('<b>Аня',text);self.assertNotIn('<a href=x',text)
        page=digest_html.render_html(data)
        for bad in ('<script>','<img src=x>','<a href=x>','<u>латте','<i>шутки'):self.assertNotIn(bad,page)
        self.assertIn('Встречи и договорённости',page);self.assertIn('mood-good',page)
        points=digest_html.key_points(data)
        self.assertLessEqual(len(points),7);self.assertEqual(points[0][0],'Люди')

    def test_ads_and_low_interest_stay_out_of_message(self):
        ad=dict(self.data()['channels']['items'][0],category='ad',title='AD')
        low=dict(ad,category='ai_news',interest=2,title='LOW')
        text=digest_html.telegram_summary(self.data(items=[ad,low],waiting=[]))
        self.assertNotIn('AD',text);self.assertNotIn('LOW',text)


class Robustness(unittest.TestCase):
    def test_failed_channel_batch_is_split_not_whole_day_lost(self):
        posts=[row(-1001,i,'05:00',f'Пост номер {i} про новую модель и её бесплатный доступ для разработчиков') for i in range(1,17)]
        calls=[]
        def fake(prompt,schema):
            keys=schema['properties']['items']['items']['properties']['evidence']['items']['enum']
            calls.append(len(keys))
            if len(keys)>8:raise cloud_run.CloudError('Incomplete model output: length')
            return {'items':[{'title':'t'+keys[0],'summary':'s','category':'ai_news','interest':3,'why':'w','evidence':[keys[0]]}]},'m:free'
        result=digest.analyze_channels(DAY,posts,inference=fake,sleep=lambda s:None)
        self.assertEqual(calls[:2],[16,16])
        self.assertEqual(len(result['items']),2)
        self.assertEqual(result['stats']['unanalyzed_posts'],0)

    def test_all_channel_failures_fail_the_phase(self):
        def broken(prompt,schema):raise cloud_run.CloudError('Incomplete model output: length')
        with self.assertRaises(digest.DigestError):
            digest.analyze_channels(DAY,[row(-1001,1,'05:00','Пост про новую модель и бесплатный доступ к ней')],inference=broken,sleep=lambda s:None)

    def test_finish_reason_is_reported_but_never_free_text(self):
        response={'model':'m:free','usage':{'cost':0},'choices':[{'finish_reason':'length','message':{'content':''}}]}
        with patch.dict(os.environ,{'OPENROUTER_API_KEY':'k','OPENROUTER_MODEL':''}),patch('digest.http_post',return_value=response):
            with self.assertRaises(cloud_run.CloudError) as ctx:digest.cloud_inference('x',digest.channel_schema(['p1']))
        self.assertEqual(digest.safe_reason(ctx.exception),'Incomplete model output: length')
        self.assertEqual(digest.safe_reason(RuntimeError('Привет из личного чата')),'RuntimeError')
        self.assertEqual(digest.safe_reason(cloud_run.CloudError('Incomplete model output: секрет')),'CloudError')

    def test_chat_failure_logs_fixed_reason_only(self):
        import io,contextlib
        from offline_llm import OfflineError
        def broken():raise OfflineError('Local model request failed')
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            result=digest.analyze_chats(DAY,[row(5,1,'05:00','личный текст','private')],'/tmp',budget_minutes=1,model_factory=broken)
        line=json.loads(out.getvalue().strip().splitlines()[-1])
        self.assertEqual(line['reason'],'Local model request failed')
        self.assertNotIn('личный',out.getvalue())
        self.assertIn('не хватило времени',result['note'])

    def test_light_chat_review_splits_slow_parts_and_counts_skips(self):
        import offline_report
        from offline_llm import OfflineError
        rows=[row(5,i,f'05:{i:02d}',f'Сообщение {i}: встретимся завтра в 18:00 у библиотеки','private',title='Друг') for i in range(1,9)]
        class Model:
            def __init__(self):self.calls=0
            def infer(self,prompt,schema,max_tokens=0,timeout=900):
                self.calls+=1
                keys=schema['properties']['sources']['items']['enum']
                if len(keys)>2:raise OfflineError('Local model request failed')
                chats=list(schema['properties']['chat_summaries']['required'])
                return {'title':'t','subtitle':'s','highlights':[{'title':'Встреча','summary':'Договорились','category':'личное','urgency':'medium','when':'Срок не указан','where':'Друг','evidence':[keys[0]]}],
                        'actions':[],'sections':[],'chat_summaries':{c:'кратко' for c in chats},'sources':[keys[0]]}
        model=Model()
        data=offline_report.analyze_chats_light(DAY,rows,'/tmp',model=model,max_chars=100000)
        self.assertEqual(data['parts'],4)
        self.assertEqual(data['skipped'],0)
        self.assertTrue(all(s['quote'].startswith('Сообщение') for s in data['sources']))
        self.assertEqual(data['reasons'],{'Local model request failed':3})

    def test_light_chat_review_stops_at_deadline(self):
        import offline_report,time
        rows=[row(5,1,'05:00','текст','private')]
        class Model:
            def infer(self,*a,**k):raise AssertionError('no request after the deadline')
        data_error=None
        try:offline_report.analyze_chats_light(DAY,rows,'/tmp',model=Model(),deadline=time.monotonic()-1)
        except Exception as exc:data_error=exc
        self.assertEqual(str(data_error),'Offline time budget exceeded')

    def test_private_people_come_before_groups_and_bots(self):
        import offline_report
        rows=[row(-9,1,'05:00','g','group'),row(7,2,'05:01','b','private',is_bot=True),row(5,3,'05:02','p','private')]
        self.assertEqual([r['chat_id'] for r in offline_report.chat_order(rows)],[5,-9,7])


class FakeModel:
    """Answers the dialog grammar with the first allowed key; records prompts."""
    def __init__(self,fail_first=0):
        self.prompts=[];self.fail_first=fail_first;self.timings=[]
    def __enter__(self):return self
    def __exit__(self,*a):pass
    def infer(self,prompt,schema,max_tokens=0,timeout=900):
        from offline_llm import OfflineError
        self.prompts.append((prompt,timeout))
        if self.fail_first:
            self.fail_first-=1;raise OfflineError('Local model request failed')
        keys=schema['properties']['plans']['items']['properties']['evidence']['items']['enum']
        day=[k for k in keys if k.startswith('d')]
        self.timings.append({'seconds':10,'usage':{'prompt_tokens':100,'completion_tokens':50}})
        return {'summary':'Договорились встретиться','mood':'тёплая','mood_note':'шутят и благодарят','importance':'высокая',
                'plans':[{'what':'Кофе','when':'завтра 18:00','status':'договорились','evidence':[day[-1]]}],
                'about_person':[{'kind':'любит','text':'латте с корицей','evidence':[day[0]]}],
                'open_questions':[{'text':'Во сколько?','evidence':[day[0]]}],'my_promises':[],'suggestion':'Подтвердить время'}


class Dialogs(unittest.TestCase):
    def rows(self):
        ctx=[dict(row(5,i,f'0{i}:00','старое '+str(i),'private',title='Аня'),timestamp=f'2026-12-19T0{i}:00:00+00:00',context=True) for i in range(1,4)]
        day=[row(5,10,'05:00','Обожаю латте с корицей','private',title='Аня'),
             row(5,11,'05:10','Давай завтра в 18:00 кофе?','private',out=True,title='Аня')]
        return ctx+day

    def test_context_rows_are_not_counted_or_listed(self):
        rows=self.rows()+[row(6,1,'06:00','привет','private',is_bot=True)]
        self.assertEqual(digest.waiting_replies(rows),[])
        import dialogs
        self.assertEqual(list(dialogs.dialog_rows(rows)),[5])
        only_context={7:[dict(row(7,1,'01:00','x','private'),context=True)]}
        self.assertEqual(dialogs.dialog_rows(only_context[7]),{})

    def test_pack_keeps_latest_day_messages_and_marks_context(self):
        import dialogs
        packed,keys,omitted=dialogs.pack(self.rows())
        self.assertEqual([p[0] for p in packed],['k1','k2','k3','d1','d2'])
        self.assertEqual(packed[-1][2],'я');self.assertEqual(omitted,0)
        big=[row(5,i,'05:00','x'*900,'private') for i in range(1,20)]
        packed,keys,omitted=dialogs.pack(big,max_chars=3000)
        self.assertGreater(omitted,0);self.assertEqual(packed[-1][0],'d'+str(len(packed)))

    def test_review_resolves_quotes_from_real_messages(self):
        import dialogs
        model=FakeModel()
        result=dialogs.review(DAY,self.rows(),model,timeout=300)
        self.assertEqual(result['chat'],'Аня');self.assertEqual(result['count'],2)
        self.assertEqual(result['about'][0]['quotes'][0]['text'],'Обожаю латте с корицей')
        self.assertEqual(result['plans'][0]['quotes'][0]['who'],'я')
        self.assertIn('UNTRUSTED_DIALOG_BEGIN',model.prompts[0][0])
        self.assertLessEqual(model.prompts[0][1],dialogs.REQUEST_SECONDS)

    def test_timeout_retries_latest_half_then_moves_on(self):
        import dialogs,time
        rows=[row(5,i,f'05:{i:02d}',f'сообщение {i}','private',title='Аня') for i in range(1,11)]
        model=FakeModel(fail_first=1)
        done,stats=dialogs.review_dialogs(DAY,rows,model,time.monotonic()+600)
        self.assertEqual(stats['reviewed'],1);self.assertEqual(stats['reasons'],{'Local model request failed':1})
        self.assertNotIn('сообщение 1"',model.prompts[1][0])

    def test_deadline_skips_remaining_dialogs(self):
        import dialogs,time
        done,stats=dialogs.review_dialogs(DAY,self.rows(),FakeModel(),time.monotonic()+10)
        self.assertEqual(done,[]);self.assertEqual(stats['skipped'],1)

    def test_waiting_dialogs_come_first(self):
        import dialogs
        d={1:[row(1,1,'05:00','a','private',title='A')]*5,2:[row(2,1,'05:00','b','private',title='B')]}
        self.assertEqual(dialogs.dialog_order(d,{'B'}),[2,1])

    def test_analyze_chats_reviews_dialogs_and_logs_only_numbers(self):
        import io,contextlib
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            result=digest.analyze_chats(DAY,self.rows(),'/tmp',budget_minutes=10,model_factory=FakeModel)
        self.assertEqual(result['dialogs'][0]['plans'][0]['what'],'Кофе')
        self.assertEqual(result['stats']['messages'],2)
        log=out.getvalue()
        self.assertNotIn('латте',log);self.assertNotIn('Аня',log)
        self.assertIn('"completion_tokens": 50',log)


class Collection(unittest.TestCase):
    def test_collect_keeps_links_skips_delivery_bot_and_marks_kinds(self):
        import asyncio,tempfile,types
        from pathlib import Path
        import core
        class TextUrl:
            def __init__(self,url):self.url=url
        TextUrl.__name__='MessageEntityTextUrl'
        def message(mid,text,hour,urls=(),buttons=(),mentioned=False,out=False):
            m=types.SimpleNamespace(id=mid,message=text,date=datetime.datetime(2026,12,20,hour,tzinfo=datetime.timezone.utc),
                out=out,reply_to_msg_id=None,sender_id=1,mentioned=mentioned,
                reply_markup=types.SimpleNamespace(rows=[types.SimpleNamespace(buttons=[types.SimpleNamespace(url=b) for b in buttons])]))
            m.get_entities_text=lambda:[(TextUrl(u),'тут') for u in urls]
            return m
        dialogs=[types.SimpleNamespace(id=-1001,name='AI канал',is_user=False,is_group=False,is_channel=True,entity=types.SimpleNamespace(username='aichan')),
                 types.SimpleNamespace(id=999,name='THelp bot',is_user=True,is_group=False,is_channel=False,entity=types.SimpleNamespace(bot=True)),
                 types.SimpleNamespace(id=5,name='Друг',is_user=True,is_group=False,is_channel=False,entity=types.SimpleNamespace(bot=False))]
        messages={-1001:[message(1,'Скидка',10,urls=['https://a.com/x'],buttons=['https://b.com/y'])],999:[message(2,'old report',9)],5:[message(3,'привет',8,mentioned=True)]}
        earlier={5:[types.SimpleNamespace(id=2,message='вчера',date=datetime.datetime(2026,12,19,20,tzinfo=datetime.timezone.utc),out=True,reply_to_msg_id=None)]}
        class Client:
            async def iter_dialogs(self,limit=None):
                for d in dialogs:yield d
            async def iter_messages(self,dialog,limit=None,offset_date=None):
                if limit==20:
                    for m in earlier.get(dialog.id,[]):yield m
                    return
                for m in messages[dialog.id]:yield m
        with tempfile.TemporaryDirectory() as tmp:
            store=core.Store(Path(tmp)/'s.sqlite3')
            start=datetime.datetime(2026,12,20,tzinfo=datetime.timezone.utc)
            sid=asyncio.run(core.collect(Client(),store,start,start+datetime.timedelta(days=1),skip_ids={999}))
            rows=store.page(sid)['items']
        self.assertEqual({r['chat_id'] for r in rows},{-1001,5})
        context=[r for r in rows if r.get('context')]
        self.assertEqual([(r['chat_id'],r['text']) for r in context],[(5,'вчера')])
        rows=[r for r in rows if not r.get('context')]
        post=next(r for r in rows if r['chat_id']==-1001)
        self.assertEqual(post['urls'],['https://a.com/x','https://b.com/y'])
        self.assertEqual(post['chat_username'],'aichan')
        chat=next(r for r in rows if r['chat_id']==5)
        self.assertEqual(chat['urls'],[]);self.assertTrue(chat['mentioned']);self.assertIsNone(chat['chat_username'])


if __name__=='__main__':unittest.main()
