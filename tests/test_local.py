"""HTTP integration with real SQLite, loopback server and a synthetic Mailchimp account."""
import json
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

import app


class LocalSync(unittest.TestCase):
    def test_connect_manual_sync_and_targeted_retry(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(app, 'DB', Path(folder)/'history.sqlite3'), \
                patch.object(app, 'KEY', ''), patch.object(app, 'STATE', {'running':False}):
            app.initialize()
            server=app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
            worker=threading.Thread(target=server.serve_forever,daemon=True)
            worker.start()
            def call(path, data=None):
                url=f'http://127.0.0.1:{server.server_port}/api/'+path
                body=json.dumps(data).encode() if data is not None else None
                request=urllib.request.Request(url,body,{'X-Local-Token':app.TOKEN})
                with urllib.request.urlopen(request,timeout=5) as response:
                    return json.load(response)

            def run(mode):
                call('sync',{'mode':mode})
                for _ in range(100):
                    state=call('status')['state']
                    if not state['running']:
                        return state
                    time.sleep(.02)
                self.fail('Local sync did not finish')

            campaign=dict(id='one',settings={'title':'Synthetic'},send_time=app.now_iso(),recipients={'list_id':'list'})
            history=[]
            def remote(path,params=None):
                history.append(path)
                if path=='':
                    return {'account_id':'fake'}
                if path=='campaigns':
                    self.assertIn('since_send_time',params)
                    return dict(total_items=2,campaigns=[campaign,campaign])
                if path=='campaigns/one':
                    return campaign
                if path=='reports/one':
                    return dict(id='one',emails_sent=1,opens={},clicks={'clicks_total':1})
                if path.endswith('click-details') and history.count(path)==1:
                    raise ValueError('HTTP 404')
                event=dict(action='click',timestamp='2026-12-13T16:00:00Z',url='https://example.com')
                if path.endswith('email-activity'):
                    return dict(total_items=1,emails=[dict(email_address='a@example.com',activity=[event])])
                return dict(total_items=0,urls_clicked=[],unsubscribes=[],members=[])
            try:
                with patch.object(app,'api',side_effect=remote):
                    call('key',{'key':'synthetic-us1'})
                    self.assertEqual(history,[''])
                    first=run('week')
                    self.assertEqual((first['total'],first['partial']),(1,1))
                    self.assertIn('click-details',first['partials'][0])
                    self.assertEqual(app.setting('retry_ids'),['one'])
                    self.assertEqual(run('retry')['completed'],1)
                    self.assertEqual(history.count('campaigns'),1)
                    self.assertEqual(app.setting('retry_ids'),[])
                    self.assertEqual(call('data')['campaign_ids'],['one'])
                    self.assertEqual(call('overview?id=one')[0]['people'][0]['clicks'],1)
                    self.assertFalse(call('batch?id=one')[0]['warnings'])
                    with app.connect() as db:
                        self.assertFalse(any('synthetic-us1' in row[0] for row in db.execute('SELECT data FROM settings UNION ALL SELECT data FROM campaigns')))
            finally:
                server.shutdown()
                server.server_close()
                worker.join()
