"""Local Mailchimp analytics. Standard-library runtime; API key stays in memory."""
import base64, calendar, concurrent.futures, datetime as dt, hashlib, json, os, re, secrets, sqlite3, sys, threading, time, urllib.error, urllib.parse, urllib.request, webbrowser
import http.client
import ssl
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
ROOT = Path(getattr(sys, '_MEIPASS', Path(__file__).parent))
# Frozen bundles extract resources temporarily; keep data beside the real EXE.
PROGRAM_DIR = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parent
DATA = PROGRAM_DIR / 'data'
DATA.mkdir(parents=True, exist_ok=True)
DB = DATA / 'campaigns.sqlite3'
TOKEN = secrets.token_urlsafe(32)
KEY = ''
LOCK = threading.Lock()
STATE = {'running': False, 'message': 'Ready'}

def connect():
    db = sqlite3.connect(DB)
    db.execute('CREATE TABLE IF NOT EXISTS campaigns (id TEXT PRIMARY KEY, data TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, data TEXT NOT NULL)')
    return db

def setting(name, default=None):
    with connect() as db:
        row = db.execute('SELECT data FROM settings WHERE name=?', (name,)).fetchone()
    return json.loads(row[0]) if row else default

def save_setting(name, data):
    with connect() as db:
        db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', (name, json.dumps(data)))

def api(path, params=None):
    if not re.fullmatch(r'[A-Za-z0-9]+-us\d+', KEY):
        raise ValueError('Enter a valid Mailchimp API key ending in -usXX.')
    url = 'https://' + KEY.rsplit('-', 1)[1] + '.api.mailchimp.com/3.0/' + path
    if params: url += '?' + urllib.parse.urlencode(params)
    auth = base64.b64encode(('local:' + KEY).encode()).decode()
    for attempt in range(5):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={'Authorization': 'Basic ' + auth}), timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < 4:
                time.sleep(min(30, 2 ** attempt)); continue
            raise ValueError('Mailchimp returned HTTP %s. Check API access and retry.' % e.code) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException, json.JSONDecodeError) as e:
            reason = getattr(e, 'reason', e)
            if isinstance(reason, ssl.SSLCertVerificationError):
                raise ValueError('TLS certificate verification failed. Check Windows certificates or your network security software; verification has not been disabled.') from None
            if attempt < 4:
                time.sleep(min(30, 2 ** attempt)); continue
            raise ValueError(f'Connection failed after 5 attempts ({type(reason).__name__}). Check your connection and retry.') from None
    raise ValueError('Mailchimp is unavailable')

def required_field(record, field, context, expected=str):
    if not isinstance(record, dict) or field not in record:
        raise ValueError(f'Mailchimp response mismatch in {context}: missing "{field}". This is a response parsing issue, not an invalid API key message.')
    value = record[field]
    if not isinstance(value, expected) or (expected is str and not value):
        raise ValueError(f'Mailchimp response mismatch in {context}: invalid "{field}".')
    return value

def pages(path, field, **params):
    result = []
    while True:
        data = api(path, dict(params, count=1000, offset=len(result)))
        batch = required_field(data, field, 'paginated ' + field, list)
        result.extend(batch)
        if not batch or len(result) >= data.get('total_items', len(result)): return result

