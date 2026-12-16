import concurrent.futures
import gzip
import io
import json
import sqlite3
import tempfile
import threading
import urllib.error
import unittest
from pathlib import Path
from unittest.mock import patch

import app


class SpeedTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/'test.db'
        db = patch.object(app, 'DB', self.path)
        db.start()
        self.addCleanup(db.stop)
        self.addCleanup(app.REVIEW_CACHE.clear)
        self.item = dict(id='c', title='Original', people=[], report={}, warnings=[], links=[])
        # Start from the two tables used by the previous release.
        db = sqlite3.connect(self.path)
        with db:
            db.execute('CREATE TABLE campaigns(id TEXT PRIMARY KEY,data TEXT NOT NULL)')
            db.execute('CREATE TABLE settings(name TEXT PRIMARY KEY,data TEXT NOT NULL)')
            db.execute('INSERT INTO campaigns VALUES (?,?)',('c',json.dumps(self.item)))
        db.close()
        app.initialize()

    def test_lazy_upgrade_invalidation_and_deletion(self):
        with app.connect() as db:
            self.assertEqual(db.execute('SELECT data FROM campaigns').fetchone()[0],json.dumps(self.item))
            original = app.summary_batch(db,['c'])
        app.initialize()
        with patch.object(app,'overview',side_effect=AssertionError('reparsed cached campaign')):
            with app.connect() as db:
                self.assertEqual(app.summary_batch(db,['c']),original)
            self.assertEqual(app.inventory()[2],{'c':'Original'})
        with app.connect() as db:
            db.execute('UPDATE campaigns SET data=? WHERE id=?',(json.dumps(dict(self.item,title='New')),'c'))
            self.assertEqual(json.loads(app.summary_batch(db,['c']))[0]['title'],'New')
            db.execute('DELETE FROM campaigns')
            self.assertEqual(app.summary_batch(db,['c']),'[]')

    def test_partial_retains_valid_cache_and_review(self):
        with app.connect() as db:
            app.summary_batch(db,['c'])
            before = db.execute('SELECT revision FROM campaign_index').fetchone()
        with patch.object(app,'reader_review',return_value={'x':1}) as review:
            app.review_payload('')
            app.save_snapshot(dict(self.item,warnings=['incomplete']),{'c'})
            app.review_payload('')
            self.assertEqual(review.call_count,1)
            with app.connect() as db:
                self.assertEqual(before,db.execute('SELECT revision FROM campaign_index').fetchone())
            app.save_snapshot(dict(self.item,title='New'),{'c'})
            app.review_payload('')
            self.assertEqual(review.call_count,2)
            app.save_setting('retry_ids',['x'])
            app.review_payload('')
            self.assertEqual(review.call_count,3)

    def test_activity_pages_overlap_but_merge_in_order(self):
        both = threading.Barrier(2)
        def fetch(path,params):
            start=params['offset']
            if start:
                both.wait(timeout=3)
            return dict(total_items=2300,emails=[{'email_id':i} for i in range(start,min(start+1000,2300))])
        with concurrent.futures.ThreadPoolExecutor(1) as pool, patch.object(app,'PREFETCH',pool), patch.object(app,'api',side_effect=fetch):
            result=app.pages('test','emails')
        self.assertEqual([p['email_id'] for p in result],list(range(2300)))

    def test_overlapping_activity_pages_rejected(self):
        data=[dict(total_items=1001,emails=[dict(email_id=str(i)) for i in range(1000)]),
              dict(total_items=1001,emails=[dict(email_id='999')])]
        with patch.object(app,'api',side_effect=data), self.assertRaisesRegex(ValueError,'Overlapping'):
            app.pages('test','emails')

    def test_gzip_and_metrics_no_ids(self):
        stream=io.BytesIO(gzip.compress(b'{"ok":true}'))
        stream.headers={'Content-Encoding':'gzip'}
        stats=dict(requests=0,retries=0,endpoints={})
        with patch.object(app,'KEY','sample-us1'), patch.object(app,'SYNC_START',1), patch.object(app,'STATE',stats), patch.object(app.HTTP,'open',return_value=stream):
            self.assertTrue(app.api('reports/private-id/email-activity')['ok'])
        self.assertEqual(stats['requests'],1)
        self.assertEqual(list(stats['endpoints']),['email-activity'])

    def test_one_campaign_fetches_independent_reports_concurrently(self):
        barrier=threading.Barrier(4)
        def request(path,params=None):
            barrier.wait(timeout=3)
            if path=='reports/c':
                return dict(id='c',emails_sent=0,opens={},clicks={})
            return dict(total_items=0,emails=[],urls_clicked=[],unsubscribes=[])
        with concurrent.futures.ThreadPoolExecutor(6) as pool, patch.object(app,'ENDPOINTS',pool), patch.object(app,'api',side_effect=request):
            self.assertFalse(app.report(dict(id='c',send_time=app.now_iso()))['warnings'])

    def test_shared_throttle_respects_retry_after(self):
        from unittest.mock import Mock
        clock = [100.0]
        def advance(delay):
            clock[0] += delay
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.side_effect = advance
        responses = [urllib.error.HTTPError('https://example.com',429,'slow',{'Retry-After':'3'},None),
                     io.BytesIO(b'{"ok":true}')]
        with patch.object(app,'KEY','test-us1'), patch.object(app,'STOP',stop), \
                patch.object(app,'THROTTLE_UNTIL',0), patch.object(app.time,'monotonic',side_effect=lambda:clock[0]), \
                patch.object(app.HTTP,'open',side_effect=responses):
            self.assertTrue(app.api('campaigns')['ok'])
            self.assertEqual(app.THROTTLE_UNTIL,103)
            self.assertEqual(clock[0],103)

    def test_legacy_replace_invalidates_cache(self):
        with app.connect() as db:
            app.summary_batch(db,['c'])
            db.execute("INSERT OR REPLACE INTO campaigns VALUES (?,?)",('c',json.dumps(dict(self.item,title='Changed'))))
            self.assertIsNone(db.execute('SELECT summary FROM campaign_index').fetchone()[0])
        self.assertEqual(app.inventory()[2],{'c':'Changed'})
