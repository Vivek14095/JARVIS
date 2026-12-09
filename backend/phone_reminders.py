"""Opt-in, persistent, single-recipient phone reminder escalation."""

import asyncio
import hashlib
import hmac
import importlib.util
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import asynccontextmanager, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from smart_actions import LOCAL_ORIGINS


DB_PATH = Path(__file__).with_name('phone_reminders.sqlite3')
SMS_DELAY = 2 * 60 * 1000
CALL_DELAY = 5 * 60 * 1000
VOICE_ONLY_DELAY = 5 * 60 * 1000
DAY_MS = 24 * 60 * 60 * 1000
DAILY_LIMIT = 5
MAX_ACTIVE = 20
MAX_SNOOZES = 3
CALL_CHALLENGE_TTL = 15 * 60 * 1000
GATEWAY_READY = threading.Event()
TRIAL_MODES = {'voice_only', 'trial_sms_then_voice'}
TRIAL_SMS_TEMPLATE = 'sms_appointment_reminders'


def now_ms():
    return int(time.time() * 1000)


@dataclass(frozen=True)
class PhoneConfig:
    enabled: bool
    account_sid: str
    auth_token: str
    sender: str
    recipient: str
    public_url: str
    mode: str = 'sms_then_call'
    test_enabled: bool = False
    auto_tunnel: bool = False

    @classmethod
    def from_env(cls):
        return cls(
            os.getenv('JARVIS_PHONE_ESCALATION_ENABLED', '').lower() in {'1', 'true', 'yes'},
            os.getenv('TWILIO_ACCOUNT_SID', '').strip(),
            os.getenv('TWILIO_AUTH_TOKEN', '').strip(),
            os.getenv('TWILIO_FROM_NUMBER', '').strip(),
            os.getenv('JARVIS_PHONE_TO_NUMBER', '').strip(),
            os.getenv('JARVIS_PHONE_PUBLIC_URL', '').strip().rstrip('/'),
            os.getenv('JARVIS_PHONE_MODE', 'sms_then_call').strip().lower(),
            os.getenv('JARVIS_PHONE_TEST_ENABLED', '').lower() in {'1', 'true', 'yes'},
            os.getenv('JARVIS_PHONE_AUTO_TUNNEL', '').lower() in {'1', 'true', 'yes'},
        )

    def missing(self):
        missing = []
        if not re.fullmatch(r'AC[0-9a-fA-F]{32}', self.account_sid):
            missing.append('TWILIO_ACCOUNT_SID')
        if not self.auth_token:
            missing.append('TWILIO_AUTH_TOKEN')
        if not re.fullmatch(r'\+[1-9]\d{7,14}', self.sender):
            missing.append('TWILIO_FROM_NUMBER')
        if not re.fullmatch(r'\+[1-9]\d{7,14}', self.recipient) or self.recipient == self.sender:
            missing.append('JARVIS_PHONE_TO_NUMBER')
        try:
            url = urlsplit(self.public_url)
            if (url.scheme != 'https' or not url.hostname or '.' not in url.hostname or url.username
                    or url.password or url.path or url.query or url.fragment):
                missing.append('JARVIS_PHONE_PUBLIC_URL')
        except ValueError:
            missing.append('JARVIS_PHONE_PUBLIC_URL')
        if importlib.util.find_spec('twilio') is None:
            missing.append('Twilio Python SDK')
        if self.mode not in TRIAL_MODES | {'sms_then_call'}:
            missing.append('JARVIS_PHONE_MODE')
        return missing

    @property
    def ready(self):
        return self.enabled and not self.missing()

    @property
    def test_ready(self):
        return self.test_enabled and not self.missing()

    @property
    def is_trial_mode(self):
        return self.mode in TRIAL_MODES

    @property
    def binding(self):
        # Prevent existing jobs from silently targeting a different account or number after reconfiguration.
        value = f'{self.account_sid}|{self.sender}|{self.recipient}'
        # Preserve old SMS-mode jobs while preventing a silent switch of contact method.
        if self.mode != 'sms_then_call':
            value += f'|{self.mode}'
        value = value.encode()
        return hmac.new(self.auth_token.encode(), value, hashlib.sha256).hexdigest()


