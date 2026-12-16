"""Offline timings. Run with PYTHONPATH=. python tests/benchmark.py 500 1000."""
import datetime as dt
import json
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch
from playwright.sync_api import sync_playwright
import app


def fake(path,params=None):
    time.sleep(.06)
    if not path:
        return {'account_id':'synthetic'}
    if path=='campaigns':
        return dict(total_items=12,campaigns=[dict(id=f'new{i}',send_time=app.now_iso(),recipients={'list_id':'list'}) for i in range(12)])
    if path.endswith('/members'):
        return dict(total_items=1000,members=[dict(email_address=f'user{i}@example.com') for i in range(1000)])
    if path.endswith('email-activity'):
        return dict(total_items=1000,emails=[dict(email_address=f'user{i}@example.com',activity=[]) for i in range(1000)])
    if path.endswith('click-details') or path.endswith('unsubscribed'):
        return dict(total_items=0,urls_clicked=[],unsubscribes=[])
    return dict(id=path.split('/')[1],emails_sent=1000,opens={},clicks={})


def measure(size, browser):
    with tempfile.TemporaryDirectory() as folder, patch.object(app,'DB',Path(folder)/'bench.db'),patch.object(app,'STATE',dict(running=False,message='Ready')):
        app.initialize()
        people=[]
        for i in range(1000):
            event=dict(action='click' if i%50==0 else 'open',url='https://example.com/n',timestamp='2026-03-11T02:30:00Z',padding='x'*720)
            people.append(dict(email=f'user{i}@example.com',name='Synthetic',events=[event],clicks=int(i%50==0),links=1))
        base=json.dumps(dict(people=people,report={'emails_sent':1000,'opens':{},'clicks':{}},audience='Test',audience_id='a',links=[],warnings=[]))
        n=size*1024**2//len(base)
        with app.connect() as db:
            for i in range(n):
                head=json.dumps(dict(id=str(i),title=f'Sample {i}',sent=(dt.datetime(2026,3,11,tzinfo=dt.timezone.utc)-dt.timedelta(days=i)).isoformat()))
                db.execute('INSERT INTO campaigns VALUES (?,?)',(str(i),head[:-1]+','+base[1:]))
        print('MiB',round(app.DB.stat().st_size/1024**2),'campaigns',n,flush=True)
        server=app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            page=browser.new_page()
            page.set_default_timeout(120000)
            for run in ['first','repeat']:
                t=time.monotonic()
                page.goto(f'http://127.0.0.1:{server.server_port}')
                page.locator("#campaigns button").first.wait_for()
                assert page.evaluate("data.campaigns.length")==n
                print(run,'dashboard',round(time.monotonic()-t,3),'s',flush=True)
            print('filter ms',page.evaluate("""()=>{const t=performance.now();for(const v of ['Sample 1','Sample 4','']){$('search').value=v;render()}return Math.round((performance.now()-t)/3)}"""),flush=True)
            page.close()
            t=time.monotonic()
            with patch.object(app,'api',side_effect=fake) as calls:
                app.sync(mode='week')
                print('sync s',round(time.monotonic()-t,3),'requests',calls.call_count,flush=True)
                assert app.STATE['completed']==12,app.STATE['message']
        finally:
            server.shutdown()
            server.server_close()
            worker.join()


if __name__=='__main__':
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'])
        for size in sys.argv[1:] or ['500','1000']:
            measure(int(size),browser)
        browser.close()
