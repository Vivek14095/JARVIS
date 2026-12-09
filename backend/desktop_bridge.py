"""Local-only metadata bridge between JARVIS and its Windows standby controller."""
import json
import asyncio
import base64
import re
import os
import tempfile
import threading
import time
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from smart_actions import LOCAL_ORIGINS
from offline_recognition import recognize_turn, transcribe_best
from desktop_voice import speak_native

RUNTIME = Path(__file__).with_name('desktop_runtime')
STATE_FILE = RUNTIME / 'state.json'
ACTIVITY_FILE = RUNTIME / 'activity.json'
CLAIM_FILE = RUNTIME / 'claim.json'
PREF_FILE = RUNTIME / 'preferences.json'
LOCK = threading.Lock()
BUSY_TTL = 7
WAKE_TTL = 15
_closed_clients = {}
_native_sessions = {}
_partials = {}
_meters = {}
_wake_utterances = {}


def read_json(path, default=None):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else default
    except (OSError, ValueError):
        return default


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, filename = tempfile.mkstemp(prefix=path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, separators=(',', ':'))
        os.replace(filename, path)
    finally:
        if os.path.exists(filename):
            os.unlink(filename)


def busy_now(now=None):
    now = time.time() if now is None else now
    entries = read_json(ACTIVITY_FILE, {})
    return any(isinstance(lease, (float, int)) and lease > now for lease in entries.values())


def wake_pending(state=None, now=None):
    now = time.time() if now is None else now
    state = read_json(STATE_FILE, {}) if state is None else state
    if now - state.get('heartbeat', 0) > 8 or not state.get('wakeId') or now - state.get('wakeAt', 0) > WAKE_TTL:
        return None
    if read_json(CLAIM_FILE, {}).get('wakeId') == state['wakeId']:
        return None
    return state['wakeId']


def update_activity(client_id, busy, now=None):
    now = time.time() if now is None else now
    previous = read_json(ACTIVITY_FILE, {})
    current = {key: value for key, value in previous.items()
               if isinstance(value, (int, float)) and value > now}
    if busy and (client_id in current or len(current) < 16):
        current[client_id] = now + BUSY_TTL
    else:
        current.pop(client_id, None)
    if current != previous:
        write_json(ACTIVITY_FILE, current)


def local_only(request):
    if not request.client or request.client.host not in {'127.0.0.1', '::1'} or request.headers.get('origin') not in LOCAL_ORIGINS:
        raise HTTPException(403, 'Local JARVIS requests only')


router = APIRouter(prefix='/api/desktop')


class Activity(BaseModel):
    clientId: UUID
    busy: bool


class WakeClaim(BaseModel):
    clientId: UUID
    wakeId: UUID


class ListenTurn(BaseModel):
    clientId: UUID
    turnId: UUID | None = None


class WakeUtterance(BaseModel):
    wakeId: UUID
    text: str = Field(max_length=1000)
    pcm: str = Field(default='', max_length=2500000)
    rate: int = Field(default=16000, ge=8000, le=96000)


class SpeakTurn(BaseModel):
    clientId: UUID
    turnId: UUID | None = None
    text: str = Field(min_length=1, max_length=12000)
    localOnly: bool = False


@router.get('/status')
def status(request: Request):
    local_only(request)
    state = read_json(STATE_FILE, {})
    alive = time.time() - state.get('heartbeat', 0) <= 8
    return {'running': alive, 'enabled': bool(alive and state.get('enabled')),
            'listening': bool(alive and state.get('listening')),
            'microphone': state.get('microphone', '') if alive else '',
            'status': state.get('status', 'offline') if alive else 'offline',
            'pendingWake': wake_pending(state) if alive else None}


@router.post('/activity')
def activity(payload: Activity, request: Request):
    local_only(request)
    with LOCK:
        client = str(payload.clientId)
        now = time.monotonic()
        for key in [key for key, expiry in _closed_clients.items() if expiry <= now]:
            _closed_clients.pop(key, None)
        if client not in _closed_clients:
            update_activity(client, payload.busy)
    return {'ok': True}


@router.post('/release')
async def release(request: Request):
    """A close-page beacon stops active capture/playback and releases mic ownership immediately."""
    local_only(request)
    raw = await request.body()
    if len(raw) > 64:
        raise HTTPException(400, 'Invalid desktop client ID')
    try:
        client = str(UUID(raw.decode('ascii')))
    except (UnicodeError, ValueError):
        raise HTTPException(400, 'Invalid desktop client ID')
    with LOCK:
        _closed_clients[client] = time.monotonic() + 60
        cancel = _native_sessions.get(client)
        if cancel:
            cancel.set()
        _partials.pop(client, None)
        _meters.pop(client, None)
        update_activity(client, False)
    return {'ok': True}


@router.post('/claim-wake')
def claim(payload: WakeClaim, request: Request):
    local_only(request)
    with LOCK:
        if str(payload.clientId) in _closed_clients or wake_pending() != str(payload.wakeId) or busy_now():
            return {'claimed': False}
        write_json(CLAIM_FILE, {'wakeId': str(payload.wakeId)})
        update_activity(str(payload.clientId), True)
        record = _wake_utterances.pop(str(payload.wakeId), None)
        transcript = record[0] if record and record[1] > time.monotonic() else ''
    return {'claimed': True, 'transcript': transcript}


