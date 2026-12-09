"""Public Twilio webhooks only. Do not expose JARVIS's desktop API."""

import asyncio
import re
from urllib.parse import parse_qsl, urlencode
from xml.etree.ElementTree import Element, SubElement, tostring

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response

from phone_reminders import PhoneConfig, PhoneStore, now_ms, voice_url


load_dotenv()
app = FastAPI(title='JARVIS phone webhooks', docs_url=None, redoc_url=None, openapi_url=None)
MAX_DIALOGUE_TURNS = 6
NUMBERS = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'ten': 10,
           'fifteen': 15, 'twenty': 20, 'thirty': 30, 'forty': 40, 'sixty': 60}


def xml_response(root):
    return Response(tostring(root, encoding='utf-8', xml_declaration=True), media_type='application/xml')


def say(node, text):
    SubElement(node, 'Say', {'voice': 'Polly.Brian', 'language': 'en-GB'}).text = text


def hangup(text):
    response = Element('Response')
    say(response, text)
    SubElement(response, 'Hangup')
    return xml_response(response)


def gather(config, item, prompt, stage, turn, callback_token=None):
    root = Element('Response')
    gather_item = SubElement(root, 'Gather', {
        'input': 'dtmf speech', 'numDigits': '1', 'timeout': '6', 'speechTimeout': 'auto',
        'language': 'en-GB', 'method': 'POST', 'actionOnEmptyResult': 'true',
        'action': voice_url(config, item, stage, turn, callback_token=callback_token),
    })
    say(gather_item, prompt)
    return xml_response(root)


def text_reply(text=None):
    root = Element('Response')
    if text:
        SubElement(root, 'Message').text = text
    return xml_response(root)


def verify_signature(config, url, form, signature):
    from twilio.request_validator import RequestValidator

    return RequestValidator(config.auth_token).validate(url, form, signature)


async def authenticated_form(request, test=False, trial=None):
    config = PhoneConfig.from_env()
    if not (config.test_ready if test else config.ready):
        raise HTTPException(503, 'Phone webhooks are disabled')
    is_test_get = test and request.method == 'GET'
    if not is_test_get and request.headers.get('content-type', '').split(';', 1)[0].strip().lower() != 'application/x-www-form-urlencoded':
        raise HTTPException(415, 'Expected a Twilio form')
    try:
        if is_test_get:
            raw = request.scope.get('query_string', b'')
            if len(raw) > 16384:
                raise HTTPException(413, 'Form too large')
        else:
            if int(request.headers.get('content-length', '0')) > 16384:
                raise HTTPException(413, 'Form too large')
            raw = bytearray()
            async for chunk in request.stream():
                if len(raw) + len(chunk) > 16384:
                    raise HTTPException(413, 'Form too large')
                raw.extend(chunk)
        pairs = parse_qsl(raw.decode('utf-8'), keep_blank_values=True, max_num_fields=100)
        form = dict(pairs)
        if len(pairs) != len(form):
            raise ValueError('Duplicate fields')
    except (ValueError, UnicodeError) as error:
        raise HTTPException(400, 'Invalid form') from error
    # Use the configured externally visible HTTPS URL even behind a TLS proxy.
    url = config.public_url + request.url.path
    raw_query = request.scope.get('query_string', b'')
    if raw_query:
        url += '?' + raw_query.decode('ascii')
    signature = request.headers.get('x-twilio-signature', '')
    if signature:
        if not verify_signature(config, url, {} if is_test_get else form, signature):
            raise HTTPException(403, 'Invalid Twilio signature')
        if form.get('AccountSid') != config.account_sid:
            raise HTTPException(403, 'Unexpected Twilio account')
        return config, form, 'signature'

    # Some trial call proxies omit Twilio's signature. Only accept our own short-lived,
    # cryptographically random callbacks, issued for an API-created call. A valid but
    # unbound token can get a generic greeting only; private dialogue requires the actual CallSid.
    if not config.is_trial_mode or not trial or not re.fullmatch(r'[A-Za-z0-9_-]{43}', trial.get('key') or ''):
        raise HTTPException(403, 'Invalid Twilio signature')
    for field, expected in (('AccountSid', config.account_sid), ('From', config.sender), ('To', config.recipient)):
        if form.get(field) and form[field] != expected:
            raise HTTPException(403, 'Unexpected trial call metadata')
    store = PhoneStore()
    args = (trial['key'], trial['purpose'], config.binding, trial.get('id', ''), trial.get('generation', -1))
    if trial['stage'] == 'start':
        if not store.check_call_challenge(*args, require_bound=False):
            raise HTTPException(403, 'Invalid or expired trial call challenge')
        return config, form, 'trial_start'
    call_sid = form.get('CallSid')
    # The API response normally binds the SID before the callee answers. A brief bounded
    # wait covers a concurrent provider callback without weakening authentication.
    for attempt in range(8):
        if store.check_call_challenge(*args, call_sid=call_sid):
            return config, form, 'trial_bound'
        if not call_sid or attempt == 7:
            break
        await asyncio.sleep(0.15)
    raise HTTPException(403, 'Trial call identity could not be verified')


