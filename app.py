"""Local Mailchimp analytics. Standard-library runtime; API key stays in memory."""
import base64, calendar, concurrent.futures, datetime as dt, hashlib, json, os, re, secrets, sqlite3, sys, threading, time, urllib.error, urllib.parse, urllib.request, webbrowser
import http.client
import ssl
import random
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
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
MEMBER_LOCK = threading.Lock()
MEMBER_CACHE = None

@contextmanager
def connect():
    db = sqlite3.connect(DB, timeout=60)
    try:
        db.execute('PRAGMA busy_timeout=60000')
        with db:
            yield db
    finally:
        db.close()

def initialize():
    with connect() as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('CREATE TABLE IF NOT EXISTS campaigns (id TEXT PRIMARY KEY, data TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, data TEXT NOT NULL)')


def setting(name, default=None):
    with connect() as db:
        row = db.execute('SELECT data FROM settings WHERE name=?', (name,)).fetchone()
    return json.loads(row[0]) if row else default

def save_setting(name, data):
    with connect() as db:
        db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', (name, json.dumps(data)))

def retry_delay(headers, attempt):
    value = headers.get('Retry-After') if headers else None
    if value:
        try:
            return max(0, float(value))
        except ValueError:
            try:
                return max(0, (parsedate_to_datetime(value) - dt.datetime.now(dt.timezone.utc)).total_seconds())
            except (ValueError, TypeError, OverflowError):
                pass
    return min(30, 2 ** attempt) + random.uniform(0, 1)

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
                time.sleep(retry_delay(e.headers, attempt)); continue
            raise ValueError(f'Mailchimp HTTP {e.code} at /{path}.') from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException, json.JSONDecodeError) as e:
            reason = getattr(e, 'reason', e)
            if isinstance(reason, ssl.SSLCertVerificationError):
                raise ValueError('TLS certificate verification failed. Check Windows certificates or your network security software; verification has not been disabled.') from None
            if attempt < 4:
                time.sleep(retry_delay(None, attempt)); continue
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

def audience_members(list_id):
    # One refresh per audience per sync, shared by all campaign workers.
    with MEMBER_LOCK:
        if MEMBER_CACHE is not None and list_id in MEMBER_CACHE:
            result = MEMBER_CACHE[list_id]
            if isinstance(result, Exception):
                raise result
            return result
        try:
            account = setting('account')
            cache_key = 'member_names:' + str(account) + ':' + list_id
            cached = setting(cache_key, {}) if account else {}
            started = dt.datetime.now(dt.timezone.utc)
            params = {'fields': 'members.email_address,members.full_name,members.merge_fields,total_items'}
            if cached.get('checked_at'):
                # Overlap the boundary to avoid losing edits near the previous request.
                params['since_last_changed'] = (dt.datetime.fromisoformat(cached['checked_at']) - dt.timedelta(minutes=5)).isoformat()
            updates = pages('lists/' + urllib.parse.quote(list_id, safe='') + '/members', 'members', **params)
            members = dict(cached.get('members', {}))
            for member in updates:
                email = member.get('email_address')
                if isinstance(email, str) and email.strip():
                    members[email.lower()] = member
            result = list(members.values())
            # Save only after every page completes. This cache is for names, never consent.
            if account:
                save_setting(cache_key, {'checked_at': started.isoformat(), 'members': members})
            if MEMBER_CACHE is not None:
                MEMBER_CACHE[list_id] = result
            return result
        except Exception as error:
            if MEMBER_CACHE is not None:
                MEMBER_CACHE[list_id] = error
            raise

