"""Local Mailchimp analytics. Standard-library runtime; API key stays in memory."""
import base64, calendar, concurrent.futures, datetime as dt, hashlib, json, os, re, secrets, sqlite3, sys, threading, time, urllib.error, urllib.parse, urllib.request, webbrowser
import http.client
import ssl
import random
from collections import Counter
from contextlib import contextmanager, ExitStack
from email.utils import parsedate_to_datetime
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
ROOT = Path(getattr(sys, '_MEIPASS', Path(__file__).parent))
# Frozen bundles extract resources temporarily; keep data beside the real EXE.
PROGRAM_DIR = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parent
DATA = PROGRAM_DIR / 'data'
DB = DATA / 'campaigns.sqlite3'
TOKEN = secrets.token_urlsafe(32)
KEY = ''
LOCK = threading.Lock()
STATE = {'running': False, 'message': 'Ready'}
MEMBER_LOCK = threading.Lock()
MEMBER_CACHE = None

STOP = threading.Event()
SGT = dt.timezone(dt.timedelta(hours=8), 'Asia/Singapore')

class Stopped(Exception):
    pass

def check_stop():
    if STOP.is_set():
        raise Stopped()

def now_iso():
    return dt.datetime.now(dt.timezone.utc).isoformat()

def instant(value):
    try:
        parsed = dt.datetime.fromisoformat(value)
        return parsed.astimezone(SGT) if parsed.tzinfo else None
    except (ValueError,TypeError,OverflowError):
        return None

def verify_schema(db):
    for table,key in [('campaigns','id'),('settings','name')]:
        fields = {r[1]:(r[2].upper(),r[5]) for r in db.execute(f'PRAGMA table_info({table})')}
        if fields != {key:('TEXT',1),'data':('TEXT',0)}:
            raise ValueError('Unsupported database schema. Original database retained.')

@contextmanager
def connect():
    db = sqlite3.connect(DB, timeout=60)
    try:
        db.execute('PRAGMA busy_timeout=60000')
        with db:
            yield db
    finally:
        db.close()

def check_file_access():
    # Opening a read-only WAL database can itself create read-only sidecars.
    blocked = [str(path) for path in (DB.parent, DB, Path(str(DB)+'-wal'), Path(str(DB)+'-shm'))
               if path.exists() and not os.access(path, os.W_OK)]
    if blocked:
        raise PermissionError(13, 'Write access unavailable', ', '.join(blocked))


def initialize():
    DB.parent.mkdir(parents=True, exist_ok=True)
    check_file_access()
    with connect() as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
            verify_schema(db)
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('CREATE TABLE IF NOT EXISTS campaigns (id TEXT PRIMARY KEY, data TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, data TEXT NOT NULL)')


def check_writable(db):
    """Exercise the main database writer without committing a probe row."""
    db.execute('BEGIN IMMEDIATE')
    try:
        db.execute('INSERT INTO settings(name,data) VALUES (?,?)',
                   ('write_check:' + secrets.token_hex(16), 'null'))
    finally:
        db.rollback()


def check_database():
    if not DB.is_file():
        raise ValueError('No existing database here. Check the program folder before syncing.')
    check_file_access()
    with connect() as db:
        verify_schema(db)
        check_writable(db)
        count = db.execute('SELECT count(*) FROM campaigns').fetchone()[0]
        pending = db.execute("SELECT data FROM settings WHERE name='retry_ids'").fetchone()
    print(f'Write check passed. {count} campaigns, {len(json.loads(pending[0])) if pending else 0} queued IDs.')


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

class NoRedirect(urllib.request.HTTPRedirectHandler):
    # Never forward Basic credentials to a redirect destination.
    def redirect_request(self, *args):
        return None

HTTP = urllib.request.build_opener(NoRedirect)