def report(c):
    cid = urllib.parse.quote(required_field(c, 'id', 'campaign details'), safe='')
    r = api('reports/' + cid)
    activity = pages('reports/' + cid + '/email-activity', 'emails')
    links = pages('reports/' + cid + '/click-details', 'urls_clicked')
    unsub = {required_field(x, 'email_address', 'campaign unsubscribes').lower() for x in pages('reports/' + cid + '/unsubscribed', 'unsubscribes')}
    names = {}
    first_names = {}
    last_names = {}
    list_id = c.get('recipients', {}).get('list_id')
    if list_id:
        for member in pages('lists/' + urllib.parse.quote(list_id, safe='') + '/members', 'members'):
            fields = member.get('merge_fields', {})
            last_names[member.get('email_address', '').lower()] = str(fields.get('LNAME') or '').strip()
            first_names[member.get('email_address', '').lower()] = str(fields.get('FNAME') or '').strip()
            names[member.get('email_address', '').lower()] = member.get('full_name') or ' '.join(str(fields.get(k) or '').strip() for k in ('FNAME', 'LNAME')).strip()
    people = []
    for p in activity:
        email = required_field(p, 'email_address', 'recipient activity')
        events = required_field(p, 'activity', 'recipient activity', list)
        clicks = [e for e in events if e.get('action') == 'click']
        people.append({'email': email, 'name': names.get(email.lower(), p.get('full_name', '')), 'first_name': first_names.get(email.lower(), p.get('first_name', '')), 'last_name': last_names.get(email.lower(), p.get('last_name', '')), 'clicks': len(clicks), 'links': len({e.get('url') for e in clicks}), 'latest': max((e.get('timestamp', '') for e in clicks), default=''), 'events': events, 'excluded': email.lower() in unsub or any(e.get('action') == 'bounce' for e in events)})
    return {'id': c['id'], 'title': c.get('settings', {}).get('title') or r.get('campaign_title', ''), 'subject': c.get('settings', {}).get('subject_line', ''), 'audience': r.get('list_name') or c.get('recipients', {}).get('list_name', 'Unknown'), 'audience_id': c.get('recipients', {}).get('list_id', ''), 'sent': c.get('send_time', ''), 'report': r, 'people': people, 'links': links, 'synced': dt.datetime.now(dt.timezone.utc).isoformat()}

def cutoff(now=None):
    now = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone(dt.timedelta(hours=8)))
    # Include today's reporting day; weekend launches use Friday.
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    while start.weekday() >= 5:
        start -= dt.timedelta(days=1)
    remaining = 13
    while remaining:
        start -= dt.timedelta(days=1)
        if start.weekday() < 5:
            remaining -= 1
    return start.isoformat()


def error_message(error):
    # Never expose raw network exception text, headers, or response bodies.
    if isinstance(error, ValueError):
        return str(error)
    if isinstance(error, KeyError):
        field = error.args[0] if error.args else ''
        if field in {'id', 'account_id', 'email_address', 'activity'}:
            return f'Mailchimp response is missing the required field "{field}".'
        return 'Unexpected response structure (KeyError). No response values were logged.'
    if isinstance(error, sqlite3.Error):
        return 'Local database write failed. Check free disk space and folder permissions.'
    return f'Sync interrupted ({type(error).__name__}).'

