import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app


class InsightTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = patch.object(app, 'DB', Path(tmp.name) / 'history.sqlite3')
        db.start()
        self.addCleanup(db.stop)
        app.initialize()
        self.now = dt.datetime(2026, 8, 31, 15, tzinfo=app.SGT)

    def add(self, month, events=None, **fields):
        c = dict(id=str(month), title='Commentary', audience_id='a', audience='Test',
                 sent=f'2026-{month:02d}-01T02:00:00Z', synced=self.now.isoformat(),
                 open_tracking=True, people=[dict(email='READER@example.com', country='SG',
                 timezone='Asia/Singapore', status='subscribed', events=events or [])])
        c.update(fields)
        with app.connect() as db:
            db.execute('INSERT OR REPLACE INTO campaigns VALUES (?,?)',(c['id'],json.dumps(c)))

    def review(self):
        return app.reader_review('a',self.now)

    def test_conservative_review(self):
        for month in range(2,9):
            self.add(month)
        self.assertEqual(self.review()['start'],'2026-02-28')
        self.assertEqual(self.review()['readers'][0][0],'Review inactivity')
        for change in [{'open_tracking':None},{'warnings':['partial']},{'synced':'2026-08-01T00:00:00Z'}]:
            self.add(8,**change)
            self.assertEqual(self.review()['readers'][0][0],'Limited history')
        self.add(8)
        app.save_setting('retry_ids',['unavailable'])
        self.assertEqual(self.review()['readers'][0][0],'Limited history')

    def test_older_send_click_without_open_and_link_normalisation(self):
        self.add(1,[dict(action='click',url=f'https://example.com/n?note=2&utm_source={i}',timestamp=t)
                    for i,t in enumerate(['2026-02-27T16:00:00Z','2026-03-03T00:00:00Z'])])
        self.add(8)
        result=self.review()
        self.assertEqual(result['readers'][0][0],'Active')
        self.assertEqual(result['readers'][0][5:8],[1,0,2])
        self.assertEqual(result['links'][0][2:6],['https://example.com/n?note=2',2,2,1])
        self.assertEqual(result['links'][0][-1],'Commentary')
        self.assertFalse(app.reader_review('other',self.now)['readers'])

    def test_pairs_and_missing_history(self):
        self.add(8)
        self.assertEqual(self.review()['readers'][0][0],'Limited history')
        self.add(8,[dict(action='open',timestamp='2026-08-02T12:00:00Z')]*3)
        result=self.review()
        self.assertEqual(result['readers'][0][6],3)
        self.assertIn(['Country','SG',1,1,0,100,0],result['trends'])
        self.assertIn(['Domain','example.com',1,1,0,100,0],result['trends'])
        self.assertIn(['Send hour (SGT)','10:00',1,1,0,100,0],result['trends'])

    def test_diagnostic_never_returns_identifiers(self):
        def fake(path,params):
            if path=='campaigns':
                return {'campaigns':[{'id':'secret','recipients':{'list_id':'sensitive'}}]}
            if path.endswith('email-activity'):
                return dict(emails=[{'email_address':'personal@example.com'}],total_items=1)
            raise ValueError('Mailchimp HTTP 404 at /'+path)
        with patch.object(app,'api',side_effect=fake):
            result=app.api_check()
        self.assertEqual(result['email-activity'],'OK')
        self.assertEqual(result['Member fields'],'HTTP 404')
        self.assertNotRegex(str(result),'secret|sensitive|example.com')
        self.assertEqual(self.review()['sends'],0)