def api(path, params=None):
    if not re.fullmatch(r'[A-Za-z0-9]+-us\d+', KEY):
        raise ValueError('Enter a valid Mailchimp API key ending in -usXX.')
    url = 'https://' + KEY.rsplit('-', 1)[1] + '.api.mailchimp.com/3.0/' + path
    if params: url += '?' + urllib.parse.urlencode(params)
    auth = base64.b64encode(('local:' + KEY).encode()).decode()
    for attempt in range(5):
        check_stop()
        try:
            with HTTP.open(urllib.request.Request(url, headers={'Authorization': 'Basic ' + auth}), timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < 4:
                STOP.wait(retry_delay(e.headers, attempt)); continue
            raise ValueError(f'Mailchimp HTTP {e.code} at /{path}.') from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException, json.JSONDecodeError) as e:
            reason = getattr(e, 'reason', e)
            if isinstance(reason, ssl.SSLCertVerificationError):
                raise ValueError('TLS certificate verification failed. Check Windows certificates or your network security software; verification has not been disabled.') from None
            if attempt < 4:
                STOP.wait(retry_delay(None, attempt)); continue
            raise ValueError(f'Connection at /{path} failed after 5 attempts ({type(reason).__name__}). Check your connection and retry.') from None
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
    total = None
    while True:
        check_stop()
        data = api(path, dict(params, count=1000, offset=len(result)))
        batch = required_field(data, field, 'paginated ' + field, list)
        result.extend(batch)
        size = required_field(data,'total_items',field,int)
        if total is None:
            total = size
        if size != total or len(result) > total or (not batch and len(result) < total):
            raise ValueError('Incomplete or changing pagination at /' + path)
        if len(result) == total:
            return result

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
            params = {'fields': 'members.email_address,members.status,members.location.country_code,members.location.timezone,members.full_name,members.merge_fields,total_items'}
            if cached.get('checked_at') and cached.get('location_fields'):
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
                save_setting(cache_key, {'checked_at': started.isoformat(), 'members': members, 'location_fields': True})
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
    if r.get('id') != c['id'] or not isinstance(r.get('emails_sent'),int):
        raise ValueError('reports: missing or mismatched report')
    if not instant(c.get('send_time')):
        warnings.append('campaigns: invalid send time')
    if not isinstance(r.get('clicks'),dict) or not isinstance(r.get('opens'),dict):
        warnings.append('reports: missing engagement totals')
    if len(activity) < r['emails_sent']:
        warnings.append('email-activity: fewer recipient records than sends')
    def optional(path, field):
        try:
            return pages(path, field), True
        except Exception as e:
            warnings.append(path + ": " + error_message(e))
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
    if any(not isinstance(link,dict) or not link.get('url') for link in links):
        warnings.append('click-details: invalid link records')
        links = [link for link in links if isinstance(link,dict) and link.get('url')]
    if not consent_known:
        warnings.append('Campaign unsubscribe information incomplete; recipients excluded from follow-up eligibility.')
    names = {}; first_names = {}; last_names = {}; identities = {}; statuses = {}; locations = {}
    list_id = c.get('recipients', {}).get('list_id')
    if list_id:
        try:
            for member in audience_members(list_id):
                email = member.get('email_address', '').strip().lower()
                if not email: continue
                identities[hashlib.md5(email.encode()).hexdigest()] = email
                locations[email] = member.get('location') or {}
                statuses[email] = member.get('status')
                fields = member.get('merge_fields') or {}
                last_names[email] = str(fields.get('LNAME') or '').strip()
                first_names[email] = str(fields.get('FNAME') or '').strip()
                names[email] = member.get('full_name') or ' '.join(str(fields.get(k) or '').strip() for k in ('FNAME', 'LNAME')).strip()
        except sqlite3.Error:
            raise
        except Exception as e:
            warnings.append('lists/members unavailable: ' + error_message(e))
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
        if any(not isinstance(e,dict) or not e.get('action') for e in events):
            malformed += 1
        events = [e for e in events if isinstance(e, dict)]
        clicks = [e for e in events if e.get('action') == 'click']
        if not email:
            unresolved.append({'email_id': p.get('email_id'), 'events': events})
            continue
        key = email.lower()
        if any(not instant(e.get('timestamp')) or not e.get('url') for e in clicks):
            malformed += 1
        people.append({'email': email, 'name': names.get(key, p.get('full_name', '')), 'first_name': first_names.get(key, p.get('first_name', '')), 'last_name': last_names.get(key, p.get('last_name', '')), 'clicks': len(clicks), 'links': len({e['url'] for e in clicks if e.get('url')}), 'latest': max((e['timestamp'] for e in clicks if instant(e.get('timestamp'))), key=instant, default=''), 'events': events, 'country': locations.get(key,{}).get('country_code'), 'timezone': locations.get(key,{}).get('timezone'), 'status': statuses.get(key), 'excluded': statuses.get(key) not in (None,'subscribed') or not consent_known or key in unsub or hashlib.md5(key.encode()).hexdigest() in unsub_hashes or any(e.get('action') == 'bounce' for e in events)})
    check_stop()
    if sum(p['clicks'] for p in people) < (r.get('clicks') or {}).get('clicks_total',0):
        warnings.append('email-activity: clicks below report total')
    if unresolved: warnings.append(f'{len(unresolved)} recipient records without resolved email; retained separately, excluded from rankings.')
    if malformed: warnings.append(f'{malformed} recipient records with missing or malformed email-activity.')
    return {'id': c['id'], 'open_tracking': (c.get('tracking') or {}).get('opens'), 'title': c.get('settings', {}).get('title') or r.get('campaign_title') or c['id'], 'subject': c.get('settings', {}).get('subject_line', ''), 'audience': r.get('list_name') or c.get('recipients', {}).get('list_name', 'Unknown'), 'audience_id': c.get('recipients', {}).get('list_id', ''), 'sent': c.get('send_time', ''), 'report': r, 'people': people, 'links': links, 'synced': dt.datetime.now(dt.timezone.utc).isoformat(), 'warnings': warnings, 'unresolved': unresolved}

