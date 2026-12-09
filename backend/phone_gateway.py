"""Automatically manage the isolated phone webhook and temporary HTTPS gateway."""

import hashlib
import json
import os
import queue
import re
import socket
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests
import uvicorn

from phone_reminders import PhoneConfig


PORT = 8001
CLOUDFLARED = Path(__file__).with_name('phone_tools') / 'cloudflared.exe'
CLOUDFLARED_SHA256 = 'd5c1d82031da6253dcdcff64c944cd0fe063016edeb2e4fd088075fc9bd52d0a'
STATUS_FILE = CLOUDFLARED.parent / 'gateway-status.json'


def report_status(state, reason='', origin=''):
    # A small local diagnostic file: fixed status labels and a non-secret public origin only.
    try:
        STATUS_FILE.write_text(json.dumps({'state': state, 'reason': reason, 'origin': origin,
                                           'updated': int(time.time())}), encoding='utf-8')
    except OSError:
        pass


def clean_child_environment():
    return {key: value for key, value in os.environ.items()
            if not key.upper().startswith(('TWILIO_', 'JARVIS_PHONE_', 'GEMINI_', 'ELEVENLABS_', 'OPENAI_API_KEY'))}


def verified_binary(path=CLOUDFLARED):
    try:
        with path.open('rb') as stream:
            return hashlib.file_digest(stream, 'sha256').hexdigest() == CLOUDFLARED_SHA256
    except OSError:
        return False


def available_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        try:
            listener.bind(('127.0.0.1', PORT))
            return True
        except OSError:
            return False


def public_health(origin):
    # The network check contains only our temporary public hostname, never task or phone data.
    host = urlsplit(origin).hostname or ''
    if not re.fullmatch(r'[a-z0-9-]+\.trycloudflare\.com', host):
        return False
    try:
        reply = requests.get('https://cloudflare-dns.com/dns-query', params={'name': host, 'type': 'A'},
                             headers={'Accept': 'application/dns-json'}, timeout=4)
        reply.raise_for_status()
        addresses = [value.get('data', '') for value in reply.json().get('Answer', []) if value.get('type') == 1]
        if not addresses:
            return False
        address = addresses[0]
        socket.inet_pton(socket.AF_INET, address)
        curl = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'System32' / 'curl.exe'
        result = subprocess.run([str(curl), '--resolve', f'{host}:443:{address}', '--max-time', '5',
                                 '--silent', '--fail', origin + '/health'], capture_output=True, text=True,
                                timeout=7, env=clean_child_environment(), creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return result.returncode == 0 and json.loads(result.stdout).get('status') == 'ok'
    except (OSError, ValueError, requests.RequestException, subprocess.SubprocessError):
        return False


def start_tunnel(stop):
    tunnel = subprocess.Popen([str(CLOUDFLARED), 'tunnel', '--url', f'http://127.0.0.1:{PORT}', '--no-autoupdate'],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
        bufsize=1, env=clean_child_environment(), creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    urls = queue.Queue()
    last_error = ['']

    def read_output():
        for line in tunnel.stdout:
            match = re.search(r'https://[a-z0-9-]+\.trycloudflare\.com', line)
            if match:
                urls.put(match.group())
            lower = line.lower()
            if '429' in lower or 'rate limit' in lower:
                last_error[0] = 'Cloudflare temporary tunnel rate limit'
            elif 'failed to request' in lower:
                last_error[0] = 'Cloudflare temporary tunnel request failed'
            elif 'err ' in lower or 'fatal' in lower:
                last_error[0] = 'Cloudflare reported a connection error'

    threading.Thread(target=read_output, daemon=True).start()
    deadline = time.monotonic() + 45
    while not stop.is_set() and tunnel.poll() is None and time.monotonic() < deadline:
        try:
            return tunnel, urls.get(timeout=1), ''
        except queue.Empty:
            continue
    return tunnel, None, last_error[0] or f'cloudflared exit={tunnel.poll()} or URL timeout'


def stop_tunnel(tunnel):
    if tunnel is None or tunnel.poll() is not None:
        return
    tunnel.terminate()
    try:
        tunnel.wait(timeout=5)
    except subprocess.TimeoutExpired:
        tunnel.kill()
        tunnel.wait()


def run_managed_gateway(stop, ready):
    """One phone-only app on port 8001, never the desktop/API service on port 8000."""
    ready.clear()
    os.environ['JARVIS_PHONE_PUBLIC_URL'] = ''
    config = PhoneConfig.from_env()
    missing = [name for name in config.missing() if name != 'JARVIS_PHONE_PUBLIC_URL']
    if missing or not verified_binary():
        report_status('configuration_error', 'Missing configuration or unverified executable')
        print('JARVIS phone gateway cannot start: missing configuration or unverified tunnel executable.', flush=True)
        return
    while not stop.is_set() and not available_port():
        report_status('waiting', 'Dedicated port 8001 occupied')
        print('JARVIS phone gateway is waiting for its dedicated port 8001.', flush=True)
        if stop.wait(10):
            return
    if stop.is_set():
        return
    from phone_webhook import app

    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=PORT, access_log=False, log_level='warning'))
    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()
    started_until = time.monotonic() + 15
    while not server.started and server_thread.is_alive() and not stop.is_set() and time.monotonic() < started_until:
        stop.wait(0.1)
    if not server.started:
        server.should_exit = True
        report_status('local_error', 'Dedicated webhook could not start')
        return
    try:
        while not stop.is_set() and server_thread.is_alive():
            tunnel = None
            try:
                report_status('connecting', 'Waiting for Cloudflare public URL')
                tunnel, origin, reason = start_tunnel(stop)
                if not origin:
                    report_status('retrying', reason)
                if origin:
                    os.environ['JARVIS_PHONE_PUBLIC_URL'] = origin
                    next_health = 0
                    was_ready = False
                    while not stop.is_set() and tunnel.poll() is None and server_thread.is_alive():
                        if time.monotonic() >= next_health:
                            connected = public_health(origin)
                            if connected:
                                ready.set()
                                report_status('ready', origin=origin)
                                if not was_ready:
                                    print('JARVIS phone gateway connected. SMS and call reminders are ready.', flush=True)
                            else:
                                ready.clear()
                                report_status('connecting', 'Public health check pending', origin)
                                if was_ready:
                                    print('JARVIS phone gateway reconnecting; outbound reminders are paused.', flush=True)
                            was_ready = connected
                            next_health = time.monotonic() + (20 if connected else 5)
                        stop.wait(0.5)
            except Exception as error:
                report_status('retrying', f'{type(error).__name__}; OS error={getattr(error, "winerror", None)}')
                print('JARVIS phone gateway unavailable; retrying without sending reminders.', flush=True)
            finally:
                ready.clear()
                os.environ['JARVIS_PHONE_PUBLIC_URL'] = ''
                stop_tunnel(tunnel)
            if not stop.wait(10):
                continue
    finally:
        ready.clear()
        os.environ['JARVIS_PHONE_PUBLIC_URL'] = ''
        server.should_exit = True
        server_thread.join(timeout=5)