def require_recipient(config, form, outbound):
    expected_from, expected_to = (config.sender, config.recipient) if outbound else (config.recipient, config.sender)
    if form.get('From') != expected_from or form.get('To') != expected_to:
        raise HTTPException(403, 'Unexpected phone endpoint')


def parse_voice_intent(speech, digits=''):
    if digits in {'1', '2', '3', '0'}:
        return {'1': ('done', None), '2': ('snooze', 10), '3': ('repeat', None), '0': ('end', None)}[digits]
    query = re.sub(r'[^a-z0-9\s]+', ' ', (speech or '').lower()).strip()
    query = ' '.join(query.split())
    if query in {'done', 'completed', 'complete', 'acknowledge', 'acknowledged', 'task done', 'mark it done',
                 'i have done it', 'i ve done it', 'i finished it', 'i have finished', 'i have completed it'}:
        return 'done', None
    if query in {'snooze', 'give me more time', 'remind me later'}:
        return 'snooze', 10
    duration = re.fullmatch(r'(?:snooze(?: for)?|give me|i need|remind me in)\s+(\d+|[a-z]+)(?: more)?\s+minutes?', query)
    if duration:
        value = duration[1]
        minutes = int(value) if value.isdigit() else NUMBERS.get(value)
        return ('snooze', minutes) if minutes and 1 <= minutes <= 60 else ('invalid_snooze', None)
    if query in {'repeat', 'repeat the task', 'what task', 'what is the task', 'what am i supposed to do', 'remind me', 'tell me again'}:
        return 'repeat', None
    if query in {'how late am i', 'how overdue is it', 'how long overdue', 'how much time has passed'}:
        return 'overdue', None
    if query in {'stop', 'goodbye', 'hang up', 'end call'}:
        return 'end', None
    return ('clarify', None) if query else ('silence', None)


@app.get('/health')
def health():
    return {'status': 'ok'}


@app.api_route('/phone/test', methods=['GET', 'POST'])
async def signed_voice_test(request: Request, key: str = '', stage: str = 'start'):
    # Explicitly enabled only during setup; no tasks are disclosed or changed.
    print(f'Phone setup request received: method={request.method}, signature_present={bool(request.headers.get("x-twilio-signature"))}', flush=True)
    try:
        if stage not in {'start', 'verify'} or (key and not re.fullmatch(r'[A-Za-z0-9_-]{43}', key)):
            raise HTTPException(400, 'Invalid setup stage')
        config, form, auth = await authenticated_form(request, test=True, trial={
            'key': key, 'purpose': 'setup', 'stage': stage,
        })
        if auth == 'signature':
            require_recipient(config, form, outbound=True)
            if not re.fullmatch(r'CA[0-9a-fA-F]{32}', form.get('CallSid', '')):
                raise HTTPException(403, 'Invalid call identifier')
        if key and stage == 'start':
            root = Element('Response')
            action = config.public_url + '/phone/test?' + urlencode({'key': key, 'stage': 'verify'})
            prompt = SubElement(root, 'Gather', {'input': 'dtmf speech', 'numDigits': '1', 'timeout': '8',
                'speechTimeout': 'auto', 'language': 'en-GB', 'method': 'POST', 'actionOnEmptyResult': 'true', 'action': action})
            say(prompt, 'Hello, sir. Jarvis here. Say ready or press one to complete the secure phone test.')
            print(f'Phone setup result: 200 generic challenge greeting; auth={auth}', flush=True)
            return xml_response(root)
        if key and stage == 'verify' and form.get('Digits') != '1' and form.get('SpeechResult', '').strip().lower().rstrip('.!?') not in {'ready', 'i am ready', "i'm ready"}:
            print('Phone setup result: 200 verified call, no ready response', flush=True)
            return hangup('I have verified the call, but did not hear ready, sir. Goodbye.')
    except HTTPException as error:
        # All detail strings here are fixed; never log incoming form content or credentials.
        print(f'Phone setup result: {error.status_code} {error.detail}', flush=True)
        raise
    except Exception as error:
        print(f'Phone setup result: unexpected {type(error).__name__}', flush=True)
        raise
    print(f'Phone setup result: 200 verified; auth={auth}', flush=True)
    return hangup('Hello, sir. Jarvis here. The verified phone connection is working. Your actual reminders are not enabled yet. Goodbye.')


