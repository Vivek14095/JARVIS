import tempfile
import importlib.util
from dataclasses import replace
import unittest
from pathlib import Path
from unittest.mock import Mock, PropertyMock, patch
from uuid import uuid4
from xml.etree.ElementTree import fromstring

from fastapi.testclient import TestClient

import phone_webhook
from phone_reminders import CALL_DELAY, CALL_CHALLENGE_TTL, DAILY_LIMIT, GATEWAY_READY, SMS_DELAY, TRIAL_SMS_TEMPLATE, VOICE_ONLY_DELAY, PhoneConfig, PhoneStore, TwilioTransport, now_ms, phone_operational, public_item, run_tick


CONFIG = PhoneConfig(True, 'AC' + '1' * 32, 'test-auth-only', '+12025550101', '+12025550102', 'https://phone.example.test')
DUE = 100_000_000


class PhoneReminderTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'test.sqlite3'
        self.store = PhoneStore(self.path)
        self.transport = Mock()

    def tearDown(self):
        self.directory.cleanup()

    def add(self, task='Finish homework', due=DUE):
        return self.store.create(str(uuid4()), task, due, CONFIG.binding)

    def tick(self, when, binding=CONFIG.binding):
        return run_tick(self.store, self.transport, when, binding)

    def test_escalation_is_persistent_and_attempted_only_once(self):
        item = self.add()
        self.assertFalse(self.tick(DUE + SMS_DELAY - 1))
        self.assertTrue(self.tick(DUE + SMS_DELAY))
        self.transport.send_sms.assert_called_once()
        self.store = PhoneStore(self.path)
        self.assertFalse(self.tick(DUE + SMS_DELAY + CALL_DELAY - 1))
        self.assertTrue(self.tick(DUE + SMS_DELAY + CALL_DELAY))
        self.transport.make_call.assert_called_once()
        self.assertFalse(self.tick(DUE + SMS_DELAY + CALL_DELAY + 1000))
        self.assertEqual(self.store.get(item['id'])['call_state'], 'accepted')

    def test_acknowledgement_stops_call_and_removes_task_text(self):
        item = self.add()
        self.tick(DUE + SMS_DELAY)
        self.assertTrue(self.store.close(item['id'], generation=0))
        self.assertFalse(self.tick(DUE + SMS_DELAY + CALL_DELAY))
        self.transport.make_call.assert_not_called()
        self.assertEqual(self.store.active(), [])
        self.assertEqual(self.store.get(item['id'])['task'], '')

    def test_voice_only_trial_calls_once_after_grace_without_sms(self):
        config = replace(CONFIG, mode='voice_only')
        self.transport.make_call.return_value = 'CA' + '1' * 32
        item = self.store.create(str(uuid4()), 'Sample task', DUE, config.binding)
        self.assertEqual(public_item(item, config)['smsState'], 'not_used')
        self.assertFalse(run_tick(self.store, self.transport, DUE + VOICE_ONLY_DELAY - 1, config.binding, config.mode))
        self.assertTrue(run_tick(self.store, self.transport, DUE + VOICE_ONLY_DELAY, config.binding, config.mode))
        self.assertFalse(run_tick(self.store, self.transport, DUE + VOICE_ONLY_DELAY + 1000, config.binding, config.mode))
        self.transport.send_sms.assert_not_called()
        self.transport.make_call.assert_called_once()
        self.assertEqual(self.store.get(item['id'])['call_state'], 'accepted')
        token = self.transport.make_call.call_args.kwargs['callback_token']
        self.assertTrue(self.store.check_call_challenge(token, 'reminder', config.binding, item['id'], 0,
                            call_sid='CA' + '1' * 32, now=DUE + VOICE_ONLY_DELAY))

    def test_trial_call_uses_only_the_console_request_fields(self):
        config = replace(CONFIG, mode='voice_only')
        item = self.store.create(str(uuid4()), 'Sample task', DUE, config.binding)
        with patch('twilio.rest.Client') as client_factory:
            transport = TwilioTransport(config)
            transport.make_call(item)
            options = client_factory.return_value.calls.create.call_args.kwargs
        self.assertEqual(set(options), {'from_', 'to', 'url'})
        self.assertEqual(options['from_'], config.sender)
        self.assertEqual(options['to'], config.recipient)

    def test_trial_both_channels_use_fixed_sms_then_call_even_if_sms_is_rejected(self):
        config = replace(CONFIG, mode='trial_sms_then_voice')
        item = self.store.create(str(uuid4()), 'private task text', DUE, config.binding)
        with patch('twilio.rest.Client') as client_factory:
            transport = TwilioTransport(config)
            transport.send_sms(item)
            sms = client_factory.return_value.messages.create.call_args.kwargs
        self.assertEqual(sms, {'from_': config.sender, 'to': config.recipient, 'body': TRIAL_SMS_TEMPLATE})
        self.assertNotIn(item['task'], sms['body'])
        self.transport.send_sms.side_effect = RuntimeError('simulated provider rejection')
        self.transport.make_call.return_value = 'CA' + 'f' * 32
        self.assertTrue(run_tick(self.store, self.transport, DUE + SMS_DELAY, config.binding, config.mode))
        self.assertFalse(run_tick(self.store, self.transport, DUE + SMS_DELAY + CALL_DELAY - 1, config.binding, config.mode))
        self.assertTrue(run_tick(self.store, self.transport, DUE + SMS_DELAY + CALL_DELAY, config.binding, config.mode))
        self.transport.send_sms.assert_called_once()
        self.transport.make_call.assert_called_once()
        self.assertEqual(self.store.get(item['id'])['sms_state'], 'failed')
        self.assertEqual(self.store.get(item['id'])['call_state'], 'accepted')

    def test_gateway_must_be_ready_to_claim_a_live_task(self):
        config = replace(CONFIG, auto_tunnel=True)
        with patch.object(PhoneConfig, 'ready', new_callable=PropertyMock, return_value=True):
            GATEWAY_READY.clear()
            self.assertFalse(phone_operational(config))
            GATEWAY_READY.set()
            try:
                self.assertTrue(phone_operational(config))
            finally:
                GATEWAY_READY.clear()
        item = self.add()
        self.assertFalse(run_tick(self.store, self.transport, DUE + SMS_DELAY, CONFIG.binding, still_connected=lambda: False))
        self.transport.send_sms.assert_not_called()
        self.assertEqual(self.store.get(item['id'])['sms_state'], 'failed')

    def test_signed_setup_route_does_not_require_live_reminders_enabled(self):
        config = replace(CONFIG, enabled=False, test_enabled=True, mode='voice_only')
        client = TestClient(phone_webhook.app)
        form = {'AccountSid': config.account_sid, 'From': config.sender, 'To': config.recipient, 'CallSid': 'CA' + '4' * 32}
        with patch.object(PhoneConfig, 'from_env', return_value=config), \
             patch.object(PhoneConfig, 'test_ready', new_callable=PropertyMock, return_value=True), \
             patch.object(phone_webhook, 'verify_signature', return_value=False) as validator:
            headers = {'X-Twilio-Signature': 'test-signature'}
            self.assertEqual(client.post('/phone/test', data=form, headers=headers).status_code, 403)
            validator.return_value = True
            response = client.post('/phone/test', data=form, headers=headers)
            self.assertIn('actual reminders are not enabled', response.text)
            wrong = {**form, 'To': '+12025550103'}
            self.assertEqual(client.post('/phone/test', data=wrong, headers=headers).status_code, 403)
            self.assertEqual(client.get('/phone/test', params=form, headers=headers).status_code, 200)
            self.assertEqual(validator.call_args.args[2], {})  # GET query is already in the signed URL.

    def test_trial_challenges_need_the_bound_call_identity_for_private_dialogue(self):
        config = replace(CONFIG, mode='voice_only', enabled=False, test_enabled=True)
        token = self.store.issue_call_challenge('setup', config.binding)
        call_sid = 'CA' + 'a' * 32
        client = TestClient(phone_webhook.app)
        with patch.object(PhoneConfig, 'from_env', return_value=config), \
             patch.object(PhoneConfig, 'test_ready', new_callable=PropertyMock, return_value=True), \
             patch.object(phone_webhook, 'PhoneStore', return_value=self.store), \
             patch.object(phone_webhook, 'verify_signature', return_value=False):
            start = client.post('/phone/test', params={'key': token, 'stage': 'start'}, data={'example': '1'})
            self.assertEqual(start.status_code, 200)
            self.assertIn('Say ready', start.text)
            callback = {'CallSid': call_sid, 'SpeechResult': 'ready'}
            self.assertEqual(client.post('/phone/test', params={'key': token, 'stage': 'verify'}, data=callback).status_code, 403)
            self.assertTrue(self.store.bind_call_challenge(token, config.binding, call_sid))
            self.assertEqual(client.post('/phone/test', params={'key': token, 'stage': 'verify'}, data={'CallSid': 'CA' + 'b' * 32, 'SpeechResult': 'ready'}).status_code, 403)
            self.assertEqual(client.post('/phone/test', params={'key': token, 'stage': 'verify'}, data=callback, headers={'X-Twilio-Signature': 'invalid'}).status_code, 403)
            reply = client.post('/phone/test', params={'key': token, 'stage': 'verify'}, data=callback)
            self.assertIn('verified phone connection is working', reply.text)
        self.assertFalse(self.store.check_call_challenge(token, 'reminder', config.binding, call_sid=call_sid))
        self.assertFalse(self.store.check_call_challenge(token, 'setup', config.binding, call_sid=call_sid, now=now_ms() + CALL_CHALLENGE_TTL + 1))

    def test_unsigned_trial_reminder_reveals_task_only_after_call_is_bound(self):
        config = replace(CONFIG, mode='voice_only')
        now = now_ms()
        item = self.store.create(str(uuid4()), 'Finish sample project', now - VOICE_ONLY_DELAY, config.binding)
        call_sid = 'CA' + 'c' * 32
        self.transport.make_call.return_value = call_sid
        self.assertTrue(run_tick(self.store, self.transport, now, config.binding, config.mode))
        key = self.transport.make_call.call_args.kwargs['callback_token']
        client = TestClient(phone_webhook.app)
        with patch.object(PhoneConfig, 'from_env', return_value=config), \
             patch.object(PhoneConfig, 'ready', new_callable=PropertyMock, return_value=True), \
             patch.object(phone_webhook, 'PhoneStore', return_value=self.store):
            def post(stage, turn, form):
                return client.post('/phone/voice', params={'id': item['id'], 'generation': 0, 'stage': stage, 'turn': turn, 'key': key}, data=form)
            greeting = post('start', 0, {'example': '1'})
            self.assertEqual(greeting.status_code, 200)
            self.assertNotIn(item['task'], greeting.text)
            self.assertEqual(post('verify', 1, {'CallSid': 'CA' + 'd' * 32, 'SpeechResult': 'ready'}).status_code, 403)
            self.assertIn(item['task'], post('verify', 1, {'CallSid': call_sid, 'SpeechResult': 'ready'}).text)
            self.assertEqual(post('dialogue', 2, {'CallSid': call_sid, 'SpeechResult': 'done'}).status_code, 200)
            self.assertEqual(self.store.get(item['id'])['status'], 'done')

    def test_snooze_generation_pause_and_recipient_binding(self):
        item = self.add()
        when = DUE + SMS_DELAY
        self.assertFalse(self.tick(when, 'different-config'))
        self.store.set_paused(True)
        self.assertFalse(self.tick(when))
        self.store.set_paused(False)
        self.assertTrue(self.tick(when))
        self.assertTrue(self.store.snooze(item['id'], 0, 10, when))
        self.assertFalse(self.store.snooze(item['id'], 0, 10, when))
        self.assertFalse(self.tick(when + CALL_DELAY))
        self.assertTrue(self.tick(when + 600_000 + SMS_DELAY))
        self.assertEqual(self.transport.send_sms.call_count, 2)

    def test_provider_error_is_not_retried_and_daily_limit_applies(self):
        self.transport.send_sms.side_effect = TimeoutError('simulated')
        failed = self.add()
        self.tick(DUE + SMS_DELAY)
        self.assertEqual(self.store.get(failed['id'])['sms_state'], 'failed')
        self.assertFalse(self.tick(DUE + SMS_DELAY + 1))
        for index in range(DAILY_LIMIT):
            self.add(f'Task {index}')
        for _ in range(DAILY_LIMIT):
            self.tick(DUE + SMS_DELAY + 2)
        self.assertEqual(self.transport.send_sms.call_count, DAILY_LIMIT)
        self.assertTrue(any(item['sms_state'] == 'limited' for item in self.store.active()))
        self.tick(DUE + SMS_DELAY + CALL_DELAY + 10)
        self.assertEqual(self.store.get(failed['id'])['call_state'], 'skipped')
        self.transport.make_call.assert_not_called()

    @unittest.skipUnless(importlib.util.find_spec('twilio'), 'Twilio SDK not installed')
    def test_real_sdk_signature_checks_without_network(self):
        from twilio.request_validator import RequestValidator

        form = {'AccountSid': CONFIG.account_sid, 'Body': 'test'}
        url = CONFIG.public_url + '/phone/sms'
        signature = RequestValidator(CONFIG.auth_token).compute_signature(url, form)
        self.assertTrue(phone_webhook.verify_signature(CONFIG, url, form, signature))
        self.assertFalse(phone_webhook.verify_signature(CONFIG, url, {'Body': 'changed'}, signature))

    def test_sms_and_voice_webhooks_are_verified_and_update_the_same_store(self):
        item = self.add()
        self.tick(DUE + SMS_DELAY)
        self.tick(DUE + SMS_DELAY + CALL_DELAY)
        client = TestClient(phone_webhook.app)
        common = {'AccountSid': CONFIG.account_sid, 'From': CONFIG.sender, 'To': CONFIG.recipient, 'CallSid': 'CA' + '2' * 32}
        signature = {'X-Twilio-Signature': 'fake-test-signature'}
        def voice(stage, turn, extra=None):
            return client.post('/phone/voice', params={'id': item['id'], 'generation': 0, 'stage': stage, 'turn': turn}, data={**common, **(extra or {})}, headers=signature)
        with patch.object(phone_webhook.PhoneConfig, 'from_env', return_value=CONFIG), \
             patch.object(PhoneConfig, 'ready', new_callable=PropertyMock, return_value=True), \
             patch.object(phone_webhook, 'PhoneStore', return_value=self.store), \
             patch.object(phone_webhook, 'verify_signature', return_value=False) as validator:
            self.assertEqual(voice('start', 0).status_code, 403)
            validator.return_value = True
            start = voice('start', 0)
            self.assertEqual(start.status_code, 200)
            self.assertNotIn(item['task'], start.text)  # No task details disclosed to voicemail.
            self.assertIsNotNone(fromstring(start.content).find('Gather'))
            verify = voice('verify', 1, {'SpeechResult': 'ready'})
            self.assertIn(item['task'], verify.text)
            overdue = voice('dialogue', 2, {'SpeechResult': 'how overdue is it'})
            self.assertIn('minutes overdue', overdue.text)
            not_done = voice('dialogue', 3, {'SpeechResult': 'not done'})
            self.assertIsNotNone(fromstring(not_done.content).find('Gather'))
            self.assertEqual(self.store.get(item['id'])['status'], 'active')
            done = voice('dialogue', 4, {'SpeechResult': 'done'})
            self.assertIsNotNone(fromstring(done.content).find('Hangup'))
            self.assertEqual(self.store.get(item['id'])['status'], 'done')

            sms_item = self.add('another task')
            sms = {'AccountSid': CONFIG.account_sid, 'From': CONFIG.recipient, 'To': CONFIG.sender, 'MessageSid': 'SM' + '3' * 32,
                   'Body': f'SNOOZE {sms_item["code"]} 10'}
            self.assertEqual(client.post('/phone/sms', data=sms, headers=signature).status_code, 200)
            self.assertEqual(self.store.get(sms_item['id'])['generation'], 1)
            # A replay of the same Twilio message does not snooze it again.
            self.assertEqual(client.post('/phone/sms', data=sms, headers=signature).status_code, 200)
            self.assertEqual(self.store.get(sms_item['id'])['generation'], 1)
            sms['From'] = '+12025550103'
            self.assertEqual(client.post('/phone/sms', data=sms, headers=signature).status_code, 403)


if __name__ == '__main__':
    unittest.main()