def report(c):
    cid = urllib.parse.quote(required_field(c, 'id', 'campaign details'), safe='')
    r = api('reports/' + cid)
    activity = pages('reports/' + cid + '/email-activity', 'emails')
    warnings = []
    def optional(path, field):
        try:
            return pages(path, field), True
        except Exception as e:
            warnings.append(error_message(e))
            return [], False
    links, _ = optional('reports/' + cid + '/click-details', 'urls_clicked')
    unsubs, consent_known = optional('reports/' + cid + '/unsubscribed', 'unsubscribes')
    unsub = set()
    unsub_hashes = set()
    for x in unsubs:
        email = x.get('email_address')
        if isinstance(email, str) and email.strip():
            unsub.add(email.strip().lower())
        elif x.get('email_id'):
            unsub_hashes.add(str(x['email_id']).lower())
        else:
            consent_known = False
    if not consent_known:
        warnings.append('Campaign unsubscribe information incomplete; recipients excluded from follow-up eligibility.')
    names = {}; first_names = {}; last_names = {}; identities = {}
    list_id = c.get('recipients', {}).get('list_id')
    if list_id:
        try:
            for member in audience_members(list_id):
                email = member.get('email_address', '').strip().lower()
                if not email: continue
                identities[hashlib.md5(email.encode()).hexdigest()] = email
                fields = member.get('merge_fields') or {}
                last_names[email] = str(fields.get('LNAME') or '').strip()
                first_names[email] = str(fields.get('FNAME') or '').strip()
                names[email] = member.get('full_name') or ' '.join(str(fields.get(k) or '').strip() for k in ('FNAME', 'LNAME')).strip()
        except Exception as e:
            warnings.append('Audience names unavailable: ' + error_message(e))
    # Historical recipient list can resolve hashes absent from the current audience.
    def address(p):
        email = p.get('email_address')
        return email.strip() if isinstance(email, str) and email.strip() else identities.get(str(p.get('email_id') or '').lower(), '')
    if any(not address(p) and p.get('email_id') for p in activity):
        sent, _ = optional('reports/' + cid + '/sent-to', 'sent_to')
        for member in sent:
            email = member.get('email_address')
            if isinstance(email, str) and email.strip():
                email = email.strip().lower()
                identities[hashlib.md5(email.encode()).hexdigest()] = email
    people = []; unresolved = []; malformed = 0
    for p in activity:
        email = address(p)
        events = p.get('activity')
        if not isinstance(events, list):
            malformed += 1
            continue
        events = [e for e in events if isinstance(e, dict)]
        clicks = [e for e in events if e.get('action') == 'click']
        if not email:
            unresolved.append({'email_id': p.get('email_id'), 'events': events})
            continue
        key = email.lower()
        people.append({'email': email, 'name': names.get(key, p.get('full_name', '')), 'first_name': first_names.get(key, p.get('first_name', '')), 'last_name': last_names.get(key, p.get('last_name', '')), 'clicks': len(clicks), 'links': len({e.get('url') for e in clicks}), 'latest': max((e.get('timestamp') or '' for e in clicks), default=''), 'events': events, 'excluded': not consent_known or key in unsub or hashlib.md5(key.encode()).hexdigest() in unsub_hashes or any(e.get('action') == 'bounce' for e in events)})
    if unresolved: warnings.append(f'{len(unresolved)} recipient records without resolved email; retained separately, excluded from rankings.')
    if malformed: warnings.append(f'{malformed} recipient records with missing activity.')
    return {'id': c['id'], 'title': c.get('settings', {}).get('title') or r.get('campaign_title', ''), 'subject': c.get('settings', {}).get('subject_line', ''), 'audience': r.get('list_name') or c.get('recipients', {}).get('list_name', 'Unknown'), 'audience_id': c.get('recipients', {}).get('list_id', ''), 'sent': c.get('send_time', ''), 'report': r, 'people': people, 'links': links, 'synced': dt.datetime.now(dt.timezone.utc).isoformat(), 'warnings': warnings, 'unresolved': unresolved}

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
        return f'Local database operation failed ({getattr(error, "sqlite_errorname", type(error).__name__)}). Check free disk space, folder permissions and whether another app is using the database.'
    return f'Sync interrupted ({type(error).__name__}).'

def campaign_label(c):
    settings = c.get('settings') or {}
    title = settings.get('title') or settings.get('subject_line') or 'Untitled campaign'
    return f"{title} (ID: {c['id']})"