def cutoff(now=None, days=5):
    now = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone(dt.timedelta(hours=8)))
    # Include today's reporting day; weekend launches use Friday.
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    while start.weekday() >= 5:
        start -= dt.timedelta(days=1)
    remaining = days - 1
    while remaining:
        start -= dt.timedelta(days=1)
        if start.weekday() < 5:
            remaining -= 1
    return start.isoformat()


def is_readonly(error):
    return isinstance(error, sqlite3.Error) and (
        getattr(error, 'sqlite_errorcode', 0) & 255 == sqlite3.SQLITE_READONLY
        or 'readonly database' in str(error).lower()
    )


def error_message(error):
    # Never expose raw network exception text, headers, or response bodies.
    if isinstance(error, json.JSONDecodeError):
        return 'Invalid JSON in stored data or response.'
    if isinstance(error, ValueError):
        return str(error)
    if isinstance(error, KeyError):
        field = error.args[0] if error.args else ''
        if field in {'id', 'account_id', 'email_address', 'activity'}:
            return f'Mailchimp response is missing the required field "{field}".'
        return 'Unexpected response structure (KeyError). No response values were logged.'
    if is_readonly(error):
        code = getattr(error, 'sqlite_errorname', 'SQLITE_READONLY')
        return (f'{code}: SQLite cannot write to {DB}. Close all app copies. '
                'Back up the whole folder, including data and any WAL/SHM files. '
                'Use a writable local copy and run Check-Database.bat before retrying.')
    if isinstance(error, PermissionError):
        return f'Write access denied to {error.filename or DB}. Use a writable local copy of the entire folder. Keep all SQLite files together.'
    if isinstance(error, sqlite3.Error):
        return f'Local database operation failed ({getattr(error, "sqlite_errorname", type(error).__name__)}). Check free disk space, folder permissions and whether another app is using the database.'
    return f'Sync interrupted ({type(error).__name__}).'

