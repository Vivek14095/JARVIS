# JARVIS phone escalations — setup and testing

The feature is disabled until you intentionally configure it. It does not send anything during initial installation or automated tests. Existing local reminders are never automatically promoted into phone reminders.

## Free-trial voice-only setup

If your trial console supports custom outbound Voice URLs but does not support custom SMS, set `JARVIS_PHONE_MODE=voice_only`. This mode sends **no SMS**; one phone call is requested when the task is five minutes overdue and has not been acknowledged. The Twilio trial announcement, minute quota, and other trial restrictions still apply. The console's successful custom call does not guarantee that the automated Calls API on a trial will accept custom URLs, so verify the supported API first.

The trial proxy may omit the standard Twilio signature. Only an API-created voice-only call can use the alternate verification: a random, expiring callback token bound to that specific provider-issued call SID, account configuration, task and snooze round. The initial greeting is generic; the task text and acknowledgement controls require the bound call identity. Do not share callback links or disable signature verification. Normal signed requests remain supported; requests bearing an invalid signature are rejected.

Before turning on real reminders, configure the account and verified Voice trial sender/recipient in `.env`, keep `JARVIS_PHONE_ESCALATION_ENABLED=false`, and temporarily set `JARVIS_PHONE_TEST_ENABLED=true`. Start the separate webhook service, establish its HTTPS origin, and fill `JARVIS_PHONE_PUBLIC_URL`. Paste `<public-origin>/phone/test` into the Twilio console's Custom TwiML URL field. This route validates Twilio's signature and configured numbers and returns only a fixed greeting. It never accesses tasks. After a successful signed test and a permitted API test, set `JARVIS_PHONE_TEST_ENABLED=false` and enable actual phone escalation explicitly.

For a paid plan with compatible SMS and Voice, set `JARVIS_PHONE_MODE=sms_then_call` and follow the full SMS setup below.

## Free-trial SMS plus personalised call (managed connection)

Set `JARVIS_PHONE_MODE=trial_sms_then_voice`, `JARVIS_PHONE_AUTO_TUNNEL=true`, `JARVIS_PHONE_TEST_ENABLED=false`, and explicitly enable phone reminders. The trial sends the provider's `sms_appointment_reminders` preset two minutes after a task is due. It cannot include the actual task text or rely on replyable SMS. Five minutes after the SMS attempt, even if the trial SMS fails, a personalised call is requested if still unacknowledged. Acknowledge in the dashboard or during the call. This is subject to provider trial restrictions, verified recipient limits, available units and the five-attempt daily caps.

When the managed gateway is enabled, starting the normal FastAPI backend starts the dedicated port-8001 webhook and Cloudflare Quick Tunnel automatically. The backend derives the current public URL in memory, verifies its health, and pauses outbound reminders whenever it disconnects. No manual URL entry in Twilio is necessary. Quick Tunnels are for development, have no guaranteed uptime, and reconnect with a new URL; keep the backend and computer awake. For a permanent production setup, choose a stable authenticated HTTPS deployment.

## What it does

For new task reminders created with **Phone escalation for new tasks** enabled:

1. The usual browser alert is due at the selected time, if the browser is open.
2. After two minutes without acknowledgement, the running backend makes one SMS request to your configured, verified personal phone number.
3. Five minutes after an accepted SMS request, if still unacknowledged, it makes one outbound-call request. It skips the call if the SMS could not be confirmed and does not automatically retry failed or uncertain deliveries.
4. The call initially asks you to say **ready** or press **1** before reading your overdue task. You can say **done**, **snooze ten minutes**, **repeat the task**, **how overdue is it**, or **goodbye**. Once the task is announced, keypad 1 acknowledges, 2 snoozes for ten minutes, 3 repeats, and 0 ends the call.
5. The SMS includes an eight-character task code. Reply `DONE <code>` to acknowledge, `SNOOZE <code> 10` to postpone, or `PAUSE` to pause all JARVIS phone alerts. Provider-level `STOP` opt-outs may be processed by Twilio without reaching JARVIS; use `PAUSE` or the dashboard to pause calls as well. You can also acknowledge or cancel from the browser dashboard.

