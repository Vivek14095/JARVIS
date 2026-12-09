import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi import FastAPI
from fastapi.testclient import TestClient
import desktop_bridge as bridge
from desktop_launcher import contains_wake_word, managed_backend_child, wake_has_command


class DesktopBridgeTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        files = patch.multiple(bridge, STATE_FILE=root / 'state.json', ACTIVITY_FILE=root / 'activity.json', CLAIM_FILE=root / 'claim.json')
        files.start()
        self.addCleanup(files.stop)
        self.client = uuid4()
        self.wake = uuid4()
        self.request = Request({'type': 'http', 'client': ('127.0.0.1', 5000), 'headers': [(b'origin', b'http://localhost:5173')]})
        bridge.write_json(bridge.STATE_FILE, {'heartbeat': time.time(), 'enabled': True, 'listening': True, 'wakeAt': time.time(), 'wakeId': str(self.wake)})

    def test_wake_word_in_any_sentence(self):
        self.assertTrue(contains_wake_word('Could you help me, JARVIS, with my work?'))
        self.assertTrue(contains_wake_word('Jarvis'))
        self.assertFalse(contains_wake_word('Jarvisian'))
        self.assertFalse(contains_wake_word('hello'))
        self.assertTrue(contains_wake_word('Jaarvis'))
        self.assertTrue(contains_wake_word('Are you listening, Jar Vis?'))
        self.assertFalse(contains_wake_word('goodbye Jaarvis'))
        self.assertFalse(wake_has_command('Are you listening, Jaarvis?'))
        self.assertTrue(wake_has_command('Jaarvis, open calculator'))

    def test_service_shutdown_excludes_apps_opened_by_jarvis(self):
        from unittest.mock import MagicMock
        process = MagicMock()
        process.name.return_value = 'msedge.exe'
        process.cmdline.return_value = ['msedge.exe', 'https://www.youtube.com']
        self.assertFalse(managed_backend_child(process))
        process.name.return_value = 'python3.13.exe'
        process.cmdline.return_value = ['python3.13.exe', '-m', 'uvicorn', 'main:app', '--port', '8000']
        self.assertTrue(managed_backend_child(process))

    def test_claim_once_and_busy_lease(self):
        self.assertEqual(bridge.status(self.request)['pendingWake'], str(self.wake))
        payload = bridge.WakeClaim(clientId=self.client, wakeId=self.wake)
        self.assertTrue(bridge.claim(payload, self.request)['claimed'])
        self.assertFalse(bridge.claim(payload, self.request)['claimed'])
        self.assertTrue(bridge.busy_now())
        bridge.activity(bridge.Activity(clientId=self.client, busy=False), self.request)
        self.assertFalse(bridge.busy_now())

    def test_busy_and_expired_wakes(self):
        bridge.update_activity(str(self.client), True)
        self.assertFalse(bridge.claim(bridge.WakeClaim(clientId=uuid4(), wakeId=self.wake), self.request)['claimed'])
        self.assertFalse(bridge.busy_now(time.time() + bridge.BUSY_TTL + 1))
        self.assertIsNone(bridge.wake_pending(now=time.time() + bridge.WAKE_TTL + 1))

    def test_untrusted_origin_rejected(self):
        request = Request({'type': 'http', 'client': ('127.0.0.1', 5000), 'headers': [(b'origin', b'https://example.com')]})
        with self.assertRaises(HTTPException) as error:
            bridge.status(request)
        self.assertEqual(error.exception.status_code, 403)

    def test_offline_listen_requires_local_active_conversation(self):
        app = FastAPI()
        app.include_router(bridge.router)
        client = TestClient(app, client=('127.0.0.1', 12345))
        body = {'clientId': str(self.client)}
        headers = {'Origin': 'http://localhost:5173'}
        with patch.object(bridge, 'recognize_turn', return_value={'status': 'complete', 'text': 'what time is it'}) as recognize:
            self.assertEqual(client.post('/api/desktop/listen', json=body, headers={'Origin': 'https://example.com'}).status_code, 403)
            self.assertEqual(client.post('/api/desktop/listen', json=body, headers=headers).status_code, 409)
            recognize.assert_not_called()
            bridge.update_activity(str(self.client), True)
            response = client.post('/api/desktop/listen', json=body, headers=headers)
            self.assertEqual(response.json(), {'status': 'complete', 'text': 'what time is it'})
            recognize.assert_called_once()
            bridge.update_activity(str(uuid4()), True)
            self.assertEqual(client.post('/api/desktop/listen', json=body, headers=headers).json()['status'], 'busy')
            recognize.assert_called_once()

    def test_native_playback_requires_local_active_session_and_preserves_private_flag(self):
        app = FastAPI()
        app.include_router(bridge.router)
        client = TestClient(app, client=('127.0.0.1', 12345))
        body = {'clientId': str(self.client), 'text': 'Reminder', 'localOnly': True}
        headers = {'Origin': 'http://localhost:5173'}
        with patch.object(bridge, 'speak_native', return_value={'status': 'complete', 'voice': 'windows'}) as speak:
            self.assertEqual(client.post('/api/desktop/speak', json=body, headers={'Origin': 'https://example.com'}).status_code, 403)
            self.assertEqual(client.post('/api/desktop/speak', json=body, headers=headers).status_code, 409)
            speak.assert_not_called()
            bridge.update_activity(str(self.client), True)
            result = client.post('/api/desktop/speak', json=body, headers=headers)
            self.assertEqual(result.json(), {'status': 'complete', 'voice': 'windows'})
            self.assertEqual(speak.call_args.args[:2], ('Reminder', True))
            bridge.update_activity(str(uuid4()), True)
            self.assertEqual(client.post('/api/desktop/speak', json=body, headers=headers).json()['status'], 'busy')
            speak.assert_called_once()

    def test_window_close_releases_lease_cancels_work_and_ignores_late_heartbeat(self):
        import threading
        app = FastAPI()
        app.include_router(bridge.router)
        client = TestClient(app, client=('127.0.0.1', 12345))
        headers = {'Origin': 'http://localhost:5173', 'Content-Type': 'text/plain'}
        event = threading.Event()
        with patch.object(bridge, '_closed_clients', {}), patch.object(bridge, '_native_sessions', {str(self.client): event}):
            bridge.update_activity(str(self.client), True)
            self.assertEqual(client.post('/api/desktop/release', content=str(self.client), headers=headers).status_code, 200)
            self.assertTrue(event.is_set())
            self.assertFalse(bridge.busy_now())
            bridge.activity(bridge.Activity(clientId=self.client, busy=True), self.request)
            self.assertFalse(bridge.busy_now())
            self.assertTrue(bridge.claim(bridge.WakeClaim(clientId=uuid4(), wakeId=self.wake), self.request)['claimed'])

    def test_wake_command_is_handed_to_claiming_window_once(self):
        app = FastAPI()
        app.include_router(bridge.router)
        client = TestClient(app, client=('127.0.0.1', 12345))
        headers = {'Origin': 'http://localhost:5173'}
        with patch.object(bridge, '_wake_utterances', {}):
            response = client.post('/api/desktop/wake-utterance', json={'wakeId': str(self.wake), 'text': 'Jarvis, open calculator'}, headers=headers)
            self.assertEqual(response.status_code, 200)
            claim = bridge.claim(bridge.WakeClaim(clientId=self.client, wakeId=self.wake), self.request)
            self.assertEqual(claim, {'claimed': True, 'transcript': 'Jarvis, open calculator'})
            self.assertFalse(bridge._wake_utterances)

    def test_live_partial_is_scoped_to_the_active_turn(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor
        app = FastAPI()
        app.include_router(bridge.router)
        client = TestClient(app, client=('127.0.0.1', 12345))
        headers = {'Origin': 'http://localhost:5173'}
        turn = uuid4()
        available = threading.Event()
        finish = threading.Event()
        def recognize(_cancel, publish, level):
            publish('open cal')
            level(.63)
            available.set()
            finish.wait(3)
            return {'status': 'complete', 'text': 'Open calculator.'}
        bridge.update_activity(str(self.client), True)
        with patch.object(bridge, 'recognize_turn', side_effect=recognize), ThreadPoolExecutor(max_workers=1) as executor:
            listening = executor.submit(client.post, '/api/desktop/listen', json={'clientId': str(self.client), 'turnId': str(turn)}, headers=headers)
            try:
                self.assertFalse(available.wait(.17))
                bridge.write_json(bridge.STATE_FILE, {'heartbeat': time.time(), 'listening': False})
                self.assertTrue(available.wait(2))
                self.assertEqual(client.get('/api/desktop/partial', params={'clientId': str(self.client), 'turnId': str(turn)}, headers=headers).json()['text'], 'open cal')
                self.assertEqual(client.get('/api/desktop/partial', params={'clientId': str(self.client), 'turnId': str(turn)}, headers=headers).json()['level'], .63)
                self.assertEqual(client.get('/api/desktop/partial', params={'clientId': str(self.client), 'turnId': str(uuid4())}, headers=headers).json()['text'], '')
                self.assertEqual(client.get('/api/desktop/partial', params={'clientId': str(self.client), 'turnId': str(uuid4())}, headers=headers).json()['level'], 0)
            finally:
                finish.set()
            self.assertEqual(listening.result(timeout=5).json()['text'], 'Open calculator.')
            self.assertEqual(client.get('/api/desktop/partial', params={'clientId': str(self.client), 'turnId': str(turn)}, headers=headers).json()['text'], '')


if __name__ == '__main__':
    unittest.main()