def campaign_label(c):
    settings = c.get('settings') or {}
    title = settings.get('title') or settings.get('subject_line') or 'Untitled campaign'
    return f"{title} (ID: {c['id']})"


def verify_account():
    account = required_field(api(''), 'account_id', 'account information')
    previous = setting('account')
    if previous and previous != account:
        raise ValueError('Different Mailchimp account. Use a separate program folder.')
    return account


def inventory():
    with connect() as db:
        verify_schema(db)
        if db.execute('PRAGMA integrity_check').fetchone() != ('ok',):
            raise ValueError('SQLite integrity check failed. Sync blocked.')
        years, partials, dates, labels = {}, [], [], {}
        for cid, raw in db.execute('SELECT id,data FROM campaigns'):
            check_stop()
            item = json.loads(raw)
            if not isinstance(item,dict) or item.get('id') != cid or not isinstance(item.get('people'),list) or not isinstance(item.get('report'),dict):
                raise ValueError('Unsupported campaign record. Sync blocked.')
            labels[cid] = item.get('title') or cid
            if item.get('warnings') or item.get('unresolved') or item.get('partial'):
                partials.append(cid)
            sent = instant(item.get('sent'))
            year = str(sent.year) if sent else 'Unknown'
            if sent:
                dates.append(sent.date().isoformat())
            years[year] = years.get(year,0) + 1
        size = db.execute('PRAGMA page_count').fetchone()[0] * db.execute('PRAGMA page_size').fetchone()[0]
    last = setting('last_sync', {})
    success = setting('last_success') or (last.get('finished_at') if last.get('message','').startswith('Sync complete:') else None)
    return dict(total=len(labels), years=years, earliest=min(dates,default=None), latest=max(dates,default=None),
                partial=len(partials), complete=len(labels)-len(partials), size=size, success=success), partials, labels


def worklist(mode, selected, pending, labels):
    if selected or mode == 'retry':
        return [{'id': cid, 'lookup': True, 'settings': {'title': labels.get(cid)}} for cid in ([selected] if selected else sorted(pending))]
    params = {'status': 'sent'}
    start = None
    if mode != 'all':
        start = instant(cutoff(days={'week':5, 'month':22}[mode]))
        # Mailchimp describes "since" as strictly after. Include midnight.
        params['since_send_time'] = (start - dt.timedelta(seconds=1)).isoformat()
    result = {}
    for c in pages('campaigns','campaigns',**params):
        cid = required_field(c,'id','campaign listing')
        if start:
            sent = instant(c.get('send_time'))
            if not sent:
                raise ValueError('campaigns: missing or invalid send_time')
            if sent < start:
                continue
        result[cid] = c
    return list(result.values())


def coverage(item):
    # Preserve repeated events as well as distinct events when comparing refreshes.
    counts = Counter()
    for person in item['people']:
        email = person['email'].lower()
        counts[email] += 1
        for event in person['events']:
            counts[email,event.get('action'),event.get('timestamp'),event.get('url')] += 1
    return counts


def save_snapshot(item, pending, writer=None):
    cid = item['id']
    # Commit each campaign independently even when the connection is reused.
    with (writer if writer is not None else connect()) as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT data FROM campaigns WHERE id=?',(cid,)).fetchone()
        old = json.loads(row[0]) if row else None
        warnings = item['warnings']
        if old and not old.get('warnings'):
            old_urls = {link.get('url') for link in old.get('links',[])}
            new_urls = {link.get('url') for link in item['links']}
            if not old_urls <= new_urls or not coverage(old) <= coverage(item):
                warnings.append('Recipient activity or link coverage decreased.')
        if warnings and old and not old.get('warnings'):
            warnings.append('Previous complete snapshot retained.')
        else:
            db.execute('INSERT INTO campaigns(id,data) VALUES (?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data',
                       (cid,json.dumps(item)))
        if not warnings:
            db.execute('INSERT OR REPLACE INTO settings(name,data) VALUES (?,?)',
                       ('retry_ids',json.dumps(sorted(pending-{cid}))))
    if not warnings:
        pending.discard(cid)


