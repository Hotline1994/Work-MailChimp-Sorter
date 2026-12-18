"""Local Mailchimp analytics. Standard-library runtime; API key stays in memory."""
import base64, calendar, concurrent.futures, datetime as dt, hashlib, json, os, re, secrets, sqlite3, sys, threading, time, urllib.error, urllib.parse, urllib.request, webbrowser
import csv
import io
import http.client
import ssl
import random
import gzip
from collections import Counter
from contextlib import contextmanager, ExitStack, nullcontext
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
MEMBER_LOCKS = {}
ENDPOINTS = None
PREFETCH = None
REQUEST_LIMIT = threading.BoundedSemaphore(6)
METRICS_LOCK = threading.Lock()
THROTTLE_UNTIL = 0.0
SYNC_START = None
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

        # Keep raw snapshots authoritative even if an older app writes the file.
        db.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS outreach (
                campaign TEXT NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
                email TEXT NOT NULL, status TEXT NOT NULL,
                PRIMARY KEY(campaign,email)
            );
            CREATE TABLE IF NOT EXISTS campaign_index (
                id TEXT PRIMARY KEY, revision TEXT NOT NULL, title TEXT,
                sent TEXT, partial INTEGER, summary TEXT
            );
            CREATE TRIGGER IF NOT EXISTS index_campaign_insert AFTER INSERT ON campaigns
            BEGIN
                DELETE FROM campaign_index WHERE id=NEW.id;
                INSERT INTO campaign_index(id,revision) VALUES(NEW.id,hex(randomblob(12)));
            END;
            CREATE TRIGGER IF NOT EXISTS index_campaign_update AFTER UPDATE ON campaigns
            BEGIN
                DELETE FROM campaign_index WHERE id=OLD.id OR id=NEW.id;
                INSERT INTO campaign_index(id,revision) VALUES(NEW.id,hex(randomblob(12)));
            END;
            CREATE TRIGGER IF NOT EXISTS index_campaign_delete AFTER DELETE ON campaigns
            BEGIN
                DELETE FROM campaign_index WHERE id=OLD.id;
            END;
            INSERT OR IGNORE INTO campaign_index(id,revision)
                SELECT id,hex(randomblob(12)) FROM campaigns;
            COMMIT;
        """)

        if 'card' not in {row[1] for row in db.execute('PRAGMA table_info(campaign_index)')}:
            db.execute('ALTER TABLE campaign_index ADD COLUMN card TEXT')


def campaign_card(item):
    fields = ('id','title','subject','audience','audience_id','sent','warnings','synced','activity_started','partial')
    card = {key:item.get(key) for key in fields}
    card['partial'] = bool(item.get('warnings') or item.get('unresolved') or item.get('partial'))
    card['title'] = item.get('title') or item['id']
    report = item['report']
    card['report'] = {key:report[key] for key in
                      ('emails_sent','bounces','clicks','opens','unsubscribed') if key in report}
    return json.dumps(card,separators=(',',':'))


def card_batch(db, ids):
    # Index triggers invalidate cards on any change to the underlying campaign.
    cards, changes = [], []
    for cid in ids:
        row = db.execute('SELECT revision,card FROM campaign_index WHERE id=?',(cid,)).fetchone()
        if not row:
            continue
        revision, raw = row
        if not raw:
            source = db.execute('SELECT coalesce(i.summary,c.data) FROM campaign_index i '
                                'JOIN campaigns c ON c.id=i.id WHERE i.id=? AND i.revision=?',
                                (cid,revision)).fetchone()
            if not source:
                continue
            item = json.loads(source[0])
            metadata = validate_snapshot(cid,item)
            raw = campaign_card(item)
            changes.append((*metadata,raw,cid,revision))
        cards.append(raw)
    if changes:
        db.executemany('UPDATE campaign_index SET title=?,sent=?,partial=?,card=? WHERE id=? AND revision=?',changes)
    return '['+','.join(cards)+']'


def validate_snapshot(cid,item):
    if (not isinstance(item,dict) or item.get('id') != cid or
            not isinstance(item.get('people'),list) or not isinstance(item.get('report'),dict)):
        raise ValueError('Unsupported campaign record. Sync blocked.')
    return (item.get('title') or cid, item.get('sent') or '',
            int(bool(item.get('warnings') or item.get('unresolved') or item.get('partial'))))


def summary_batch(db, ids):
    # The version check prevents a slow overview read from overwriting a newer sync.
    results, changes = [], []
    for cid in ids:
        row = db.execute('SELECT revision,summary FROM campaign_index WHERE id=?',(cid,)).fetchone()
        if not row:
            continue
        revision, raw = row
        if raw is None:
            source = db.execute('SELECT data FROM campaigns WHERE id=?',(cid,)).fetchone()
            if not source:
                continue
            item = json.loads(source[0])
            metadata = validate_snapshot(cid,item)
            raw = json.dumps(overview(item),separators=(',',':'))
            changes.append((*metadata,raw,cid,revision))
        results.append(raw)
    if changes:
        db.executemany('''UPDATE campaign_index SET title=?,sent=?,partial=?,summary=?
                          WHERE id=? AND revision=?''',changes)
    return '['+','.join(results)+']'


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

def sync_status():
    started = SYNC_START
    if not STATE.get('running') and not STATE.get('finished_at'):
        return setting('last_sync',STATE)
    result = STATE.copy()
    if started is not None:
        result['elapsed'] = round(time.monotonic()-started, 2)
    return result


@contextmanager
def request_timer(path, attempt):
    if SYNC_START is None:
        yield
        return
    endpoint = path.split('/')[-1]
    if endpoint not in ('email-activity','members','sent-to','click-details','unsubscribed'):
        endpoint = 'reports' if path.startswith('reports/') else ('campaigns' if path else 'account')
    with METRICS_LOCK:
        STATE['requests'] += 1
        STATE['retries'] += int(attempt > 0)
    started = time.monotonic()
    try:
        yield
    finally:
        with METRICS_LOCK:
            metrics = STATE['endpoints'].copy()
            count, seconds = metrics.get(endpoint,(0,0))
            metrics[endpoint] = (count+1,round(seconds+time.monotonic()-started,3))
            STATE['endpoints'] = metrics


def api(path, params=None):
    if not re.fullmatch(r'[A-Za-z0-9]+-us\d+', KEY):
        raise ValueError('Enter a valid Mailchimp API key ending in -usXX.')
    url = 'https://' + KEY.rsplit('-', 1)[1] + '.api.mailchimp.com/3.0/' + path
    if params: url += '?' + urllib.parse.urlencode(params)
    auth = base64.b64encode(('local:' + KEY).encode()).decode()
    global THROTTLE_UNTIL
    for attempt in range(5):
        check_stop()
        try:
            with REQUEST_LIMIT:
                while THROTTLE_UNTIL > time.monotonic():
                    STOP.wait(THROTTLE_UNTIL-time.monotonic())
                    check_stop()
                check_stop()
                request = urllib.request.Request(url, headers={'Authorization':'Basic '+auth, 'Accept-Encoding':'gzip'})
                with request_timer(path,attempt), HTTP.open(request, timeout=60) as response:
                    if getattr(response,'headers',{}).get('Content-Encoding','').lower() == 'gzip':
                        with gzip.GzipFile(fileobj=response) as stream:
                            return json.load(stream)
                    return json.load(response)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < 4:
                delay = retry_delay(e.headers, attempt)
                if e.code == 429:
                    with METRICS_LOCK:
                        THROTTLE_UNTIL = max(THROTTLE_UNTIL,time.monotonic()+delay)
                STOP.wait(delay)
                continue
            raise ValueError(f'Mailchimp HTTP {e.code} at /{path}.') from None
        except (gzip.BadGzipFile, EOFError, urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException, json.JSONDecodeError) as e:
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
    if field == 'campaigns':
        params['fields'] = ('campaigns.id,campaigns.send_time,campaigns.settings.title,'
                            'campaigns.settings.subject_line,campaigns.recipients.list_id,'
                            'campaigns.recipients.list_name,campaigns.tracking.opens,total_items')
    elif field in ('emails','urls_clicked','unsubscribes','sent_to'):
        params['exclude_fields'] = '_links,'+field+'._links'
    result = []
    total = None
    seen = set()

    def fetch(offset):
        check_stop()
        data = api(path,dict(params,count=1000,offset=offset))
        return (required_field(data,field,'paginated '+field,list),
                required_field(data,'total_items',field,int))

    def append(response, offset):
        nonlocal total
        batch, size = response
        if total is None:
            total = size
        if (offset != len(result) or size != total or offset+len(batch) > total
                or (not batch and offset < total)):
            raise ValueError('Incomplete or changing pagination at /'+path)
        if field == 'emails' and size > 1000:
            keys = {p.get('email_id') or p.get('email_address') for p in batch}
            keys.discard(None)
            keys.discard('')
            if seen.intersection(keys):
                raise ValueError('Overlapping recipient pages at /'+path)
            seen.update(keys)
        result.extend(batch)

    append(fetch(0),0)
    while len(result) < total:
        offset = len(result)
        # Fetch two consecutive activity pages at a time. Always merge in source order.
        if PREFETCH is not None and field == 'emails' and total-offset > 1000 and offset % 1000 == 0:
            ahead = PREFETCH.submit(fetch,offset+1000)
            try:
                append(fetch(offset),offset)
                append(ahead.result(),offset+1000)
            finally:
                if not ahead.cancel():
                    concurrent.futures.wait([ahead])
        else:
            append(fetch(offset),offset)
    return result


def audience_members(list_id):
    # One refresh per audience per sync, shared by all campaign workers.
    with MEMBER_LOCK:
        lock = MEMBER_LOCKS.setdefault(list_id,threading.Lock())
    with lock:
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
            # Build the hash and name lookup once per audience, not per campaign.
            names, first, last, identities, statuses, locations = {}, {}, {}, {}, {}, {}
            for email, member in members.items():
                identities[hashlib.md5(email.encode()).hexdigest()] = email
                locations[email] = member.get('location') or {}
                statuses[email] = member.get('status')
                fields = member.get('merge_fields') or {}
                first[email] = str(fields.get('FNAME') or '').strip()
                last[email] = str(fields.get('LNAME') or '').strip()
                names[email] = member.get('full_name') or (first[email]+' '+last[email]).strip()
            result = names, first, last, identities, statuses, locations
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
    path = 'reports/' + cid
    warnings = []
    def optional(endpoint, field):
        try:
            return pages(endpoint, field), True
        except Stopped:
            raise
        except Exception as exc:
            warnings.append(endpoint + ": " + error_message(exc))
            return [], False

    # Use a conservative lower bound for multi-page activity requests.
    activity_started = now_iso()
    # Keep the campaign queue small while overlapping independent HTTP calls.
    if ENDPOINTS is None:
        r = api(path)
        activity = pages(path+'/email-activity','emails')
        links, _ = optional(path+'/click-details','urls_clicked')
        unsubs, consent_known = optional(path+'/unsubscribed','unsubscribes')
    else:
        jobs = [ENDPOINTS.submit(api,path),
                ENDPOINTS.submit(pages,path+'/email-activity','emails'),
                ENDPOINTS.submit(optional,path+'/click-details','urls_clicked'),
                ENDPOINTS.submit(optional,path+'/unsubscribed','unsubscribes')]
        try:
            r = jobs[0].result()
            activity = jobs[1].result()
            links, _ = jobs[2].result()
            unsubs, consent_known = jobs[3].result()
        finally:
            for job in jobs:
                job.cancel()
            concurrent.futures.wait([j for j in jobs if not j.cancelled()])
    if r.get('id') != c['id'] or not isinstance(r.get('emails_sent'),int):
        raise ValueError('reports: missing or mismatched report')
    if not instant(c.get('send_time')):
        warnings.append('campaigns: invalid send time')
    clicks_total = r['clicks'].get('clicks_total') if isinstance(r.get('clicks'),dict) else None
    if type(clicks_total) is not int or clicks_total < 0 or not isinstance(r.get('opens'),dict):
        warnings.append('reports: missing engagement totals')
    if len(activity) < r['emails_sent']:
        warnings.append('email-activity: fewer recipient records than sends')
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
            names, first_names, last_names, identities, statuses, locations = audience_members(list_id)
        except sqlite3.Error:
            raise
        except Exception as e:
            warnings.append('lists/members unavailable: ' + error_message(e))
    # Historical recipient list can resolve hashes absent from the current audience.
    def address(p):
        email = p.get('email_address')
        return email.strip() if isinstance(email, str) and email.strip() else identities.get(str(p.get('email_id') or '').lower(), '')
    if any(not address(p) and p.get('email_id') for p in activity):
        identities = identities.copy()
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
    if len({p['email'].lower() for p in people}) != len(people):
        raise ValueError('email-activity: duplicate recipient records. Retry this campaign.')
    if type(clicks_total) is int and sum(p['clicks'] for p in people) < clicks_total:
        warnings.append('email-activity: clicks below report total')
    if unresolved: warnings.append(f'{len(unresolved)} recipient records without resolved email; retained separately, excluded from rankings.')
    if malformed: warnings.append(f'{malformed} recipient records with missing or malformed email-activity.')
    return {'id': c['id'], 'activity_started': activity_started, 'open_tracking': (c.get('tracking') or {}).get('opens'), 'title': c.get('settings', {}).get('title') or r.get('campaign_title') or c['id'], 'subject': c.get('settings', {}).get('subject_line', ''), 'audience': r.get('list_name') or c.get('recipients', {}).get('list_name', 'Unknown'), 'audience_id': c.get('recipients', {}).get('list_id', ''), 'sent': c.get('send_time', ''), 'report': r, 'people': people, 'links': links, 'synced': dt.datetime.now(dt.timezone.utc).isoformat(), 'warnings': warnings, 'unresolved': unresolved}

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
        missing = []
        for cid,title,sent,partial,revision in db.execute('SELECT id,title,sent,partial,revision FROM campaign_index'):
            check_stop()
            if partial is None:
                raw = db.execute('SELECT data FROM campaigns WHERE id=?',(cid,)).fetchone()[0]
                title,sent,partial = validate_snapshot(cid,json.loads(raw))
                missing.append((title,sent,partial,cid,revision))
            labels[cid] = title
            if partial:
                partials.append(cid)
            sent = instant(sent)
            year = str(sent.year) if sent else 'Unknown'
            if sent:
                dates.append(sent.date().isoformat())
            years[year] = years.get(year,0) + 1
        if missing:
            db.executemany('UPDATE campaign_index SET title=?,sent=?,partial=? WHERE id=? AND revision=?', missing)
        size = db.execute('PRAGMA page_count').fetchone()[0] * db.execute('PRAGMA page_size').fetchone()[0]
    last = setting('last_sync', {})
    success = setting('last_success') or (last.get('finished_at') if last.get('message','').startswith('Sync complete:') else None)
    return dict(total=len(labels), years=years, earliest=min(dates,default=None), latest=max(dates,default=None),
                partial=len(partials), complete=len(labels)-len(partials), size=size, success=success), partials, labels


def worklist(mode, selected, pending, labels, now=None):
    now = (now or dt.datetime.now(SGT)).astimezone(SGT)
    week_start = now-dt.timedelta(hours=168)
    oldest = now-dt.timedelta(days=14)
    with connect() as db:
        known = dict(db.execute('SELECT id,sent FROM campaign_index'))

        def lookup(cid):
            return {'id': cid, 'lookup': True, 'send_time': known.get(cid),
                    'settings': {'title': labels.get(cid)}}

        if selected or mode == 'retry':
            ids = [selected] if selected else sorted(pending, key=lambda cid: known.get(cid) or '', reverse=True)
            return [lookup(cid) for cid in ids]

        # Read capture metadata only for the bounded catch-up interval.
        recent, captures = {}, {}
        for cid, value in known.items():
            sent = instant(value)
            if not sent or not oldest <= sent <= now:
                continue
            check_stop()
            recent[cid] = sent
            row = db.execute('SELECT card,partial FROM campaign_index WHERE id=?', (cid,)).fetchone()
            # A checkpoint needs both the request start and a consistent save time.
            card = json.loads(row[0]) if row and row[0] and not row[1] else {}
            capture, saved = instant(card.get('activity_started')), instant(card.get('synced'))
            captures[cid] = capture if capture and saved and sent <= capture <= saved <= now else None

    params = {'status': 'sent', 'sort_field': 'send_time', 'sort_dir': 'DESC'}
    start = None
    if mode != 'all':
        start = instant(cutoff(now, days={'week':5, 'month':22}[mode]))
        if mode == 'week':
            start = min(start, week_start)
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
    if mode == 'week':
        # Cover missed seven-day checkpoints without an implicit history import.
        lower = week_start
        watermark = instant(setting('week_started'))
        if watermark and watermark <= now:
            lower = max(lower, watermark)
        for cid, sent in recent.items():
            deadline = sent+dt.timedelta(hours=168)
            captured = captures.get(cid)
            if lower <= deadline <= now and (not captured or captured < deadline or cid in pending):
                result.setdefault(cid, lookup(cid))

    # A new historical import must not bury recent checkpoints.
    def priority(campaign):
        cid = campaign['id']
        sent = instant(campaign.get('send_time'))
        captured = captures.get(cid)
        if cid not in known and cid not in pending and sent and week_start <= sent <= now:
            return 0
        if cid in recent and sent:
            for hours in (24, 168):
                deadline = sent+dt.timedelta(hours=hours)
                if deadline <= now and (not captured or captured < deadline):
                    return 1
        return 2 if cid in pending else 3

    minimum = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    ordered = sorted(result.values(), key=lambda c: instant(c.get('send_time')) or minimum, reverse=True)
    return sorted(ordered, key=priority)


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
        old_complete = old and not (old.get('warnings') or old.get('partial') or old.get('unresolved'))
        if old_complete:
            old_urls = {link.get('url') for link in old.get('links',[])}
            new_urls = {link.get('url') for link in item['links']}
            if not old_urls <= new_urls or not coverage(old) <= coverage(item):
                warnings.append('Recipient activity or link coverage decreased.')
        if warnings and old_complete:
            warnings.append('Previous complete snapshot retained.')
        else:
            db.execute('INSERT INTO campaigns(id,data) VALUES (?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data',
                       (cid,json.dumps(item)))
            db.execute('UPDATE campaign_index SET title=?,sent=?,partial=?,card=? WHERE id=?',
                       (*validate_snapshot(cid,item),campaign_card(item),cid))
        if not warnings:
            db.execute('INSERT OR REPLACE INTO settings(name,data) VALUES (?,?)',
                       ('retry_ids',json.dumps(sorted(pending-{cid}))))
    if not warnings:
        pending.discard(cid)


def sync(selected=None, reserved=False, mode='week'):
    global MEMBER_CACHE, ENDPOINTS, PREFETCH, SYNC_START
    if not reserved:
        if not LOCK.acquire(False):
            return
        STOP.clear()
    MEMBER_CACHE = {}
    SYNC_START = time.monotonic()
    started_at = dt.datetime.now(SGT)
    STATE.update(running=True, message='Checking local database…', mode=mode, total=0, completed=0,
                 failed=0, partial=0, active=[], failures=[], partials=[], campaign_labels={}, campaign_sent={},
                 saved_campaigns=[], first_saved_seconds=None, finished_at=None, database=None, requests=0, retries=0, endpoints={}, check_seconds=0, save_seconds=0, elapsed=0)
    checked = False
    connections = ExitStack()
    try:
        check_file_access()
        writer = connections.enter_context(connect())
        verify_schema(writer)
        check_writable(writer)
        stats, partials, labels = inventory()
        STATE['check_seconds'] = round(time.monotonic()-SYNC_START,3)
        stats['writable'] = True
        STATE.update(database=stats, message='Checking account and listing campaigns…')
        if stats['success'] and not setting('last_success'):
            save_setting('last_success',stats['success'])
        checked = True
        check_stop()
        account = verify_account()
        save_setting('account',account)
        pending = set(setting('retry_ids',[])) | set(partials)
        campaigns = worklist(mode, selected, pending, labels, started_at)
        pending.update(c['id'] for c in campaigns)
        save_setting('retry_ids',sorted(pending))
        STATE.update(total=len(campaigns), campaign_sent={c['id']:c.get('send_time') for c in campaigns},
                     campaign_labels={c['id']:campaign_label(c) for c in campaigns},
                     message=f'Downloading {len(campaigns)} campaigns…')

        def download(c):
            check_stop()
            if c.get('lookup'):
                cid = c['id']
                c = api('campaigns/' + urllib.parse.quote(cid,safe=''))
                if c.get('id') != cid:
                    raise ValueError('campaigns: mismatched ID')
                STATE['campaign_labels'][cid] = campaign_label(c)
                STATE['campaign_sent'][cid] = c.get('send_time')
            return report(c)

        # Keep at most three large report objects live. Only this thread commits campaigns.
        ENDPOINTS = connections.enter_context(concurrent.futures.ThreadPoolExecutor(max_workers=6))
        PREFETCH = connections.enter_context(concurrent.futures.ThreadPoolExecutor(max_workers=3))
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
                    before_save = time.monotonic()
                    save_snapshot(item,pending,writer)
                    STATE['save_seconds'] += time.monotonic()-before_save
                    if item['warnings']:
                        STATE['partials'].append(label + ': ' + ' | '.join(item['warnings']))
                    else:
                        if not STATE['saved_campaigns']:
                            STATE['first_saved_seconds'] = round(time.monotonic()-SYNC_START, 2)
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
                if mode == 'week' and not selected:
                    save_setting('week_started', started_at.isoformat())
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
        MEMBER_LOCKS.clear()
        ENDPOINTS = PREFETCH = None
        STATE.update(elapsed=round(time.monotonic()-SYNC_START,2),save_seconds=round(STATE['save_seconds'],3))
        SYNC_START = None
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
    opens, people, dates = {}, [], {}
    for p in c['people']:
        clicks = []
        for e in p['events']:
            if e.get('action') == 'click':
                clicks.append({k:e.get(k) for k in ('action','timestamp','url')})
            elif e.get('action') == 'open':
                stamp = e.get('timestamp')
                if not isinstance(stamp,str):
                    continue
                if stamp not in dates:
                    when = instant(stamp)
                    dates[stamp] = when.date().isoformat() if when and when.weekday() < 5 else None
                day = dates[stamp]
                if day:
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


REVIEW_CACHE = {}
REVIEW_LOCK = threading.Lock()


def review_payload(audience):
    # WAL readers see one consistent snapshot without reserving the sync writer.
    with connect() as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        versions = tuple(db.execute('SELECT revision FROM campaign_index ORDER BY id'))
        row = db.execute("SELECT data FROM settings WHERE name='retry_ids'").fetchone()
        pending = tuple(json.loads(row[0])) if row else ()
        now = dt.datetime.now(SGT)
        key = (str(DB), audience, now.date(), versions, pending)
        cached = REVIEW_CACHE.get(key)
        if cached is not None:
            return cached
        REVIEW_CACHE.clear()
        report = reader_review(audience, now, db, pending)
    report['snapshot'] = now.isoformat(timespec='seconds')
    payload = json.dumps(report).encode()
    if len(payload) <= 16*1024*1024:
        REVIEW_CACHE[key] = payload
    return payload


def review_sources(db, audience):
    if audience:
        # Read the small overview first. Unindexed rows must still be examined.
        try:
            ids = db.execute("""SELECT id FROM campaign_index
                WHERE summary IS NULL OR json_extract(summary,'$.audience_id') IS NULL
                OR json_extract(summary,'$.audience_id')=?""",(audience,))
        except sqlite3.OperationalError as exc:
            if 'no such function' not in str(exc):
                raise
        else:
            for cid, in ids:
                yield cid, db.execute('SELECT data FROM campaigns WHERE id=?',(cid,)).fetchone()[0]
            return
    yield from db.execute('SELECT id,data FROM campaigns')


def engagement_segment(x, today, gaps):
    """Classify observed behaviour per audience, keeping negative evidence conservative."""
    if x['excluded'] or x['status'] != 'subscribed':
        return 'Excluded or unknown status', 'Verify status and exclusions before any action.'
    if not x['active']:
        if not x['history']:
            gaps.append('under six months observed')
        if len(x['months']) < 6:
            gaps.append('sends in fewer than six months')
        if gaps:
            return 'Limited history', ', '.join(gaps)
        return 'Review inactivity', 'No recorded opens or clicks in six months. Verify manually.'

    age = (today - dt.date.fromisoformat(x['last'][:10])).days
    if age >= 90:
        if sum(x['opportunities']) < 2:
            gaps.append('fewer than two sends in 90 days')
        if gaps:
            return 'Limited history', ', '.join(gaps)
        return 'Dormant', 'Last activity at least 90 days ago, within the six-month window.'

    current, previous = x['activity_windows']
    if not gaps and min(x['opportunities']) >= 2 and previous >= 2 and current*2 <= previous:
        return 'Declining', 'Active campaigns fell by at least half across the two 45-day periods.'
    if x['recent_campaigns'] >= 3 and len(x['recent_days']) >= 3 and age < 30:
        return 'Highly engaged', 'At least three campaigns and three days in 90 days, active in the last 30.'
    return 'Active', 'Recorded an open or click within 90 days.'


def reader_review(audience='', now=None, snapshot=None, retry_ids=None):
    now = (now or dt.datetime.now(SGT)).astimezone(SGT)
    today = now.date()
    y, m = divmod(today.year*12 + today.month-7,12)
    start = dt.date(y,m+1,min(today.day,calendar.monthrange(y,m+1)[1]))
    readers, groups, repeated = {}, {}, {}
    pending = set(setting('retry_ids',[]) if retry_ids is None else retry_ids)
    incomplete, stale, sends = 0, 0, 0
    with (nullcontext(snapshot) if snapshot is not None else connect()) as db:
        for cid, raw in review_sources(db,audience):
            c = json.loads(raw)
            aid = c.get('audience_id','')
            if audience and aid != audience:
                continue
            sent, synced = instant(c.get('sent')), instant(c.get('synced'))
            recent = bool(sent and start <= sent.date() <= today)
            partial = bool(c.get('warnings') or c.get('unresolved') or c.get('partial') or cid in pending or not sent)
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
                    if not when or when > now:
                        invalid = True
                    elif start <= when.date() and when <= now:
                        events.append((when,e))
                if not recent and not events and not (sent and sent.date()<=start) and not invalid:
                    continue
                x = readers.setdefault(key,dict(name='',audience=c.get('audience',''),email=email,
                    sends=0, opens=0, clicks=0, active=0, last='', history=False, uncertain=False,
                    months=set(),status=None,stamp='', excluded=False,
                    recent_days=set(),recent_campaigns=0,activity_windows=[0,0],opportunities=[0,0]))
                if sent and sent.date() <= start:
                    x['history'] = True
                if invalid or not sent or (recent and (partial or c.get('open_tracking') is not True)):
                    x['uncertain'] = True
                if recent:
                    x['sends'] += 1
                    x['months'].add(sent.strftime('%Y-%m'))
                    x['excluded'] |= bool(p.get('excluded')) or any(e.get('action')=='bounce' for e in p['events'])
                    send_age = (today-sent.date()).days
                    if 0 <= send_age < 90:
                        x['opportunities'][send_age // 45] += 1
                if c.get('synced','') >= x['stamp']:
                    x.update(name=p.get('name') or x['name'],status=p.get('status'),stamp=c.get('synced',''))
                if events:
                    x['active'] += 1
                opened = clicked = False
                windows = set()
                for when,e in events:
                    age = (today-when.date()).days
                    if age < 90:
                        x['recent_days'].add(when.date())
                        windows.add(age // 45)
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
                if windows:
                    x['recent_campaigns'] += 1
                for window in windows:
                    x['activity_windows'][window] += 1
                if recent and not partial and not any(e.get('action')=='bounce' for e in p['events']):
                    for dimension, label in [('Domain',email.rpartition('@')[2]),('Country',p.get('country')),
                                             ('Time zone',p.get('timezone')),('Send hour (SGT)',sent.strftime('%H:00'))]:
                        g = groups.setdefault((dimension,label or 'Unknown'),[0,0,0])
                        g[0] += 1
                        g[1] += int(opened)
                        g[2] += int(clicked)
    rows = []
    for x in readers.values():
        if not x['sends'] and not x['active']:
            continue
        gaps = [label for flag,label in [
            (x['uncertain'],'tracking or activity gaps'), (incomplete,'partial reports'),
            (stale,'stale reports'), (pending,'pending retries')] if flag]
        segment, reason = engagement_segment(x,today,gaps)
        if gaps and segment in ('Active','Highly engaged'):
            reason += ' Coverage gaps include ' + ', '.join(gaps) + '.'
        rows.append([segment,x['audience'],x['name'],x['email'],x['sends'],x['active'],
                     x['opens'],x['clicks'],x['last'],reason,len(x['recent_days']),
                     *x['activity_windows'],*x['opportunities'],x['status'] or 'Unknown'])
    rows.sort(key=lambda r:(-r[5],-r[7],-r[6],r[3]))
    rows.sort(key=lambda r:r[8], reverse=True)
    links = [[r['email'],r['audience'],r['url'],r['clicks'],len(r['days']),len(r['campaigns']),r['last'], ' | '.join(r['campaigns'].values())]
             for r in repeated.values() if r['clicks']>1]
    links.sort(key=lambda r:(-r[4],-r[3]))
    links.sort(key=lambda r:r[6], reverse=True)
    trends = [[dim,label,n,o,k,round(100*o/n,1),round(100*k/n,1)] for (dim,label),(n,o,k) in groups.items()]
    trends.sort(key=lambda r:(-r[4],-r[2]))
    return dict(start=str(start),end=str(today),sends=sends,partial=incomplete,stale=stale,
                pending=len(pending),readers=rows,links=links,trends=trends)


def domain_list(source):
    """Read a local one-column list or a CSV with a named domain column."""
    if not isinstance(source, str):
        raise ValueError('Choose a UTF-8 CSV file.')
    rows = csv.reader(io.StringIO(source.lstrip('\ufeff')), strict=True)
    column = None
    domains = set()
    single = False
    try:
        for row in rows:
            if not any(field.strip() for field in row):
                continue
            if column is None:
                headers = [col.strip().lower().replace('_',' ') for col in row]
                names = [i for i,h in enumerate(headers) if h in ('domain','domains','email domain')]
                if len(names)==1:
                    column = names[0]
                    continue
                if len(row)!=1:
                    raise ValueError('Include one column named domain.')
                column, single = 0, True
            if column >= len(row) or (single and len(row)!=1):
                raise ValueError(f'Missing or extra column on line {rows.line_num}.')
            domain = row[column].strip().lower().removeprefix('@').removesuffix('.')
            try:
                domain = domain.encode('idna').decode('ascii').lower()
            except UnicodeError:
                domain = ''
            parts = domain.split('.')
            if (len(domain)>253 or len(parts)<2 or parts[-1].isdigit() or
                any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part) for part in parts)):
                raise ValueError(f'Invalid domain on line {rows.line_num}. Use a domain without an address or URL.')
            domains.add(domain)
    except csv.Error:
        raise ValueError(f'Invalid CSV near line {rows.line_num}.') from None
    return sorted(domains)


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
                    # A successful refresh replaces the revision and clears its retry ID atomically.
                    # Read both from one snapshot so a concurrent save cannot bless a stale card.
                    db.execute('BEGIN')
                    revisions = dict(db.execute('SELECT id,revision FROM campaign_index ORDER BY sent DESC,id'))
                    row = db.execute("SELECT data FROM settings WHERE name='retry_ids'").fetchone()
                    retry_ids = json.loads(row[0]) if row else []
                return self.reply({'campaign_ids': list(revisions), 'revisions': revisions, 'retry_ids': retry_ids, 'state': sync_status(), 'excluded_domains': setting('excluded_domains', []), 'preferences': setting('preferences', {}), 'audiences': setting('audiences', {}), 'templates': setting('templates', [{'name': 'Follow up', 'match': '', 'body': 'Hello {{first_name}},\n\nThank you for your interest in {{campaign}}. Please reply if you have any questions.'}]), 'connected': bool(KEY)})
            if self.path == '/api/status':
                return self.reply({'state': sync_status(), 'connected': bool(KEY)})
            if self.path.startswith('/api/cards?'):
                ids = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get('id', [])
                if not 1 <= len(ids) <= 100:
                    return self.reply({'error': 'Invalid batch size'}, 400)
                with connect() as db:
                    payload = card_batch(db,ids)
                return self.reply(payload.encode(),content='application/json; charset=utf-8')
            if self.path.startswith('/api/overview?') or self.path.startswith('/api/batch?'):
                ids = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get('id', [])
                if self.path.startswith('/api/overview?') and 1 <= len(ids) <= 50:
                    with connect() as db:
                        payload = summary_batch(db,ids)
                    return self.reply(payload.encode(),content='application/json; charset=utf-8')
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
            if length < 0 or length > (4000000 if self.path=='/api/domains' else 100000): raise ValueError('Request too large')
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
            elif self.path == '/api/domains':
                domains = domain_list(data.get('csv'))
                if data.get('save') is True:
                    with connect() as db:
                        db.execute('BEGIN IMMEDIATE')
                        old = db.execute("SELECT data FROM settings WHERE name='excluded_domains'").fetchone()
                        if data.get('previous') != (json.loads(old[0]) if old else []):
                            raise ValueError('Domain list changed. Reload before editing.')
                        db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',
                                   ('excluded_domains',json.dumps(domains)))
                return self.reply({'domains':domains})
            elif self.path == '/api/audiences':
                mapping = {key:data.get(key,'') for key in ('Internal','External')}
                if any(not isinstance(v,str) or len(v)>200 for v in mapping.values()):
                    raise ValueError('Invalid audience')
                if mapping['Internal'] and mapping['Internal']==mapping['External']:
                    raise ValueError('Choose different lists for Internal and External.')
                save_setting('audiences',mapping)
            elif self.path == '/api/outreach':
                cid = data.get('id')
                if not isinstance(cid,str) or not cid:
                    raise ValueError('Choose a campaign.')
                with connect() as db:
                    if 'status' not in data:
                        return self.reply(dict(db.execute(
                            'SELECT email,status FROM outreach WHERE campaign=?',(cid,))))
                    email, status = data.get('email'), data['status']
                    if not isinstance(email,str) or not email or len(email)>512 or status not in ('Pending','Contacted','Dismissed'):
                        raise ValueError('Invalid follow-up details.')
                    db.execute('BEGIN IMMEDIATE')
                    if not db.execute('SELECT 1 FROM campaigns WHERE id=?',(cid,)).fetchone():
                        raise ValueError('Campaign unavailable.')
                    db.execute('INSERT OR REPLACE INTO outreach VALUES(?,?,?)',(cid,email.strip().lower(),status))
            elif self.path == '/api/review':
                if not REVIEW_LOCK.acquire(False):
                    raise ValueError('Another review is already running.')
                try:
                    result = review_payload(data.get('audience',''))
                finally:
                    REVIEW_LOCK.release()
                return self.reply(result,content='application/json; charset=utf-8')
            elif self.path == '/api/check':
                if not LOCK.acquire(False): raise ValueError('Wait for sync to finish.')
                try:
                    if not KEY: raise ValueError('Connect first.')
                    result = api_check()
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
                STATE.update(running=True, message='Starting sync…', total=0, completed=0, failed=0, partial=0, active=[], failures=[], partials=[], campaign_labels={}, campaign_sent={}, saved_campaigns=[], first_saved_seconds=None, finished_at=None)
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
                if not REVIEW_LOCK.acquire(False):
                    LOCK.release()
                    raise ValueError('Wait for the review to finish before deleting local data.')
                try:
                    with connect() as db:
                        db.execute('DELETE FROM outreach'); db.execute('DELETE FROM campaigns'); db.execute('DELETE FROM settings')
                    KEY = ''
                    REVIEW_CACHE.clear()
                    STATE.clear()
                    STATE.update(running=False, message='Local data deleted')
                finally:
                    REVIEW_LOCK.release()
                    LOCK.release()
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
