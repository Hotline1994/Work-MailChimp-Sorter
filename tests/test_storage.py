import contextlib
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app


class StorageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / 'campaigns.sqlite3'
        db = patch.object(app, 'DB', self.db)
        db.start()
        self.addCleanup(db.stop)
        app.initialize()
        app.save_setting('retry_ids', ['saved'])
        app.save_snapshot(dict(id='history', people=[], report={}, links=[], warnings=[]), {'history','saved'})

    def test_blocked_sidecar_is_named_before_sqlite_opens(self):
        sidecar = Path(str(self.db) + '-shm')
        sidecar.touch()
        with patch.object(app.os, 'access', side_effect=lambda path, mode: path != sidecar), \
                patch.object(app, 'connect') as connect:
            with self.assertRaises(PermissionError) as failure:
                app.check_database()
            self.assertIn(str(sidecar), app.error_message(failure.exception))
            connect.assert_not_called()

    def test_offline_check_rollback(self):
        with app.connect() as db:
            before = list(db.iterdump())
        with contextlib.redirect_stdout(io.StringIO()) as output:
            app.check_database()
        self.assertIn('1 campaigns, 1 queued IDs', output.getvalue())
        with app.connect() as db:
            self.assertEqual(list(db.iterdump()), before)

    def test_missing_database_is_not_created_by_check(self):
        missing = self.db.with_name('missing.db')
        with patch.object(app, 'DB', missing), self.assertRaises(ValueError):
            app.check_database()
        self.assertFalse(missing.exists())

    def test_real_readonly_preflight_blocks_network(self):
        original = sqlite3.connect
        def readonly(*args, **kwargs):
            return original(self.db.as_uri() + '?mode=ro', uri=True)
        with patch.object(app.sqlite3,'connect',side_effect=readonly), patch.object(app,'api') as api:
            app.sync()
            api.assert_not_called()
            self.assertIn('SQLITE_READONLY',app.STATE['message'])
            self.assertIn(str(self.db),app.STATE['message'])
            self.assertFalse(app.LOCK.locked())
        self.assertEqual(app.setting('retry_ids'),['saved'])

    def test_loss_during_refresh_keeps_history_and_queue(self):
        campaigns = [{'id':'history'}] + [{'id':str(i)} for i in range(10)]
        def report(c):
            return dict(c, people=[], report={'changed':True}, warnings=[], links=[])
        real_save = app.save_snapshot
        def fail(item,pending,writer):
            writer.execute('PRAGMA query_only=ON')
            real_save(item,pending,writer)
        with patch.object(app,'api',return_value={'account_id':'test'}), \
             patch.object(app,'pages',return_value=campaigns), \
             patch.object(app,'report',side_effect=report) as download, \
             patch.object(app,'save_snapshot',side_effect=fail):
            app.sync(mode='all')
        self.assertLessEqual(download.call_count,3)
        self.assertEqual(app.STATE['failed'],1)
        self.assertIn('SQLITE_READONLY',app.STATE['message'])
        self.assertFalse(app.STOP.is_set())
        self.assertEqual(set(app.setting('retry_ids')), {'saved'} | {c['id'] for c in campaigns})
        with app.connect() as db:
            self.assertEqual(db.execute('SELECT id FROM campaigns').fetchall(),[('history',)])
            self.assertNotIn('changed',db.execute('SELECT data FROM campaigns').fetchone()[0])
        with patch.object(app,'api',side_effect=lambda path: {'id':path.split('/')[-1]} if path else {'account_id':'test'}), \
             patch.object(app,'report',side_effect=report):
            app.sync(mode='retry')
        self.assertEqual(app.setting('retry_ids'),[])
        self.assertEqual(app.STATE['completed'],12)