def phone_operational(config):
    # Managed gateways fail closed while reconnecting; never dial a stale temporary URL.
    return config.ready and (not config.auto_tunnel or GATEWAY_READY.is_set())


class PhoneStore:
    def __init__(self, path=DB_PATH):
        self.path = path
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS reminders (
                    id TEXT PRIMARY KEY, code TEXT UNIQUE NOT NULL, task TEXT NOT NULL,
                    due_at INTEGER NOT NULL, binding TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active',
                    generation INTEGER NOT NULL DEFAULT 0,
                    sms_state TEXT NOT NULL DEFAULT 'pending', sms_at INTEGER,
                    call_state TEXT NOT NULL DEFAULT 'pending', call_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS attempts (
                    reminder_id TEXT NOT NULL, generation INTEGER NOT NULL,
                    kind TEXT NOT NULL, at INTEGER NOT NULL,
                    PRIMARY KEY(reminder_id, generation, kind)
                );
                CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS inbound (sid TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS call_challenges (
                    token_hash TEXT PRIMARY KEY, purpose TEXT NOT NULL, binding TEXT NOT NULL,
                    reminder_id TEXT NOT NULL, generation INTEGER NOT NULL,
                    call_sid TEXT, expires_at INTEGER NOT NULL
                );
            ''')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _paused(db):
        row = db.execute("SELECT value FROM settings WHERE key='paused'").fetchone()
        return bool(row and row['value'] == '1')

    def paused(self):
        with self.connect() as db:
            return self._paused(db)

    def set_paused(self, paused):
        with self.connect() as db:
            db.execute("INSERT INTO settings(key,value) VALUES('paused',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", ('1' if paused else '0',))

    def create(self, reminder_id, task, due_at, binding):
        code = UUID(reminder_id).hex[:8].upper()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            existing = db.execute('SELECT * FROM reminders WHERE id=?', (reminder_id,)).fetchone()
            if existing:
                if existing['status'] == 'active' and existing['task'] == task and existing['due_at'] == due_at and existing['binding'] == binding:
                    return dict(existing)
                raise ValueError('That reminder already exists')
            if self._paused(db):
                raise ValueError('Phone escalation is paused')
            if db.execute("SELECT COUNT(*) FROM reminders WHERE status='active'").fetchone()[0] >= MAX_ACTIVE:
                raise ValueError('Phone reminder capacity reached')
            db.execute('INSERT INTO reminders(id,code,task,due_at,binding) VALUES(?,?,?,?,?)', (reminder_id, code, task, due_at, binding))
            return dict(db.execute('SELECT * FROM reminders WHERE id=?', (reminder_id,)).fetchone())

    def active(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM reminders WHERE status='active' ORDER BY due_at")]

    def get(self, reminder_id):
        with self.connect() as db:
            row = db.execute('SELECT * FROM reminders WHERE id=?', (reminder_id,)).fetchone()
            return dict(row) if row else None

    def find_code(self, code):
        with self.connect() as db:
            row = db.execute("SELECT * FROM reminders WHERE code=? AND status='active'", (code.upper(),)).fetchone()
            return dict(row) if row else None

    def close(self, reminder_id, status='done', generation=None):
        if status not in {'done', 'cancelled'}:
            raise ValueError('Invalid status')
        with self.connect() as db:
            conditions = 'id=? AND status=\'active\''
            params = [status, reminder_id]
            if generation is not None:
                conditions += ' AND generation=?'
                params.append(generation)
            result = db.execute(f"UPDATE reminders SET status=?, task='' WHERE {conditions}", params)
            return result.rowcount == 1

    def snooze(self, reminder_id, generation, minutes, now=None):
        if not isinstance(minutes, int) or not 1 <= minutes <= 60:
            return False
        now = now_ms() if now is None else now
        with self.connect() as db:
            result = db.execute('''UPDATE reminders SET due_at=?, generation=generation+1,
                sms_state='pending', sms_at=NULL, call_state='pending', call_at=NULL
                WHERE id=? AND status='active' AND generation=? AND generation<?''',
                (now + minutes * 60_000, reminder_id, generation, MAX_SNOOZES))
            return result.rowcount == 1

    def consume_inbound(self, sid):
        if not re.fullmatch(r'(?:SM|MM)[0-9a-fA-F]{32}', sid or ''):
            return False
        with self.connect() as db:
            return db.execute('INSERT OR IGNORE INTO inbound(sid) VALUES(?)', (sid,)).rowcount == 1

    @staticmethod
    def _token_hash(token):
        if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}', token):
            return None
        return hashlib.sha256(token.encode()).hexdigest()

    def issue_call_challenge(self, purpose, binding, now=None, reminder_id='', generation=-1):
        """Only the local outbound caller issues these private, short-lived callback capabilities."""
        if purpose not in {'setup', 'reminder'}:
            raise ValueError('Invalid call challenge purpose')
        now = now_ms() if now is None else now
        token = secrets.token_urlsafe(32)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if purpose == 'reminder':
                row = db.execute('SELECT * FROM reminders WHERE id=?', (reminder_id,)).fetchone()
                if (not row or self._paused(db) or row['status'] != 'active' or row['binding'] != binding
                        or row['generation'] != generation or row['call_state'] != 'claimed'):
                    return None
            db.execute('DELETE FROM call_challenges WHERE expires_at<=?', (now,))
            db.execute('INSERT INTO call_challenges VALUES(?,?,?,?,?,?,?)',
                       (self._token_hash(token), purpose, binding, reminder_id, generation, None, now + CALL_CHALLENGE_TTL))
        return token

    def bind_call_challenge(self, token, binding, call_sid, now=None):
        digest = self._token_hash(token)
        if not digest or not isinstance(call_sid, str) or not re.fullmatch(r'CA[0-9a-fA-F]{32}', call_sid):
            return False
        now = now_ms() if now is None else now
        with self.connect() as db:
            return db.execute('''UPDATE call_challenges SET call_sid=?
                WHERE token_hash=? AND binding=? AND call_sid IS NULL AND expires_at>?''',
                (call_sid, digest, binding, now)).rowcount == 1

    def check_call_challenge(self, token, purpose, binding, reminder_id='', generation=-1,
                             call_sid=None, require_bound=True, now=None):
        digest = self._token_hash(token)
        if not digest:
            return False
        if require_bound and (not isinstance(call_sid, str) or not re.fullmatch(r'CA[0-9a-fA-F]{32}', call_sid)):
            return False
        now = now_ms() if now is None else now
        with self.connect() as db:
            row = db.execute('''SELECT call_sid FROM call_challenges WHERE token_hash=? AND purpose=?
                AND binding=? AND reminder_id=? AND generation=? AND expires_at>?''',
                (digest, purpose, binding, reminder_id, generation, now)).fetchone()
            if not row:
                return False
            # Unbound capabilities can only start a generic greeting; never authorize private data or actions.
            return not require_bound or bool(row['call_sid'] and hmac.compare_digest(row['call_sid'], call_sid))

    def claim_next(self, now, binding, mode='sms_then_call'):
        """Claim at most once, before any provider request. No retries after uncertainty."""
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if self._paused(db):
                return None
            db.execute("""UPDATE reminders SET sms_state=CASE WHEN sms_state='pending' THEN 'expired' ELSE sms_state END,
                call_state=CASE WHEN call_state='pending' THEN 'expired' ELSE call_state END
                WHERE status='active' AND due_at<?""", (now - DAY_MS,))
            delay = VOICE_ONLY_DELAY if mode == 'voice_only' else SMS_DELAY
            rows = db.execute("SELECT * FROM reminders WHERE status='active' AND binding=? AND due_at<=? ORDER BY due_at", (binding, now - delay)).fetchall()
            for row in rows:
                kind = None
                if mode == 'voice_only':
                    if row['call_state'] == 'pending':
                        kind = 'call'
                elif row['sms_state'] == 'pending':
                    kind = 'sms'
                elif row['sms_at'] is not None and row['call_state'] == 'pending' and row['sms_at'] + CALL_DELAY <= now:
                    if row['sms_state'] == 'accepted' or mode == 'trial_sms_then_voice':
                        kind = 'call'
                    else:
                        # Do not place a surprise call if there was no confirmed SMS request.
                        db.execute("UPDATE reminders SET call_state='skipped' WHERE id=?", (row['id'],))
                if not kind:
                    continue
                count = db.execute('SELECT COUNT(*) FROM attempts WHERE kind=? AND at>=?', (kind, now - DAY_MS)).fetchone()[0]
                if count >= DAILY_LIMIT:
                    if kind == 'sms':
                        if mode == 'trial_sms_then_voice':
                            db.execute("UPDATE reminders SET sms_state='limited',sms_at=? WHERE id=?", (now, row['id']))
                        else:
                            db.execute("UPDATE reminders SET sms_state='limited',call_state='limited' WHERE id=?", (row['id'],))
                    else:
                        db.execute("UPDATE reminders SET call_state='limited' WHERE id=?", (row['id'],))
                    continue
                db.execute('INSERT INTO attempts VALUES(?,?,?,?)', (row['id'], row['generation'], kind, now))
                if kind == 'sms':
                    db.execute("UPDATE reminders SET sms_state='claimed',sms_at=? WHERE id=?", (now, row['id']))
                else:
                    db.execute("UPDATE reminders SET call_state='claimed',call_at=? WHERE id=?", (now, row['id']))
                return dict(row), kind
            return None

    def is_claim_current(self, item, kind):
        with self.connect() as db:
            row = db.execute('SELECT * FROM reminders WHERE id=?', (item['id'],)).fetchone()
            return bool(row and not self._paused(db) and row['status'] == 'active'
                        and row['generation'] == item['generation'] and row[f'{kind}_state'] == 'claimed')

    def finish_attempt(self, item, kind, accepted):
        column = 'sms_state' if kind == 'sms' else 'call_state'
        with self.connect() as db:
            db.execute(f"UPDATE reminders SET {column}=? WHERE id=? AND generation=? AND {column}='claimed'",
                       ('accepted' if accepted else 'failed', item['id'], item['generation']))


def voice_url(config, item, stage='start', turn=0, callback_token=None):
    params = {
        'id': item['id'], 'generation': item['generation'], 'stage': stage, 'turn': turn,
    }
    if callback_token:
        params['key'] = callback_token
    return config.public_url + '/phone/voice' + '?' + urlencode(params)


class TwilioTransport:
    def __init__(self, config):
        from twilio.http.http_client import TwilioHttpClient
        from twilio.rest import Client

        self.config = config
        self.client = Client(config.account_sid, config.auth_token, http_client=TwilioHttpClient(timeout=10))

    def send_sms(self, item):
        if self.config.mode == 'trial_sms_then_voice':
            # The provider's trial only permits predefined templates. Do not send task text in trial SMS.
            self.client.messages.create(from_=self.config.sender, to=self.config.recipient, body=TRIAL_SMS_TEMPLATE)
            return
        self.client.messages.create(
            from_=self.config.sender, to=self.config.recipient,
            body=f"JARVIS: Your task is due: {item['task']}. Reply DONE {item['code']} to acknowledge, or SNOOZE {item['code']} 10. Reply PAUSE to stop JARVIS phone alerts.",
        )

    def make_call(self, item, callback_token=None):
        options = {'from_': self.config.sender, 'to': self.config.recipient,
                   'url': voice_url(self.config, item, callback_token=callback_token)}
        if not self.config.is_trial_mode:
            options.update(method='POST', timeout=20, time_limit=180, record=False)
        # Match the trial Console's three form fields exactly; POST is the provider default.
        return self.client.calls.create(**options).sid


def run_tick(store, transport, now, binding, mode='sms_then_call', still_connected=None):
    action = store.claim_next(now, binding, mode)
    if not action:
        return False
    item, kind = action
    if not store.is_claim_current(item, kind):
        return False
    if still_connected is not None and not still_connected():
        store.finish_attempt(item, kind, False)
        return False
    accepted = False
    try:
        if kind == 'sms':
            transport.send_sms(item)
        elif mode in TRIAL_MODES:
            token = store.issue_call_challenge('reminder', binding, now, item['id'], item['generation'])
            if not token:
                raise ValueError('The reminder is no longer eligible')
            call_sid = transport.make_call(item, callback_token=token)
            if not store.bind_call_challenge(token, binding, call_sid, now):
                raise ValueError('The provider call could not be bound to the callback')
        else:
            transport.make_call(item)
        accepted = True
    except Exception:
        # Avoid logging credentials, phone numbers or task text. Never automatically retry a send.
        pass
    finally:
        store.finish_attempt(item, kind, accepted)
    return True


def worker_tick():
    config = PhoneConfig.from_env()
    if phone_operational(config) and DB_PATH.exists():
        store = PhoneStore()
        if not store.paused():
            def connection_still_current():
                current = PhoneConfig.from_env()
                return phone_operational(current) and current.binding == config.binding and current.public_url == config.public_url

            run_tick(store, TwilioTransport(config), now_ms(), config.binding, config.mode, connection_still_current)


async def worker():
    while True:
        try:
            await asyncio.to_thread(worker_tick)
        except Exception:
            # The UI reports configuration and delivery state; do not disclose provider errors.
            pass
        await asyncio.sleep(5)


@asynccontextmanager
async def phone_lifespan(_app):
    gateway_stop = threading.Event()
    gateway_job = None
    config = PhoneConfig.from_env()
    if config.enabled and config.auto_tunnel:
        from phone_gateway import run_managed_gateway

        gateway_job = asyncio.create_task(asyncio.to_thread(run_managed_gateway, gateway_stop, GATEWAY_READY))
    job = asyncio.create_task(worker())
    try:
        yield
    finally:
        GATEWAY_READY.clear()
        gateway_stop.set()
        job.cancel()
        with suppress(asyncio.CancelledError):
            await job
        if gateway_job is not None:
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(gateway_job, timeout=25)


router = APIRouter(prefix='/api/phone')


def require_local(request):
    if not request.client or request.client.host not in {'127.0.0.1', '::1'} or request.headers.get('origin') not in LOCAL_ORIGINS:
        raise HTTPException(403, 'Local JARVIS requests only')


def public_item(item, config):
    matches = item['binding'] == config.binding
    return {'id': item['id'], 'task': item['task'], 'dueAt': item['due_at'], 'kind': 'reminder',
            'phoneBacked': True, 'generation': item['generation'], 'phoneCode': item['code'],
            'smsState': ('not_used' if config.mode == 'voice_only' else item['sms_state']) if matches else 'configuration_changed',
            'callState': item['call_state'] if matches else 'configuration_changed'}


class CreatePhoneReminder(BaseModel):
    id: UUID
    task: str = Field(min_length=1, max_length=200)
    dueAt: int


class PausePhone(BaseModel):
    paused: bool


@router.get('/reminders')
def list_phone_reminders(request: Request):
    require_local(request)
    config = PhoneConfig.from_env()
    store = PhoneStore() if DB_PATH.exists() else None
    return {'enabled': config.enabled, 'ready': phone_operational(config), 'mode': config.mode,
            'autoTunnel': config.auto_tunnel, 'missing': config.missing(),
            'paused': store.paused() if store else False,
            'reminders': [public_item(item, config) for item in store.active()] if store else []}


@router.post('/reminders')
def add_phone_reminder(payload: CreatePhoneReminder, request: Request):
    require_local(request)
    config = PhoneConfig.from_env()
    if not phone_operational(config):
        raise HTTPException(503, 'Phone reminders are not configured')
    task = ' '.join(payload.task.split())
    now = now_ms()
    if not task or not now - 60_000 <= payload.dueAt <= now + 7 * DAY_MS:
        raise HTTPException(400, 'Invalid task or schedule time')
    try:
        item = PhoneStore().create(str(payload.id), task, payload.dueAt, config.binding)
    except (ValueError, sqlite3.IntegrityError) as error:
        raise HTTPException(409, 'Could not schedule that phone reminder') from error
    return public_item(item, config)


@router.post('/reminders/{reminder_id}/acknowledge')
def acknowledge_phone_reminder(reminder_id: UUID, request: Request):
    require_local(request)
    if DB_PATH.exists():
        PhoneStore().close(str(reminder_id))
    return {'closed': True}


@router.post('/reminders/{reminder_id}/cancel')
def cancel_phone_reminder(reminder_id: UUID, request: Request):
    require_local(request)
    if DB_PATH.exists():
        PhoneStore().close(str(reminder_id), 'cancelled')
    return {'closed': True}


@router.post('/pause')
def pause_phone(payload: PausePhone, request: Request):
    require_local(request)
    if not payload.paused and not phone_operational(PhoneConfig.from_env()):
        raise HTTPException(503, 'Phone reminders are not configured')
    PhoneStore().set_paused(payload.paused)
    return {'paused': payload.paused}