def sync(selected=None):
    if not LOCK.acquire(False): return
    STATE.update(running=True, message='Connecting to Mailchimp…', total=0, completed=0, failed=0, active=[], failures=[])
    try:
        account = required_field(api(''), 'account_id', 'account information')
        previous = setting('account')
        if previous and previous != account: raise ValueError('This database belongs to another account. Delete local data before switching accounts.')
        save_setting('account', account)
        if selected:
            campaigns = [api('campaigns/' + urllib.parse.quote(selected, safe=''))]
        else:
            params = {'status': 'sent'}
            if setting('initial_complete'): params['since_send_time'] = cutoff()
            campaigns = pages('campaigns', 'campaigns', **params)
        for campaign in campaigns:
            required_field(campaign, 'id', 'campaign listing')
        # Resume incomplete initial imports at campaign boundaries. Recent sends
        # are refreshed again once the initial import has completed.
        if not selected and not setting('initial_complete'):
            with connect() as db:
                saved = {row[0] for row in db.execute('SELECT id FROM campaigns')}
            campaigns = [c for c in campaigns if c['id'] not in saved]
        failures = []
        completed = 0
        STATE['message'] = f'Downloading {len(campaigns)} campaigns; large reports can take several minutes…'
        STATE['total'] = len(campaigns)
        active_lock = threading.Lock()
        def download(c):
            with active_lock: STATE['active'] = STATE['active'] + [c['id']]
            try: return report(c)
            finally:
                with active_lock: STATE['active'] = [cid for cid in STATE['active'] if cid != c['id']]
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            futures = {pool.submit(download, c): c['id'] for c in campaigns}
            for future in concurrent.futures.as_completed(futures):
                try:
                    item = future.result()
                    with connect() as db:
                        db.execute('INSERT OR REPLACE INTO campaigns VALUES (?,?)', (item['id'], json.dumps(item)))
                    completed += 1
                except Exception as e:
                    failures.append(f"Campaign {futures[future]}: {error_message(e)}")
                STATE.update(completed=completed, failed=len(failures), failures=list(failures))
                STATE['message'] = f'Saved {completed} of {len(campaigns)} campaigns; {len(failures)} failed. Still syncing…'
        if failures:
            STATE['message'] = f'Sync incomplete: {completed} saved, {len(failures)} failed. ' + failures[0] + ' Click Sync campaigns to retry. Saved data is retained.'
        else:
            if not selected: save_setting('initial_complete', True)
            STATE['message'] = f'Sync complete: {completed} campaigns saved. Older history retained.'
    except Exception as e:
        STATE['message'] = error_message(e) + ' Click Sync campaigns to retry; saved data is retained.'
    finally:
        STATE['running'] = False
        STATE['finished_at'] = dt.datetime.now(dt.timezone.utc).isoformat()
        try:
            save_setting('last_sync', dict(STATE))
        except sqlite3.Error:
            STATE['message'] += ' Could not save sync history; check disk space and permissions.'
        finally:
            LOCK.release()

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def reply(self, data, status=200, content='application/json'):
        body = json.dumps(data).encode() if content == 'application/json' else data
        self.send_response(status); self.send_header('Content-Type', content); self.send_header('Cache-Control', 'no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.end_headers(); self.wfile.write(body)
    def allowed_host(self):
        return self.headers.get('Host') == f'127.0.0.1:{self.server.server_port}'
    def do_GET(self):
        if not self.allowed_host(): return self.reply({'error': 'Forbidden'}, 403)
        if self.path == '/': return self.reply((ROOT / 'index.html').read_bytes().replace(b'__TOKEN__', TOKEN.encode()), content='text/html; charset=utf-8')
        if self.headers.get('X-Local-Token') != TOKEN: return self.reply({'error': 'Forbidden'}, 403)
        if self.path == '/api/data':
            with connect() as db: campaigns = [json.loads(x[0]) for x in db.execute('SELECT data FROM campaigns')]
            return self.reply({'campaigns': campaigns, 'state': STATE if STATE.get('running') or STATE.get('finished_at') else setting('last_sync', STATE), 'preferences': setting('preferences', {}), 'templates': setting('templates', [{'name': 'Follow up', 'match': '', 'body': 'Hello {{first_name}},\n\nThank you for your interest in {{campaign}}. Please reply if you have any questions.'}]), 'connected': bool(KEY)})
        self.reply({'error': 'Not found'}, 404)
    def do_POST(self):
        global KEY
        if not self.allowed_host(): return self.reply({'error': 'Forbidden'}, 403)
        if self.headers.get('X-Local-Token') != TOKEN: return self.reply({'error': 'Forbidden'}, 403)
        try:
            length = int(self.headers.get('Content-Length', 0))
            if length > 100000: raise ValueError('Request too large')
            data = json.loads(self.rfile.read(length))
            if self.path == '/api/key':
                if STATE['running']: raise ValueError('Wait for syncing to finish')
                key = data['key'].strip()
                if not re.fullmatch(r'[A-Za-z0-9]+-us\d+', key): raise ValueError('Invalid API key format')
                KEY = key
            elif self.path == '/api/sync':
                if not KEY: raise ValueError('Enter your API key first')
                threading.Thread(target=sync, args=(data.get('id'),), daemon=True).start()
            elif self.path == '/api/preferences':
                allowed = {'audience', 'search', 'sort', 'pageSize'}
                save_setting('preferences', {k: str(v)[:200] for k,v in data.items() if k in allowed})
            elif self.path == '/api/templates': save_setting('templates', data['templates'])
            elif self.path == '/api/delete':
                if not LOCK.acquire(False): raise ValueError('Wait for syncing to finish')
                try:
                    with connect() as db:
                        db.execute('DELETE FROM campaigns'); db.execute('DELETE FROM settings')
                    KEY = ''
                    STATE.clear()
                    STATE.update(running=False, message='Local data deleted')
                finally: LOCK.release()
            else: return self.reply({'error': 'Not found'}, 404)
            self.reply({'ok': True})
        except (ValueError, KeyError): self.reply({'error': 'Invalid request, missing API key, or sync in progress.'}, 400)

if __name__ == '__main__':
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    url = f'http://127.0.0.1:{server.server_port}'
    print(url, flush=True)
    if '--no-browser' not in sys.argv: webbrowser.open(url)
    server.serve_forever()