def sync(selected=None, reserved=False):
    global MEMBER_CACHE
    if not reserved and not LOCK.acquire(False): return
    MEMBER_CACHE = {}
    STATE.update(running=True, message='Connecting to Mailchimp…', total=0, completed=0, failed=0, partial=0, active=[], failures=[], partials=[], campaign_labels={}, saved_campaigns=[])
    try:
        account = required_field(api(''), 'account_id', 'account information')
        previous = setting('account')
        if previous and previous != account: raise ValueError('This database belongs to another account. Delete local data before switching accounts.')
        save_setting('account', account)
        if selected:
            campaigns = [api('campaigns/' + urllib.parse.quote(selected, safe=''))]
        else:
            params = {'status': 'sent'}
            if setting('initial_complete') and not setting('retry_ids', []): params['since_send_time'] = cutoff()
            campaigns = pages('campaigns', 'campaigns', **params)
        for campaign in campaigns:
            required_field(campaign, 'id', 'campaign listing')
        # Resume incomplete initial imports at campaign boundaries. Recent sends
        # are refreshed again once the initial import has completed.
        if not selected and not setting('initial_complete'):
            with connect() as db:
                saved = {row[0] for row in db.execute('SELECT id FROM campaigns')}
            retry_ids = set(setting('retry_ids', []))
            campaigns = [c for c in campaigns if c['id'] not in saved or c['id'] in retry_ids]
        elif not selected and setting('retry_ids', []):
            retry_ids = set(setting('retry_ids', []))
            campaigns = [c for c in campaigns if c['id'] in retry_ids or c.get('send_time', '') >= cutoff()]
        failures = []
        partials = []
        pending = set(setting('retry_ids', [])) | {c['id'] for c in campaigns}
        save_setting('retry_ids', sorted(pending))
        completed = 0
        STATE['message'] = f'Downloading {len(campaigns)} campaigns; large reports can take several minutes…'
        STATE['total'] = len(campaigns)
        STATE['campaign_labels'] = {c['id']: campaign_label(c) for c in campaigns}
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
                        old = db.execute('SELECT data FROM campaigns WHERE id=?', (item['id'],)).fetchone()
                        if item['warnings'] and old and not json.loads(old[0]).get('warnings'):
                            item['warnings'].append('Previous complete snapshot retained instead of replacing it with partial data.')
                        else:
                            db.execute('INSERT OR REPLACE INTO campaigns VALUES (?,?)', (item['id'], json.dumps(item)))
                        if not item['warnings']:
                            pending.discard(item['id'])
                        db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', ('retry_ids', json.dumps(sorted(pending))))
                    if item['warnings']:
                        partials.append(f"{STATE['campaign_labels'][item['id']]}: " + '; '.join(item['warnings']))
                    else:
                        completed += 1
                        STATE['saved_campaigns'] = STATE['saved_campaigns'] + [item['id']]
                except Exception as e:
                    failures.append(f"{STATE['campaign_labels'][futures[future]]}: {error_message(e)}")
                STATE.update(completed=completed, failed=len(failures), failures=list(failures), partial=len(partials), partials=list(partials))
                STATE['message'] = f'Saved {completed} of {len(campaigns)} campaigns; {len(partials)} partial, {len(failures)} failed. Still syncing…'
        if failures or partials:
            STATE['message'] = f'Sync incomplete: {completed} saved, {len(partials)} partial, {len(failures)} failed. ' + (failures or partials)[0] + ' Click Sync campaigns to retry. Saved data is retained.'
        else:
            if not selected: save_setting('initial_complete', True)
            STATE['message'] = f'Sync complete: {completed} campaigns saved. Older history retained.'
    except Exception as e:
        STATE['message'] = error_message(e) + ' Click Sync campaigns to retry; saved data is retained.'
    finally:
        MEMBER_CACHE = None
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
        try:
            if self.path == '/api/data':
                with connect() as db:
                    ids = [x[0] for x in db.execute('SELECT id FROM campaigns ORDER BY id')]
                return self.reply({'campaign_ids': ids, 'state': STATE if STATE.get('running') or STATE.get('finished_at') else setting('last_sync', STATE), 'preferences': setting('preferences', {}), 'templates': setting('templates', [{'name': 'Follow up', 'match': '', 'body': 'Hello {{first_name}},\n\nThank you for your interest in {{campaign}}. Please reply if you have any questions.'}]), 'connected': bool(KEY)})
            if self.path == '/api/status':
                return self.reply({'state': STATE if STATE.get('running') or STATE.get('finished_at') else setting('last_sync', STATE), 'connected': bool(KEY)})
            if self.path.startswith('/api/batch?'):
                ids = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get('id', [])
                if not 1 <= len(ids) <= 10:
                    return self.reply({'error': 'Invalid batch size'}, 400)
                with connect() as db:
                    rows = db.execute('SELECT data FROM campaigns WHERE id IN (' + ','.join('?' for _ in ids) + ')', ids).fetchall()
                # Return stored JSON without constructing millions of Python objects.
                return self.reply(('[' + ','.join(x[0] for x in rows) + ']').encode(), content='application/json; charset=utf-8')
        except (sqlite3.Error, ValueError, OSError) as e:
            return self.reply({'error': error_message(e)}, 500)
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
                if not LOCK.acquire(False): raise ValueError('Sync already running')
                STATE.update(running=True, message='Starting sync…', total=0, completed=0, failed=0, partial=0, active=[], failures=[], partials=[], campaign_labels={}, saved_campaigns=[])
                try:
                    threading.Thread(target=sync, args=(data.get('id'), True), daemon=True).start()
                except Exception:
                    STATE['running'] = False
                    LOCK.release()
                    raise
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
        except sqlite3.Error as e: self.reply({'error': error_message(e)}, 500)

if __name__ == '__main__':
    try:
        initialize()
    except (sqlite3.Error, OSError) as e:
        print(error_message(e), file=sys.stderr)
        print(f'Database location: {DB}', file=sys.stderr)
        sys.exit(1)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    url = f'http://127.0.0.1:{server.server_port}'
    print(url, flush=True)
    if '--no-browser' not in sys.argv: webbrowser.open(url)
    server.serve_forever()