def sync(selected=None, reserved=False, mode='week'):
    global MEMBER_CACHE
    if not reserved:
        if not LOCK.acquire(False):
            return
        STOP.clear()
    MEMBER_CACHE = {}
    STATE.update(running=True, message='Checking local database…', mode=mode, total=0, completed=0,
                 failed=0, partial=0, active=[], failures=[], partials=[], campaign_labels={},
                 saved_campaigns=[], finished_at=None, database=None)
    checked = False
    connections = ExitStack()
    try:
        check_file_access()
        writer = connections.enter_context(connect())
        verify_schema(writer)
        check_writable(writer)
        stats, partials, labels = inventory()
        stats['writable'] = True
        STATE.update(database=stats, message='Checking account and listing campaigns…')
        if stats['success'] and not setting('last_success'):
            save_setting('last_success',stats['success'])
        checked = True
        check_stop()
        account = verify_account()
        save_setting('account',account)
        pending = set(setting('retry_ids',[])) | set(partials)
        campaigns = worklist(mode, selected, pending, labels)
        pending.update(c['id'] for c in campaigns)
        save_setting('retry_ids',sorted(pending))
        STATE.update(total=len(campaigns), campaign_labels={c['id']:campaign_label(c) for c in campaigns},
                     message=f'Downloading {len(campaigns)} campaigns…')

        def download(c):
            check_stop()
            if c.get('lookup'):
                cid = c['id']
                c = api('campaigns/' + urllib.parse.quote(cid,safe=''))
                if c.get('id') != cid:
                    raise ValueError('campaigns: mismatched ID')
                STATE['campaign_labels'][cid] = campaign_label(c)
            return report(c)

        # Keep at most three large report objects live. Only this thread commits campaigns.
        queue = iter(campaigns)
        jobs = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            while True:
                while len(jobs) < 3 and not STOP.is_set():
                    c = next(queue,None)
                    if c is None:
                        break
                    jobs[pool.submit(download,c)] = c['id']
                STATE['active'] = list(jobs.values())
                if not jobs:
                    break
                future = next(concurrent.futures.as_completed(jobs))
                cid = jobs.pop(future)
                label = STATE['campaign_labels'][cid]
                try:
                    item = future.result()
                    save_snapshot(item,pending,writer)
                    if item['warnings']:
                        STATE['partials'].append(label + ': ' + ' | '.join(item['warnings']))
                    else:
                        STATE['saved_campaigns'].append(cid)
                except Stopped:
                    continue
                except Exception as exc:
                    STATE['failures'].append(label + ': ' + error_message(exc))
                    if is_readonly(exc) or isinstance(exc, PermissionError):
                        STOP.set()
                        for job in jobs:
                            job.cancel()
                        STATE.update(failed=len(STATE['failures']), message='Write access lost. Stopping downloads…')
                        raise
                STATE.update(completed=len(STATE['saved_campaigns']), partial=len(STATE['partials']), failed=len(STATE['failures']))
        check_stop()
        if STATE['failed'] or STATE['partial']:
            STATE['message'] = 'Sync incomplete. Use Retry Failed / Partial. ' + (STATE['failures'] or STATE['partials'])[0]
        else:
            if campaigns or mode in ('week','month','all'):
                save_setting('last_success',now_iso())
            STATE['message'] = f"Sync complete: {STATE['completed']} campaigns saved. Older history retained."
    except Stopped:
        STATE['message'] = 'Stopped. Saved campaigns retained. Use Retry Failed / Partial to resume listed work.'
    except Exception as exc:
        if is_readonly(exc) or isinstance(exc, PermissionError):
            checked = False
            detail = STATE['failures'][-1] if STATE['failures'] else error_message(exc)
            STATE['message'] = 'Sync blocked. ' + detail
        else:
            STATE['message'] = error_message(exc) + ' Saved campaigns retained.'
    finally:
        MEMBER_CACHE = None
        STATE.update(finished_at=now_iso(), active=[])
        try:
            connections.close()
            if checked:
                save_setting('last_sync',dict(STATE,running=False))
        except sqlite3.Error:
            STATE['message'] += ' Could not save sync history.'
        finally:
            STATE['running'] = False
            STOP.clear()
            LOCK.release()


