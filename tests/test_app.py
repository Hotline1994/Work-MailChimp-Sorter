import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import app

class Tests(unittest.TestCase):
    def test_business_day_refresh_boundary(self):
        self.assertEqual(app.cutoff(dt.datetime(2026,4,30,tzinfo=dt.timezone.utc)), '2026-04-13T00:00:00+08:00')
        self.assertEqual(app.cutoff(dt.datetime(2026,12,13,16,tzinfo=dt.timezone.utc)), '2026-11-25T00:00:00+08:00')
        self.assertEqual(app.cutoff(dt.datetime(2026,1,1,tzinfo=dt.timezone.utc)), '2025-12-15T00:00:00+08:00')

    def test_weekend_refresh_uses_friday(self):
        friday = app.cutoff(dt.datetime(2026,12,11,4,tzinfo=dt.timezone.utc))
        for day in (12,13):
            self.assertEqual(app.cutoff(dt.datetime(2026,12,day,4,tzinfo=dt.timezone.utc)), friday)
        self.assertEqual(friday, '2026-11-24T00:00:00+08:00')

    def test_recipient_names(self):
        def pages(path, field):
            return {'emails':[{'email_address':'a@example.com','activity':[]}], 'members':[{'email_address':'a@example.com','merge_fields':{'FNAME':'Alice','LNAME':'Tan'}}]}.get(field, [])
        with patch.object(app,'api',return_value={}), patch.object(app,'pages',side_effect=pages):
            person = app.report({'id':'1','recipients':{'list_id':'audience'}})['people'][0]
            self.assertEqual(person['name'], 'Alice Tan')
            self.assertEqual(person['first_name'], 'Alice')
            self.assertEqual(person['last_name'], 'Tan')
    def test_pagination(self):
        with patch.object(app,'api',side_effect=[{'emails':[1,2],'total_items':3},{'emails':[3],'total_items':3}]):
            self.assertEqual(app.pages('x','emails'),[1,2,3])
    def test_report_ranking_data(self):
        def pages(path, field):
            if field=='emails': return [{'email_address':'a@example.com','activity':[{'action':'click','url':'x','timestamp':'2026-01-01'},{'action':'click','url':'x','timestamp':'2026-01-02'}]}]
            if field=='unsubscribes': return [{'email_address':'a@example.com'}]
            return []
        with patch.object(app,'api',return_value={}),patch.object(app,'pages',side_effect=pages):
            p=app.report({'id':'1'})['people'][0]
            self.assertEqual((p['clicks'],p['links'],p['excluded']),(2,1,True))
    def test_sqlite_retention(self):
        with tempfile.TemporaryDirectory() as d,patch.object(app,'DB',Path(d)/'test.db'):
            app.save_setting('templates',[{'name':'hello'}])
            self.assertEqual(app.setting('templates'),[{'name':'hello'}])
    def test_failed_initial_sync_not_marked_complete(self):
        with tempfile.TemporaryDirectory() as d,patch.object(app,'DB',Path(d)/'test.db'),patch.object(app,'api',return_value={'account_id':'a'}),patch.object(app,'pages',side_effect=ValueError('failure')):
            app.sync()
            self.assertFalse(app.setting('initial_complete',False))
            self.assertFalse(app.STATE['running'])
    def test_network_retry(self):
        import io
        import urllib.error
        with patch.object(app, 'KEY', 'test-us1'), patch.object(app.time, 'sleep'), patch.object(app.urllib.request, 'urlopen', side_effect=[urllib.error.URLError('offline'), io.BytesIO(b'{"ok": true}')]) as request:
            self.assertEqual(app.api(''), {'ok': True})
            self.assertEqual(request.call_count, 2)

    def test_parallel_failure_retains_other_campaigns_and_resumes(self):
        import threading
        barrier = threading.Barrier(3)
        def first_report(c):
            barrier.wait(timeout=5)  # All three workers must start concurrently.
            if c['id'] == 'bad': raise TimeoutError()
            return c
        campaigns = [{'id': x} for x in ['a', 'bad', 'b']]
        with tempfile.TemporaryDirectory() as d, patch.object(app, 'DB', Path(d)/'test.db'), patch.object(app, 'api', return_value={'account_id': 'a'}), patch.object(app, 'pages', return_value=campaigns):
            with patch.object(app, 'report', side_effect=first_report): app.sync()
            with app.connect() as db:
                self.assertEqual({r[0] for r in db.execute('SELECT id FROM campaigns')}, {'a', 'b'})
            self.assertFalse(app.setting('initial_complete', False))
            self.assertIn('TimeoutError', app.STATE['message'])
            history = app.setting('last_sync')
            self.assertEqual((history['total'], history['completed'], history['failed']), (3, 2, 1))
            self.assertEqual(history['active'], [])
            self.assertFalse(history['running'])
            with patch.object(app, 'report', side_effect=lambda c: c) as report:
                app.sync()
                self.assertEqual([call.args[0]['id'] for call in report.call_args_list], ['bad'])
            self.assertTrue(app.setting('initial_complete'))

    def test_preferences_http_roundtrip(self):
        import threading, json, urllib.request
        with tempfile.TemporaryDirectory() as d, patch.object(app, 'DB', Path(d)/'test.db'):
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
        with tempfile.TemporaryDirectory() as d, patch.object(app, 'DB', Path(d)/'test.db'), patch.object(app, 'api', return_value={}):
            app.sync()
            self.assertIn('account information: missing "account_id"', app.STATE['message'])
            self.assertFalse(app.setting('initial_complete', False))
            self.assertIsNone(app.setting('account'))

    def test_missing_recipient_email_is_not_silently_discarded(self):
        with patch.object(app,'api',return_value={}), patch.object(app,'pages',side_effect=[[{'activity':[]}],[],[]]):
            with self.assertRaisesRegex(ValueError, 'recipient activity: missing "email_address"'):
                app.report({'id':'c'})

    def test_missing_page_collection_is_not_an_empty_success(self):
        with patch.object(app,'api',return_value={'total_items':10}):
            with self.assertRaisesRegex(ValueError, 'missing "emails"'):
                app.pages('reports/c/email-activity','emails')

    def test_unknown_key_error_does_not_echo_values(self):
        self.assertNotIn('private-value', app.error_message(KeyError('private-value')))

if __name__=='__main__': unittest.main()
