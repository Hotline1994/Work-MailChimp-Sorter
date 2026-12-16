import datetime as dt
import tempfile, json, sqlite3, hashlib
import unittest
from pathlib import Path
from unittest.mock import patch
import app

class Tests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        db = patch.object(app,'DB',Path(folder.name)/'test.db')
        db.start()
        self.addCleanup(db.stop)
        app.initialize()

    def test_business_day_refresh_boundary(self):
        self.assertEqual(app.cutoff(dt.datetime(2026,4,30,tzinfo=dt.timezone.utc)), '2026-04-24T00:00:00+08:00')
        self.assertEqual(app.cutoff(dt.datetime(2026,12,13,16,tzinfo=dt.timezone.utc)), '2026-12-08T00:00:00+08:00')
        self.assertEqual(app.cutoff(dt.datetime(2026,1,1,tzinfo=dt.timezone.utc)), '2025-12-26T00:00:00+08:00')

    def test_weekend_refresh_uses_friday(self):
        friday = app.cutoff(dt.datetime(2026,12,11,4,tzinfo=dt.timezone.utc))
        for day in (12,13):
            self.assertEqual(app.cutoff(dt.datetime(2026,12,day,4,tzinfo=dt.timezone.utc)), friday)
        self.assertEqual(friday, '2026-12-07T00:00:00+08:00')

    def test_recipient_names(self):
        def pages(path, field, **params):
            return {'emails':[{'email_address':'a@example.com','activity':[]}], 'members':[{'email_address':'a@example.com','merge_fields':{'FNAME':'Alice','LNAME':'Tan'}}]}.get(field, [])
        with patch.object(app,'api',return_value={'id':'1','emails_sent':1}), patch.object(app,'pages',side_effect=pages):
            person = app.report({'id':'1','recipients':{'list_id':'audience'}})['people'][0]
            self.assertEqual(person['name'], 'Alice Tan')
            self.assertEqual(person['first_name'], 'Alice')
            self.assertEqual(person['last_name'], 'Tan')
    def test_pagination(self):
        with patch.object(app,'api',side_effect=[{'emails':[1,2],'total_items':3},{'emails':[3],'total_items':3}]):
            self.assertEqual(app.pages('x','emails'),[1,2,3])
    def test_report_ranking_data(self):
        def pages(path, field, **params):
            if field=='emails': return [{'email_address':'a@example.com','activity':[{'action':'click','url':'x','timestamp':'2026-01-01'},{'action':'click','url':'x','timestamp':'2026-01-02'}]}]
            if field=='unsubscribes': return [{'email_address':'a@example.com'}]
            return []
        with patch.object(app,'api',return_value={'id':'1','emails_sent':1}),patch.object(app,'pages',side_effect=pages):
            p=app.report({'id':'1'})['people'][0]
            self.assertEqual((p['clicks'],p['links'],p['excluded']),(2,1,True))
    def test_sqlite_retention(self):
        with self.subTest():
            app.save_setting('templates',[{'name':'hello'}])
            self.assertEqual(app.setting('templates'),[{'name':'hello'}])
    def test_failed_initial_sync_not_marked_complete(self):
        with self.subTest(),patch.object(app,'api',return_value={'account_id':'a'}),patch.object(app,'pages',side_effect=ValueError('failure')):
            app.sync()
            self.assertFalse(app.setting('initial_complete',False))
            self.assertFalse(app.STATE['running'])
    def test_network_retry(self):
        import io
        import urllib.error
        with patch.object(app, 'KEY', 'test-us1'), patch.object(app.STOP,'wait'), patch.object(app.HTTP, 'open', side_effect=[urllib.error.URLError('offline'), io.BytesIO(b'{"ok": true}')]) as request:
            self.assertEqual(app.api(''), {'ok': True})
            self.assertEqual(request.call_count, 2)

    def test_parallel_failure_retains_other_campaigns_and_resumes(self):
        import threading
        barrier = threading.Barrier(3)
        def first_report(c):
            barrier.wait(timeout=5)  # All three workers must start concurrently.
            if c['id'] == 'bad': raise TimeoutError()
            return dict(c,people=[],report={},warnings=[],links=[])
        campaigns = [{'id': x,'send_time':app.now_iso()} for x in ['a', 'bad', 'b']]
        with self.subTest(), patch.object(app, 'api', side_effect=lambda path: {'id':'bad'} if path else {'account_id':'a'}), patch.object(app, 'pages', return_value=campaigns):
            with patch.object(app, 'report', side_effect=first_report): app.sync()
            with app.connect() as db:
                self.assertEqual({r[0] for r in db.execute('SELECT id FROM campaigns')}, {'a', 'b'})
            self.assertFalse(app.setting('initial_complete', False))
            self.assertIn('TimeoutError', app.STATE['message'])
            history = app.setting('last_sync')
            self.assertEqual((history['total'], history['completed'], history['failed']), (3, 2, 1))
            self.assertEqual(history['active'], [])
            self.assertFalse(history['running'])
            with patch.object(app, 'report', side_effect=lambda c: dict(c,people=[],report={},warnings=[],links=[])) as report:
                app.sync(mode='retry')
                self.assertEqual([call.args[0]['id'] for call in report.call_args_list], ['bad'])
            self.assertEqual(app.setting('retry_ids'),[])

    def test_preferences_http_roundtrip(self):
        import threading, json, urllib.request
        with self.subTest():
            server=app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            base=f'http://127.0.0.1:{server.server_port}'
            headers={'X-Local-Token':app.TOKEN,'Content-Type':'application/json'}
            try:
                body=json.dumps({'audience':'external','sort':'sent','pageSize':'25','search':'Briefing','key':'do-not-store'}).encode()
                with urllib.request.urlopen(urllib.request.Request(base+'/api/preferences',data=body,headers=headers)) as r:
                    self.assertEqual(r.status,200)
                with urllib.request.urlopen(urllib.request.Request(base+'/api/data',headers=headers)) as r:
                    prefs=json.load(r)['preferences']
                self.assertEqual(prefs,{'audience':'external','sort':'sent','pageSize':'25','search':'Briefing'})
            finally:
                server.shutdown();server.server_close();thread.join()

    def test_missing_account_field_is_actionable_and_not_completed(self):
        with self.subTest(), patch.object(app, 'api', return_value={}):
            app.sync()
            self.assertIn('account information: missing "account_id"', app.STATE['message'])
            self.assertFalse(app.setting('initial_complete', False))
            self.assertIsNone(app.setting('account'))

    def test_missing_recipient_email_is_not_silently_discarded(self):
        with patch.object(app,'api',return_value={'id':'1','emails_sent':1}), patch.object(app,'pages',side_effect=[[{'activity':[]}],[],[]]):
            item = app.report({'id':'1'})
            self.assertEqual(len(item['unresolved']),1)
            self.assertTrue(item['warnings'])

    def test_missing_page_collection_is_not_an_empty_success(self):
        with patch.object(app,'api',return_value={'total_items':10}):
            with self.assertRaisesRegex(ValueError, 'missing "emails"'):
                app.pages('reports/c/email-activity','emails')

    def test_unknown_key_error_does_not_echo_values(self):
        self.assertNotIn('private-value', app.error_message(KeyError('private-value')))


    def test_windows_are_explicit_even_with_retry_backlog(self):
        app.save_setting('retry_ids',['old'])
        app.save_setting('initial_complete',False)
        with patch.object(app,'api',return_value={'account_id':'a'}), patch.object(app,'pages',return_value=[]) as pages:
            for mode, days in [('week',5),('month',22),('all',None)]:
                app.sync(mode=mode)
                opts = {'status':'sent'}
                if days:
                    opts['since_send_time']=(app.instant(app.cutoff(days=days))-dt.timedelta(seconds=1)).isoformat()
                pages.assert_called_with('campaigns','campaigns',**opts)
        self.assertEqual(app.setting('retry_ids'),['old'])

    def test_inventory_and_preservation(self):
        old=dict(id='a',title='Test',people=[],report={},links=[],sent='2025-12-31T16:10:00Z',warnings=[])
        app.save_snapshot(old,{'a'})
        app.save_snapshot(dict(old,id='b',warnings=['partial']),{'b'})
        stats,partial,_=app.inventory()
        self.assertEqual((stats['years'],stats['complete'],partial),({'2026':2},1,['b']))
        pending={'a'}
        app.save_snapshot(dict(old,title='Bad',warnings=['404']),pending)
        self.assertEqual(pending,{'a'})
        with app.connect() as db:
            self.assertEqual(json.loads(db.execute("SELECT data FROM campaigns WHERE id='a'").fetchone()[0]),old)

    def test_preflight_blocks_incompatible_db(self):
        with app.connect() as db:
            db.execute('ALTER TABLE campaigns RENAME TO archived')
        with patch.object(app,'api') as request:
            app.sync()
            request.assert_not_called()
        self.assertIn('schema',app.STATE['message'])

    def test_premature_end(self):
        with patch.object(app,'api',return_value={'emails':[],'total_items':1}):
            with self.assertRaisesRegex(ValueError,'pagination'):
                app.pages('activity','emails')

    def test_cancel_preserves_queue(self):
        def stop(c):
            app.STOP.set()
            app.check_stop()
        with patch.object(app,'api',return_value={'account_id':'a'}), patch.object(app,'pages',return_value=[{'id':'a'}]), patch.object(app,'report',side_effect=stop):
            app.sync(mode='all')
        self.assertEqual(app.setting('retry_ids'),['a'])
        self.assertIn('Stopped',app.STATE['message'])
        self.assertFalse(app.LOCK.locked())

    def test_hash_recovery_and_optional_failure(self):
        def listing(path,field,**params):
            if field=='emails':
                return [{'email_id':hashlib.md5(b'a@example.com').hexdigest(),'activity':[]}]
            if field=='members':
                return [{'email_address':'A@example.com','status':'subscribed'}]
            if field=='unsubscribes':
                raise ValueError('404')
            return []
        with patch.object(app,'api',return_value={'id':'1','emails_sent':1}),patch.object(app,'pages',side_effect=listing):
            result=app.report({'id':'1','recipients':{'list_id':'a'},'send_time':app.now_iso()})
        person=result['people'][0]
        self.assertEqual((person['email'],person['status'],person['excluded']),('a@example.com','subscribed',True))
        self.assertIn('unsubscribed',' '.join(result['warnings']))

    def test_overview_keeps_only_clickers_and_weekday_opens(self):
        item=app.overview({'people':[{'events':[{'action':'open','timestamp':'2026-12-13T16:00:00Z'}]},{'events':[{'action':'click','url':'x'}]}]})
        self.assertEqual(item['opensByDay'],{'2026-12-14':1})
        self.assertEqual(len(item['people']),1)

    def test_same_size_incomplete_refresh_cannot_erase_click(self):
        item=dict(id='a',warnings=[],links=[],report={},people=[dict(email='a@example.com',events=[dict(action='click')])])
        app.save_snapshot(item,{'a'})
        new=dict(item,people=[dict(email='a@example.com',events=[dict(action='open')])])
        app.save_snapshot(new,{'a'})
        self.assertIn('retained',new['warnings'][-1])

    def test_retry_after(self):
        self.assertEqual(app.retry_delay({'Retry-After':'12'},0),12)

    def test_month_crosses_year(self):
        self.assertEqual(app.cutoff(dt.datetime(2026,1,1,tzinfo=dt.timezone.utc),22),'2025-12-03T00:00:00+08:00')

if __name__=='__main__': unittest.main()
