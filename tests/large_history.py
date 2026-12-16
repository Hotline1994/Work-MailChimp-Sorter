"""Optional synthetic preservation check. Run with python -m tests.large_history or PYTHONPATH=. python tests/large_history.py."""
import json
import tempfile
import time
from pathlib import Path
from unittest.mock import patch
import app

with tempfile.TemporaryDirectory() as folder, patch.object(app, 'DB', Path(folder)/'synthetic.db'):
    app.initialize()
    person = dict(email='synthetic@example.com', events=[dict(action='open',timestamp='2026-12-11T02:30:00Z', padding='x'*850) for _ in range(1000)])
    with app.connect() as db:
        for i in range(490):
            row = dict(id=str(i),title='Synthetic',sent='2026-12-10T01:00:00Z',people=[person],report={},links=[],warnings=[])
            raw = json.dumps(row)
            db.execute('INSERT INTO campaigns VALUES (?,?)',(str(i),raw))
    start = time.monotonic()
    stats, partials, labels = app.inventory()
    print(stats, round(time.monotonic()-start,2),'seconds')
    assert stats['complete']==490 and not partials
    app.save_snapshot(dict(row,people=[],warnings=['Incomplete']),{row['id']})
    with app.connect() as db:
        assert db.execute('SELECT data FROM campaigns WHERE id=?',(row['id'],)).fetchone()[0] == raw
    print('Saved JSON unchanged')
