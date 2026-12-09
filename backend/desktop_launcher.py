"""JARVIS desktop tray, service supervisor and opt-in local wake listener (Windows)."""
import argparse
import base64
from collections import deque
import ctypes
from ctypes import wintypes
import functools
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import re
import socket
import subprocess
import sys
import threading
import time
from uuid import uuid4

import requests

from desktop_bridge import RUNTIME, STATE_FILE, CLAIM_FILE, PREF_FILE, busy_now, read_json, write_json, WAKE_TTL
from offline_recognition import clean_transcript, rms
from audio_input import choose_input

BACKEND = Path(__file__).resolve().parent
FRONTEND = BACKEND.parent / 'frontend'
MODEL = Path(r'D:\JARVIS-Desktop-data\vosk-model-small-en-us-0.15')
WEB_BASE = 'http://localhost:5173'
OPEN_FILE = RUNTIME / 'open-request.json'
WINDOW_TITLE = 'JARVIS Desktop Assistant'
WAKE_NAME_VARIANTS = re.compile(r'\b(?:ja+rvis|jervis|darvis|jarves|garvis|jar\s+(?:vis|base|ves|vice))\b', re.I)
WAKE_PHRASE_LIMIT = 4.0
WAKE_QUIET_TAIL = 0.65


def normalize_wake_name(text):
    return WAKE_NAME_VARIANTS.sub('Jarvis', clean_transcript(text) or '')


def contains_wake_word(text):
    name = r'\bjarvis\b'
    value = normalize_wake_name(text)
    return bool(re.search(name, value, flags=re.IGNORECASE) and not re.match(r'^(?:good\s*bye|bye|good night)\s+' + name, value.strip(), flags=re.IGNORECASE))


def wake_has_command(text):
    words = re.findall(r'[a-z]+', normalize_wake_name(text).lower())
    remaining = ' '.join(word for word in words if word not in {'hey', 'hi', 'hello', 'ok', 'okay', 'jarvis'})
    return remaining not in {'', 'wake up', 'are you there', 'are you listening', 'can you hear me'}


def port_available(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        try:
            listener.bind(('127.0.0.1', port))
            return True
        except OSError:
            return False


def backend_healthy():
    try:
        response = requests.get('http://127.0.0.1:8000/api/status', timeout=1.5)
        return response.ok and response.json().get('assistant') == 'JARVIS'
    except (requests.RequestException, ValueError):
        return False


def frontend_healthy():
    try:
        response = requests.get('http://127.0.0.1:5173/', timeout=1.5)
        return response.ok and 'name="application-name" content="JARVIS"' in response.text
    except requests.RequestException:
        return False


class QuietStaticHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_args):
        pass


class StaticServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def browser_executable():
    candidates = [Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'BraveSoftware/Brave-Browser/Application/brave.exe',
                  Path(os.environ.get('LOCALAPPDATA', '')) / 'BraveSoftware/Brave-Browser/Application/brave.exe',
                  Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe',
                  Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')) / 'Microsoft/Edge/Application/msedge.exe']
    return next((path for path in candidates if path.is_file()), None)


def focus_desktop_window():
    user32 = ctypes.windll.user32
    found = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = (callback_type, wintypes.LPARAM)
    user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    user32.SetForegroundWindow.argtypes = (wintypes.HWND,)

    @callback_type
    def inspect(hwnd, _param):
        if not user32.IsWindowVisible(hwnd):
            return True
        title = ctypes.create_unicode_buffer(256)
        klass = ctypes.create_unicode_buffer(128)
        user32.GetWindowTextW(hwnd, title, len(title))
        user32.GetClassNameW(hwnd, klass, len(klass))
        if WINDOW_TITLE in title.value and klass.value.startswith('Chrome_WidgetWin'):
            found.append(hwnd)
            return False
        return True

    user32.EnumWindows(inspect, 0)
    if found:
        user32.ShowWindow(found[0], 9)  # SW_RESTORE; do not bypass Windows focus restrictions.
        user32.SetForegroundWindow(found[0])
        return True
    return False


def tray_image(color):
    from PIL import Image, ImageDraw
    image = Image.new('RGBA', (64, 64), (3, 13, 22, 255))
    draw = ImageDraw.Draw(image)
    draw.ellipse((6, 6, 58, 58), outline=color, width=4)
    draw.ellipse((15, 15, 49, 49), outline=(116, 243, 255, 255), width=2)
    draw.ellipse((25, 25, 39, 39), fill=color)
    return image


def managed_backend_child(process):
    """Never terminate browsers or other Windows apps launched by a user command."""
    name = process.name().lower()
    args = process.cmdline()
    if name.startswith('python') and 'uvicorn' in args and 'main:app' in args and '8000' in args:
        return True
    if name.startswith('cloudflared') and 'tunnel' in args and any('127.0.0.1:8001' in arg for arg in args):
        return True
    return name in {'powershell.exe', 'pwsh.exe'} and any('System.Speech.Synthesis.SpeechSynthesizer' in arg for arg in args)


class DesktopController:
    def __init__(self, open_on_start):
        self.stop = threading.Event()
        self.open_requested = threading.Event()
        if open_on_start:
            self.open_requested.set()
        self.lock = threading.Lock()
        self.enabled = read_json(PREF_FILE, {}).get('wakeEnabled') is True
        self.listening = False
        self.ready = False
        self.status = 'starting'
        self.microphone = ''
        self.wake_id = None
        self.wake_at = 0
        self.last_open = 0
        self.last_open_request = read_json(OPEN_FILE, {}).get('requestedAt', 0)
        self.backend_process = None
        self.frontend_server = None
        self.last_backend_start = 0
        self.icon = None

    def publish(self):
        with self.lock:
            state = {'heartbeat': time.time(), 'enabled': self.enabled, 'listening': self.listening,
                     'status': self.status, 'wakeId': self.wake_id, 'wakeAt': self.wake_at,
                     'microphone': self.microphone}
            try:
                write_json(STATE_FILE, state)
            except OSError:
                pass
        if self.icon:
            try:
                color = (71, 220, 160, 255) if state['listening'] else (79, 199, 244, 255) if state['enabled'] else (130, 143, 157, 255)
                self.icon.icon = tray_image(color)
                self.icon.title = 'JARVIS - local wake listening' if state['listening'] else 'JARVIS - standby enabled' if state['enabled'] else 'JARVIS - standby off'
            except Exception:
                pass

    def pending(self):
        return bool(self.wake_id and time.time() - self.wake_at < WAKE_TTL
                    and read_json(CLAIM_FILE, {}).get('wakeId') != self.wake_id)

    def set_status(self, value, listening=False):
        with self.lock:
            self.status = value
            self.listening = listening

    def toggle_wake(self, _icon=None, _item=None):
        with self.lock:
            self.enabled = not self.enabled
            if not self.enabled:
                self.listening = False
                self.wake_id = None
            enabled = self.enabled
        write_json(PREF_FILE, {'wakeEnabled': enabled})
        if self.icon:
            self.icon.update_menu()
        self.publish()

    def request_open(self, _icon=None, _item=None):
        self.open_requested.set()

    def open_window(self):
        if focus_desktop_window():
            return True
        if time.monotonic() - self.last_open < 1.5:
            return False
        browser = browser_executable()
        if not browser:
            self.set_status('browser_unavailable')
            return True
        self.last_open = time.monotonic()
        # No new browser profile: use the existing browser's local JARVIS data and permissions.
        subprocess.Popen([str(browser), f'--app={WEB_BASE}/?desktop=1'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True

    def ensure_services(self):
        backend_ok = backend_healthy()
        if not backend_ok and port_available(8000) and (self.backend_process is None or self.backend_process.poll() is not None) and time.monotonic() - self.last_backend_start >= 5:
            self.last_backend_start = time.monotonic()
            python = Path(sys.executable).with_name('python.exe')
            self.backend_process = subprocess.Popen([str(python), '-m', 'uvicorn', 'main:app', '--host', '127.0.0.1', '--port', '8000'],
                cwd=BACKEND, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        frontend_ok = frontend_healthy()
        if not frontend_ok and self.frontend_server is None and port_available(5173) and (FRONTEND / 'dist/index.html').is_file():
            handler = functools.partial(QuietStaticHandler, directory=str(FRONTEND / 'dist'))
            self.frontend_server = StaticServer(('127.0.0.1', 5173), handler)
            threading.Thread(target=self.frontend_server.serve_forever, daemon=True).start()
            frontend_ok = True
        self.ready = backend_ok and frontend_ok

    def supervisor(self):
        next_health = 0
        while not self.stop.is_set():
            try:
                if time.monotonic() >= next_health:
                    self.ensure_services()
                    self.publish()
                    next_health = time.monotonic() + 2
                request = read_json(OPEN_FILE, {}).get('requestedAt', 0)
                if request > self.last_open_request:
                    self.last_open_request = request
                    self.open_requested.set()
                if self.ready and self.open_requested.is_set():
                    if self.open_window():
                        self.open_requested.clear()
            except (OSError, requests.RequestException):
                self.ready = False
                self.set_status('services_unavailable')
            self.stop.wait(0.2)

    def audio_loop(self):
        model = None
        while not self.stop.is_set():
            if not self.enabled or not self.ready or self.pending() or busy_now():
                self.set_status('paused' if self.enabled else 'off')
                self.stop.wait(0.25)
                continue
            try:
                import sounddevice as sd
                from vosk import Model, KaldiRecognizer, SetLogLevel
                if model is None:
                    SetLogLevel(-1)
                    model = Model(str(MODEL))
                    if model.vosk_model_find_word('jarvis') < 0:
                        raise RuntimeError('Wake word missing from offline model')
                device, rate, microphone, _headset = choose_input(sd)
                self.microphone = microphone
                chunks = queue.Queue(maxsize=8)

                def callback(indata, _frames, _timestamp, _status):
                    try:
                        chunks.put_nowait(bytes(indata))
                    except queue.Full:
                        pass

                recognizer = KaldiRecognizer(model, rate)
                wake = False
                repeated_partial = 0
                wake_text = ''
                wake_deadline = None
                quiet_since = None
                recent_audio = deque(maxlen=40)
                with sd.RawInputStream(device=device, samplerate=rate, blocksize=max(800, rate // 5), dtype='int16', channels=1, callback=callback):
                    self.set_status('listening', True)
                    while self.enabled and self.ready and not self.stop.is_set() and not self.pending() and not busy_now():
                        now = time.monotonic()
                        if wake and (now >= wake_deadline or (quiet_since is not None and now - quiet_since >= WAKE_QUIET_TAIL)):
                            final = normalize_wake_name(json.loads(recognizer.FinalResult()).get('text', ''))
                            if contains_wake_word(final):
                                wake_text = final
                            else:
                                wake_text = 'Jarvis'
                            break
                        try:
                            data = chunks.get(timeout=0.25)
                        except queue.Empty:
                            continue
                        recent_audio.append(data)
                        if wake:
                            # A quiet tail can finish a short wake before Vosk's endpoint.
                            if rms(data) < 150:
                                quiet_since = quiet_since if quiet_since is not None else time.monotonic()
                            else:
                                quiet_since = None
                        if recognizer.AcceptWaveform(data):
                            final = normalize_wake_name(json.loads(recognizer.Result()).get('text', ''))
                            if contains_wake_word(final) or wake:
                                wake = True
                                if contains_wake_word(final):
                                    wake_text = final
                                else:
                                    wake_text = 'Jarvis'
                                break
                            recent_audio.clear()
                            repeated_partial = 0
                        else:
                            partial = normalize_wake_name(json.loads(recognizer.PartialResult()).get('partial', ''))
                            repeated_partial = repeated_partial + 1 if contains_wake_word(partial) else 0
                            if repeated_partial >= 2 and not wake:
                                wake = True
                                wake_deadline = time.monotonic() + WAKE_PHRASE_LIMIT
                            if wake and contains_wake_word(partial):
                                wake_text = partial
                self.set_status('paused')
                self.publish()
                if wake and self.enabled and not self.stop.is_set() and not busy_now():
                    wake_id = str(uuid4())
                    self.open_requested.set()
                    payload = {'wakeId': wake_id, 'text': (wake_text or 'Jarvis')[:1000], 'rate': rate}
                    # Only a detected addressed command can be sent for cloud transcription.
                    if wake_has_command(wake_text):
                        payload['pcm'] = base64.b64encode(b''.join(recent_audio)).decode('ascii')
                    try:
                        response = requests.post('http://127.0.0.1:8000/api/desktop/wake-utterance', json=payload,
                                                 headers={'Origin': WEB_BASE}, timeout=6)
                        response.raise_for_status()
                    except requests.RequestException:
                        # The wake still works with locally recognized text when online processing fails.
                        try:
                            payload.pop('pcm', None)
                            # Wake the interface, but do not execute a command that
                            # the high-accuracy recognizer could not confirm.
                            payload['text'] = 'Jarvis'
                            requests.post('http://127.0.0.1:8000/api/desktop/wake-utterance', json=payload,
                                          headers={'Origin': WEB_BASE}, timeout=2)
                        except requests.RequestException:
                            pass
                    if not self.enabled or self.stop.is_set() or busy_now():
                        continue
                    with self.lock:
                        self.wake_id = wake_id
                        self.wake_at = time.time()
                    self.publish()
                    self.open_requested.set()
            except Exception:
                self.set_status('microphone_or_model_unavailable')
                self.stop.wait(5)

    def quit(self, _icon=None, _item=None):
        self.stop.set()
        self.set_status('off')
        if self.icon:
            self.icon.stop()

    def run(self):
        import pystray
        self.icon = pystray.Icon('JARVIS', tray_image((130, 143, 157, 255)), 'JARVIS - standby off', menu=pystray.Menu(
            pystray.MenuItem('Open JARVIS', self.request_open, default=True),
            pystray.MenuItem('Wake standby (offline microphone)', self.toggle_wake, checked=lambda _item: self.enabled),
            pystray.MenuItem('Exit desktop controller', self.quit),
        ))
        threads = [threading.Thread(target=self.supervisor, daemon=True), threading.Thread(target=self.audio_loop, daemon=True)]
        for thread in threads:
            thread.start()
        try:
            self.icon.run()
        finally:
            self.stop.set()
            self.set_status('off')
            for thread in threads:
                thread.join(timeout=3)
            write_json(STATE_FILE, {'heartbeat': 0, 'enabled': False, 'listening': False, 'status': 'offline'})
            if self.frontend_server:
                self.frontend_server.shutdown()
                self.frontend_server.server_close()
            # Stop only services started by this controller, not any existing VS Code servers.
            if self.backend_process and self.backend_process.poll() is None:
                import psutil
                try:
                    root = psutil.Process(self.backend_process.pid)
                    for child in reversed(root.children(recursive=True)):
                        try:
                            if managed_backend_child(child):
                                child.terminate()
                        except psutil.Error: pass
                    root.terminate()
                except psutil.Error:
                    pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--background', action='store_true')
    args = parser.parse_args()
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.GetLastError.restype = wintypes.DWORD
    mutex = kernel32.CreateMutexW(None, False, 'Local\\JARVIS_Desktop_Controller_v1')
    if not mutex:
        raise RuntimeError('Could not create desktop controller mutex')
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        if not args.background:
            write_json(OPEN_FILE, {'requestedAt': time.time()})
        kernel32.CloseHandle(mutex)
        return
    try:
        DesktopController(open_on_start=not args.background).run()
    finally:
        kernel32.CloseHandle(mutex)


if __name__ == '__main__':
    main()