def overview(c):
    # Retain only ranking fields and click events. Aggregate opens by local date.
    opens, people = {}, []
    for p in c['people']:
        clicks = []
        for e in p['events']:
            if e.get('action') == 'click':
                clicks.append({k:e.get(k) for k in ('action','timestamp','url')})
            elif e.get('action') == 'open':
                when = instant(e.get('timestamp'))
                if when and when.weekday() < 5:
                    day = when.date().isoformat()
                    opens[day] = opens.get(day,0) + 1
        if clicks:
            people.append(dict(p,events=clicks))
    c.pop('unresolved',None)
    c.update(people=people,opensByDay=opens,links=[])
    return c


def api_check():
    """Only fixed labels and outcome codes may leave this diagnostic."""
    results = {}
    def sample(label, path, params, valid):
        try:
            value = api(path, params)
            if valid(value):
                results[label] = 'OK'
                return value
            results[label] = 'Unexpected fields'
        except Exception as exc:
            code = re.search(r'Mailchimp HTTP (\d{3}) at /', str(exc))
            results[label] = 'HTTP ' + code[1] if code else 'Request failed'
        return {}

    result = sample('Sent campaigns', 'campaigns',
                    dict(status='sent', count=1, sort_field='send_time', sort_dir='DESC',
                         fields='campaigns.id,campaigns.recipients.list_id'),
                    lambda d: isinstance(d['campaigns'],list) and
                    (not d['campaigns'] or bool(d['campaigns'][0]['id'])))
    if result.get('campaigns'):
        c = result['campaigns'][0]
        prefix = 'reports/' + urllib.parse.quote(c['id'],safe='')
        sample('Report', prefix, dict(fields='emails_sent,clicks,opens'),
               lambda d: all(k in d for k in ('emails_sent','clicks','opens')))
        for endpoint, field in [('email-activity','emails'), ('click-details','urls_clicked'),
                                ('unsubscribed','unsubscribes'), ('sent-to','sent_to')]:
            sample(endpoint, prefix+'/'+endpoint, dict(count=1,fields=field+',total_items'),
                   lambda d: isinstance(d[field],list) and isinstance(d['total_items'],int))
        audience = c.get('recipients',{}).get('list_id')
        if audience:
            sample('Member fields','lists/'+urllib.parse.quote(audience,safe='')+'/members',
                   dict(count=1,fields='members.status,members.location.country_code,members.location.timezone,total_items'),
                   lambda d: isinstance(d['members'],list))
    elif result:
        results['Reports'] = 'No sent campaigns'
    return results


def link_key(url):
    try:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in ('http','https') or not parsed.hostname:
            return url
        args = [(k,v) for k,v in urllib.parse.parse_qsl(parsed.query,keep_blank_values=True)
                if not k.lower().startswith('utm_') and k.lower() not in ('mc_cid','mc_eid')]
        return urllib.parse.urlunsplit(parsed._replace(query=urllib.parse.urlencode(args)))
    except ValueError:
        return url