@app.post('/phone/sms')
async def incoming_sms(request: Request):
    config, form, _auth = await authenticated_form(request)
    require_recipient(config, form, outbound=False)
    if config.is_trial_mode:
        return text_reply()
    store = PhoneStore()
    if not store.consume_inbound(form.get('MessageSid')):
        return text_reply()
    body = ' '.join(form.get('Body', '').strip().upper().split())
    if body in {'STOP', 'PAUSE'}:
        store.set_paused(True)
        return text_reply('JARVIS phone alerts are paused.') if body == 'PAUSE' else text_reply()
    match = re.fullmatch(r'DONE ([0-9A-F]{8})', body)
    if match:
        item = store.find_code(match[1])
        if item and item['binding'] == config.binding and store.close(item['id'], generation=item['generation']):
            return text_reply('Reminder acknowledged, sir. No further alerts for this task.')
        return text_reply('That reminder is no longer active.')
    match = re.fullmatch(r'SNOOZE ([0-9A-F]{8}) (\d{1,2})', body)
    if match:
        item = store.find_code(match[1])
        minutes = int(match[2])
        if item and item['binding'] == config.binding and store.snooze(item['id'], item['generation'], minutes):
            return text_reply(f'Reminder snoozed for {minutes} minutes, sir.')
        return text_reply('Could not snooze that reminder. Check the code, use 1 to 60 minutes, and note the three-snooze limit.')
    if body.startswith(('DONE', 'SNOOZE')) or body == 'HELP':
        return text_reply('Reply DONE followed by the reminder code to acknowledge, or SNOOZE followed by the code and minutes.')
    return text_reply()


@app.post('/phone/voice')
async def voice_call(request: Request, id: str, generation: int, stage: str, turn: int, key: str = ''):
    if stage not in {'start', 'verify', 'dialogue'} or not 0 <= turn <= MAX_DIALOGUE_TURNS:
        raise HTTPException(400, 'Invalid call stage')
    if key and not re.fullmatch(r'[A-Za-z0-9_-]{43}', key):
        raise HTTPException(400, 'Invalid call challenge')
    config, form, auth = await authenticated_form(request, trial={
        'key': key, 'purpose': 'reminder', 'stage': stage, 'id': id, 'generation': generation,
    })
    if auth == 'signature':
        require_recipient(config, form, outbound=True)
        if not re.fullmatch(r'CA[0-9a-fA-F]{32}', form.get('CallSid', '')):
            raise HTTPException(403, 'Invalid call identifier')
    store = PhoneStore()
    item = store.get(id)
    if (store.paused() or not item or item['status'] != 'active' or item['generation'] != generation
            or item['binding'] != config.binding or item['call_state'] not in {'claimed', 'accepted'}):
        return hangup('This reminder is no longer active. Goodbye, sir.')
    if stage == 'start':
        # No personal task text before an intentional answer; avoid leaving it on voicemail.
        return gather(config, item, 'Hello, sir. This is Jarvis with a task reminder. Say ready or press one to hear it.', 'verify', 1, key)
    speech = form.get('SpeechResult', '')
    digits = form.get('Digits', '')
    if stage == 'verify':
        if digits == '1' or speech.strip().lower().rstrip('.!?') in {'ready', 'i am ready', "i'm ready"}:
            return gather(config, item, f"Your overdue task is: {item['task']}. Say done if it is complete, say snooze ten minutes if you need more time, or ask how overdue it is.", 'dialogue', turn + 1, key)
        if turn >= 2:
            return hangup('I will leave the reminder pending, sir. Goodbye.')
        return gather(config, item, 'Are you there, sir? Say ready or press one.', 'verify', turn + 1, key)
    intent, minutes = parse_voice_intent(speech, digits)
    if intent == 'done':
        if store.close(item['id'], generation=generation):
            return hangup('Excellent, sir. I have acknowledged the task and stopped its reminders. Goodbye.')
        return hangup('That task is already closed, sir. Goodbye.')
    if intent == 'snooze':
        if store.snooze(item['id'], generation, minutes):
            return hangup(f'Of course, sir. I will remind you again in {minutes} minutes. Goodbye.')
        return hangup('I cannot snooze this task again, sir. It will remain pending on your dashboard.')
    if intent == 'end' or turn >= MAX_DIALOGUE_TURNS or (intent == 'silence' and turn >= 4):
        return hangup('Understood, sir. The task remains pending. Goodbye.')
    if intent == 'repeat':
        prompt = f"Your task is: {item['task']}. Say done or snooze followed by a number of minutes."
    elif intent == 'overdue':
        elapsed = max(0, (now_ms() - item['due_at']) // 60_000)
        prompt = f'It is {elapsed} minutes overdue, sir. Would you like to mark it done or snooze it?'
    elif intent == 'invalid_snooze':
        prompt = 'Please ask for a snooze between one and sixty minutes, sir.'
    else:
        prompt = 'I am here, sir. Say done, snooze ten minutes, repeat the task, or goodbye.'
    return gather(config, item, prompt, 'dialogue', turn + 1, key)