This first phone version is an interactive, task-specific dialogue using a British provider voice. It does not send your phone conversation or task data to Gemini and does not record calls. It is not a general-purpose AI phone conversation.

## Requirements

- A Twilio account with a **verified recipient you own**, and a Twilio sender number that supports both outbound SMS/Voice and inbound SMS replies in your country. Check country-specific permissions, regulations, and charges in the provider console. Twilio trial accounts may restrict custom SMS and calls.
- JARVIS's existing FastAPI backend running continuously. Phone reminders work while the browser is closed, but not if the computer or backend is shut off or asleep.
- A stable, public HTTPS endpoint for **only the separate phone webhook service** (port 8001). Do not expose the existing desktop backend (port 8000) to the internet. Your HTTPS tunnel/hosting choice must be configured explicitly before enabling live calling.

## Configure privately

In a terminal in the `backend` folder, install the provider library if it is not already installed:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-phone.txt
```

Copy the configuration fields from `phone.env.example` into the existing `backend/.env` file. Keep your existing Gemini and ElevenLabs keys intact. Fill in the Twilio account SID, auth token, sender number and your verified personal recipient in international E.164 format, and the public HTTPS URL. Do not paste secret keys or your phone number into chat. Leave `JARVIS_PHONE_ESCALATION_ENABLED=false` until everything is ready.

Run the existing backend as usual on port 8000. In a separate terminal in `backend`, run only the dedicated webhook service on port 8001:

```powershell
.\.venv\Scripts\python.exe -m uvicorn phone_webhook:app --host 127.0.0.1 --port 8001 --no-access-log
```

Configure your chosen HTTPS tunnel or host to reach port 8001 only. Set `JARVIS_PHONE_PUBLIC_URL` to its stable HTTPS origin (no path, query or trailing slash). In the Twilio number configuration, set the inbound Messaging webhook to `https://YOUR-PUBLIC-ORIGIN/phone/sms`, method POST. Outbound voice callback URLs are supplied automatically. Check that the public origin's `/health` endpoint returns `{"status":"ok"}`. Unsigned requests to the phone webhook routes are rejected. Never disable signature validation to fix a configuration issue.

When your verified number and provider setup are ready, change `JARVIS_PHONE_ESCALATION_ENABLED=true` and restart both backend processes so they load the new environment. Refresh JARVIS, click **PHONE READY**, and enable **Phone escalation for new tasks**. Schedule a short, non-sensitive test task only when you are ready for a potentially billable SMS and phone call. A normal alarm/timer remains local-only.

## Privacy and delivery limits

- The app transmits overdue task text and the configured number only to Twilio for the opted-in task. SMS and speech-to-text may be processed by the provider. Avoid including secrets or sensitive information in phone reminders.
- The phone jobs use a local SQLite database. Closing the browser does not cancel them. Changing the configured phone/account/auth token blocks existing jobs instead of redirecting them to a new recipient.
- One outbound SMS request and one call request per scheduled round, five of each per rolling 24 hours, a maximum of three snoozes per task, no automatic provider retries, no calls more than 24 hours overdue. Provider acceptance is not proof of delivery.
- Pause phone alerts in the dashboard or reply PAUSE. Set `JARVIS_PHONE_ESCALATION_ENABLED=false` and restart both processes to disable remote alerts altogether. A request already sent to the provider cannot be recalled by the app.
- The desktop backend's app-launching and AI routes should never be exposed through the public phone tunnel.

Reference: [Twilio trial restrictions](https://www.twilio.com/docs/usage/trials), [Voice Gather](https://www.twilio.com/docs/voice/twiml/gather), [webhook verification](https://www.twilio.com/docs/usage/webhooks/webhooks-faq).