@router.post('/wake-utterance')
async def wake_utterance(payload: WakeUtterance, request: Request):
    """Remember one locally detected wake utterance in RAM until its window claims it."""
    local_only(request)
    text = payload.text.strip()
    if not re.search(r'\b(?:jarvis|jervis|darvis)\b', text, re.IGNORECASE):
        raise HTTPException(400, 'A detected wake word is required')
    if payload.pcm:
        try:
            audio = base64.b64decode(payload.pcm, validate=True)
        except (ValueError, TypeError):
            raise HTTPException(400, 'Invalid audio')
        if len(audio) > payload.rate * 2 * 12 or len(audio) % 2:
            raise HTTPException(400, 'Wake audio exceeds the allowed length')
        if audio and not busy_now():
            cancelled = threading.Event()
            try:
                online = await asyncio.wait_for(asyncio.to_thread(transcribe_best, audio, payload.rate, cancelled, '', fast=True), timeout=4.5)
            except TimeoutError:
                online = ''
            finally:
                cancelled.set()
            if online and len(online) <= 1000:
                text = online
            elif online == '':
                text = 'Jarvis'
    with LOCK:
        _wake_utterances.clear()
        _wake_utterances[str(payload.wakeId)] = (text, time.monotonic() + WAKE_TTL)
    def expire():
        with LOCK:
            record = _wake_utterances.get(str(payload.wakeId))
            if record and record[1] <= time.monotonic():
                _wake_utterances.pop(str(payload.wakeId), None)
    asyncio.get_running_loop().call_later(WAKE_TTL + 0.1, expire)
    return {'ok': True}


@router.get('/partial')
def partial(clientId: UUID, turnId: UUID, request: Request):
    local_only(request)
    with LOCK:
        current = _partials.get(str(clientId))
        meter = _meters.get(str(clientId))
        level = meter[1] if meter and meter[0] == str(turnId) and time.monotonic() - meter[2] < .45 else 0
        return {'text': current[1] if current and current[0] == str(turnId) else '', 'level': level,
                'ready': bool(meter and meter[0] == str(turnId) and meter[2] > 0)}


@router.post('/listen')
async def listen(payload: ListenTurn, request: Request):
    """Capture exactly one turn, requested by a local active conversation."""
    local_only(request)
    client = str(payload.clientId)
    cancelled = threading.Event()
    turn_id = str(payload.turnId) if payload.turnId else ''
    with LOCK:
        leases = read_json(ACTIVITY_FILE, {})
        if client in _closed_clients or not isinstance(leases.get(client), (int, float)) or leases[client] <= time.time():
            raise HTTPException(409, 'Start a conversation first')
        # Prevent a second UI from competing for the native microphone.
        if any(key != client and isinstance(value, (int, float)) and value > time.time() for key, value in leases.items()):
            return {'status': 'busy', 'text': ''}
        update_activity(client, True)
        if client in _native_sessions:
            _native_sessions[client].set()
        _native_sessions[client] = cancelled
        _partials[client] = (turn_id, '')
        _meters[client] = (turn_id, 0.0, 0.0)

    def update_partial(text):
        with LOCK:
            if not cancelled.is_set() and _native_sessions.get(client) is cancelled:
                _partials[client] = (turn_id, text[:2000])

    def update_level(level):
        with LOCK:
            if not cancelled.is_set() and _native_sessions.get(client) is cancelled:
                _meters[client] = (turn_id, min(1.0, max(0.0, float(level))), time.monotonic())

    async def wait_for_standby_and_capture():
        deadline = time.monotonic() + 2.5
        while not cancelled.is_set() and time.monotonic() < deadline:
            state = read_json(STATE_FILE, {})
            if not state.get('listening') or time.time() - state.get('heartbeat', 0) > 8:
                break
            await asyncio.sleep(.075)
        return await asyncio.to_thread(recognize_turn, cancelled, update_partial, update_level)

    worker = asyncio.create_task(wait_for_standby_and_capture())
    try:
        while not worker.done():
            if await request.is_disconnected():
                cancelled.set()
                break
            await asyncio.sleep(0.15)
        return await asyncio.shield(worker)
    finally:
        cancelled.set()
        with LOCK:
            if _native_sessions.get(client) is cancelled:
                _native_sessions.pop(client, None)
                _partials.pop(client, None)
                _meters.pop(client, None)


@router.post('/speak')
async def speak(payload: SpeakTurn, request: Request):
    """Play through the native sound device only for a local active conversation/alert."""
    local_only(request)
    client = str(payload.clientId)
    cancelled = threading.Event()
    turn_id = str(payload.turnId) if payload.turnId else ''
    text = payload.text.strip()
    if not text:
        raise HTTPException(400, 'Text cannot be empty')
    with LOCK:
        leases = read_json(ACTIVITY_FILE, {})
        if client in _closed_clients or not isinstance(leases.get(client), (int, float)) or leases[client] <= time.time():
            raise HTTPException(409, 'Start a conversation first')
        if any(key != client and isinstance(value, (int, float)) and value > time.time() for key, value in leases.items()):
            return {'status': 'busy'}
        update_activity(client, True)
        if client in _native_sessions:
            _native_sessions[client].set()
        _native_sessions[client] = cancelled
        _partials.pop(client, None)
        _meters[client] = (turn_id, 0.0, time.monotonic())

    def update_level(level):
        with LOCK:
            if not cancelled.is_set() and _native_sessions.get(client) is cancelled:
                _meters[client] = (turn_id, min(1.0, max(0.0, float(level))), time.monotonic())

    worker = asyncio.create_task(asyncio.to_thread(speak_native, text, payload.localOnly, cancelled, update_level))
    try:
        while not worker.done():
            if await request.is_disconnected():
                cancelled.set()
                break
            await asyncio.sleep(0.1)
        return await asyncio.shield(worker)
    finally:
        cancelled.set()
        with LOCK:
            if _native_sessions.get(client) is cancelled:
                _native_sessions.pop(client, None)
                _meters.pop(client, None)