def reader_review(audience='', now=None):
    now = (now or dt.datetime.now(SGT)).astimezone(SGT)
    today = now.date()
    y, m = divmod(today.year*12 + today.month-7,12)
    start = dt.date(y,m+1,min(today.day,calendar.monthrange(y,m+1)[1]))
    readers, groups, repeated = {}, {}, {}
    pending = set(setting('retry_ids',[]))
    incomplete, stale, sends = 0, 0, 0
    with connect() as db:
        for cid, raw in db.execute('SELECT id,data FROM campaigns'):
            c = json.loads(raw)
            aid = c.get('audience_id','')
            if audience and aid != audience:
                continue
            sent, synced = instant(c.get('sent')), instant(c.get('synced'))
            recent = bool(sent and start <= sent.date() <= today)
            partial = bool(c.get('warnings') or c.get('unresolved') or cid in pending or not sent)
            if recent:
                sends += 1
                incomplete += int(partial)
                stale += int(not synced or synced.date() < today-dt.timedelta(days=7))
            for p in c['people']:
                email = p['email'].strip().lower()
                key = (aid,email)
                if not email:
                    continue
                events = []
                invalid = False
                for e in p['events']:
                    if e.get('action') not in ('open','click'):
                        continue
                    when = instant(e.get('timestamp'))
                    if not when:
                        invalid = True
                    elif start <= when.date() and when <= now:
                        events.append((when,e))
                if not recent and not events and not (sent and sent.date()<=start) and not invalid:
                    continue
                x = readers.setdefault(key,dict(name='',audience=c.get('audience',''),email=email,
                    sends=0, opens=0, clicks=0, active=0, last='', history=False, uncertain=False,
                    months=set(),status=None,stamp='', excluded=False))
                if sent and sent.date() <= start:
                    x['history'] = True
                if invalid or (recent and (partial or c.get('open_tracking') is not True)):
                    x['uncertain'] = True
                if recent:
                    x['sends'] += 1
                    x['months'].add(sent.strftime('%Y-%m'))
                    x['excluded'] |= bool(p.get('excluded'))
                if c.get('synced','') >= x['stamp']:
                    x.update(name=p.get('name') or x['name'],status=p.get('status'),stamp=c.get('synced',''))
                if events:
                    x['active'] += 1
                opened = clicked = False
                for when,e in events:
                    x['last'] = max(x['last'],when.isoformat())
                    if e['action']=='open':
                        x['opens'] += 1
                        opened = True
                    else:
                        clicked = True
                        x['clicks'] += 1
                        if e.get('url'):
                            url = link_key(e['url'])
                            r = repeated.setdefault((key,url),dict(email=email,audience=x['audience'],url=url,
                                clicks=0,days=set(),campaigns={},last=''))
                            r['clicks'] += 1
                            r['days'].add(when.date())
                            r['campaigns'][cid] = c.get('title') or 'Untitled'
                            r['last'] = max(r['last'],when.isoformat())
                if recent and not partial and not any(e.get('action')=='bounce' for e in p['events']):
                    for dimension, label in [('Domain',email.rpartition('@')[2]),('Country',p.get('country')),
                                             ('Time zone',p.get('timezone')),('Send hour (SGT)',sent.strftime('%H:00'))]:
                        g = groups.setdefault((dimension,label or 'Unknown'),[0,0,0])
                        g[0] += 1
                        g[1] += int(opened)
                        g[2] += int(clicked)
    rows = []
    for x in readers.values():
        months = len(x.pop('months'))
        if not x['sends'] and not x['active']:
            continue
        reason = ''
        if x['active']:
            segment = 'Active'
        elif x['excluded'] or x['status'] != 'subscribed':
            segment = 'Excluded or unknown status'
        elif x['uncertain'] or not x['history'] or months < 6 or incomplete or stale or pending:
            segment = 'Limited history'
            reason = ', '.join(label for flag,label in [
                (x['uncertain'],'tracking or activity gaps'), (not x['history'],'under six months observed'),
                (months < 6,'sends in fewer than six months'), (incomplete,'partial reports'),
                (stale,'stale reports'), (pending,'pending retries')] if flag)
        else:
            segment = 'Review inactivity'
        rows.append([segment,x['audience'],x['name'],x['email'],x['sends'],x['active'],x['opens'],x['clicks'],x['last'],reason])
    rows.sort(key=lambda r:(-r[5],-r[7],-r[6],r[3]))
    links = [[r['email'],r['audience'],r['url'],r['clicks'],len(r['days']),len(r['campaigns']),r['last'], ' | '.join(r['campaigns'].values())]
             for r in repeated.values() if r['clicks']>1]
    links.sort(key=lambda r:(-r[4],-r[3]))
    trends = [[dim,label,n,o,k,round(100*o/n,1),round(100*k/n,1)] for (dim,label),(n,o,k) in groups.items()]
    trends.sort(key=lambda r:(-r[4],-r[2]))
    return dict(start=str(start),end=str(today),sends=sends,partial=incomplete,stale=stale,
                pending=len(pending),readers=rows,links=links,trends=trends)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def reply(self, data, status=200, content='application/json'):
        body = json.dumps(data).encode() if content == 'application/json' else data
        self.send_response(status)
        self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header('Content-Type', content); self.send_header('Cache-Control', 'no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.end_headers(); self.wfile.write(body)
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
            if self.path.startswith('/api/overview?') or self.path.startswith('/api/batch?'):
                ids = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get('id', [])
                if not 1 <= len(ids) <= 10:
                    return self.reply({'error': 'Invalid batch size'}, 400)
                with connect() as db:
                    rows = db.execute('SELECT data FROM campaigns WHERE id IN (' + ','.join('?' for _ in ids) + ')', ids).fetchall()
                if self.path.startswith('/api/overview?'):
                    return self.reply([overview(json.loads(row[0])) for row in rows])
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
                if not LOCK.acquire(False): raise ValueError('Sync already running')
                try:
                    KEY = key
                    verify_account()
                except Exception:
                    KEY = ''
                    raise
                finally:
                    LOCK.release()
            elif self.path in ('/api/check', '/api/review'):
                if not LOCK.acquire(False): raise ValueError('Wait for sync to finish.')
                try:
                    if self.path == '/api/check':
                        if not KEY: raise ValueError('Connect first.')
                        result = api_check()
                    else:
                        result = reader_review(data.get('audience',''))
                finally:
                    LOCK.release()
                return self.reply(result)
            elif self.path == '/api/stop':
                if STATE['running']:
                    STOP.set()
                    STATE['message'] = 'Stopping after in-flight requests…'
            elif self.path == '/api/sync':
                mode = data.get('mode','week')
                if mode not in ('week','month','all','retry'): raise ValueError('Unknown sync mode')
                if not LOCK.acquire(False): raise ValueError('Sync already running')
                if not KEY:
                    LOCK.release()
                    raise ValueError('Enter your API key first')
                STOP.clear()
                STATE.update(running=True, message='Starting sync…', total=0, completed=0, failed=0, partial=0, active=[], failures=[], partials=[], campaign_labels={}, saved_campaigns=[])
                try:
                    threading.Thread(target=sync, args=(data.get('id'), True, mode), daemon=True).start()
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
        except ValueError as exc: self.reply({'error': error_message(exc)},400)
        except KeyError: self.reply({'error': 'Invalid request, missing API key, or sync in progress.'}, 400)
        except sqlite3.Error as e: self.reply({'error': error_message(e)}, 500)

if __name__ == '__main__':
    try:
        if '--check-db' in sys.argv:
            print(f'Database location: {DB}')
            check_database()
            sys.exit(0)
        initialize()
    except (sqlite3.Error, OSError, ValueError) as e:
        print(error_message(e), file=sys.stderr)
        print(f'Database location: {DB}', file=sys.stderr)
        sys.exit(1)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    url = f'http://127.0.0.1:{server.server_port}'
    print(url, flush=True)
    if '--no-browser' not in sys.argv: webbrowser.open(url)
    server.serve_forever()
