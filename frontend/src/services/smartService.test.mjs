import assert from 'node:assert/strict'
import test from 'node:test'
import { getTemperature, getWeatherCity, guardChatReply, openTarget, parseSchedule, parseSmartCommand, setWeatherCity } from './smartService.js'
import { createReminder, FOLLOW_UP_DELAY_MS, loadReminders, markAlert, nextDueReminder, saveReminders } from './reminderService.js'

const now = new Date(2026, 10, 20, 10, 0, 0)

test('opens allowlisted apps and public web addresses without accepting arbitrary commands', () => {
  assert.deepEqual(parseSmartCommand('Jarvis, open VS Code'), { type: 'open', action: 'open_app', target: 'visual studio code' })
  assert.deepEqual(parseSmartCommand('Open YouTube'), { type: 'open', action: 'open_website', target: 'https://www.youtube.com' })
  assert.deepEqual(parseSmartCommand('Open example dot com'), { type: 'open', action: 'open_website', target: 'https://example.com/' })
  assert.deepEqual(parseSmartCommand('Jarvis, could you please open YouTube for me?'), { type: 'open', action: 'open_website', target: 'https://www.youtube.com' })
  assert.deepEqual(parseSmartCommand('Could you, Jarvis, open Brave, please?'), { type: 'open', action: 'open_app', target: 'brave' })
  for (const command of ['Open cmd.exe /c dir', 'Open file:///C:/Windows', 'Open javascript:alert(1)', 'Open not-a-domain']) {
    assert.equal(parseSmartCommand(command).type, 'help')
  }
  assert.equal(parseSmartCommand('Tell me a story'), null)
})

test('bare sites and app names are actionable and chat cannot falsely confirm a launch', async () => {
  const youtube = { type: 'open', action: 'open_website', target: 'https://www.youtube.com' }
  for (const phrase of ['youtube.com', 'YouTube', 'Jarvis, YouTube.', 'You Tube', 'Um, Jarvis, open YouTube', 'I want you to open YouTube']) {
    assert.deepEqual(parseSmartCommand(phrase), youtube)
  }
  assert.equal(parseSmartCommand('What is YouTube?'), null)
  assert.equal(parseSmartCommand('Do not open YouTube'), null)
  assert.equal(parseSmartCommand('cmd.exe'), null)
  let called = false
  await openTarget(parseSmartCommand('youtube.com'), undefined, async (url, options) => {
    called = true
    assert.match(url, /\/api\/action$/)
    assert.deepEqual(JSON.parse(options.body), { action: 'open_website', target: 'https://www.youtube.com' })
    return { ok: true, json: async () => ({ status: 'opened' }) }
  })
  assert.equal(called, true)
  assert.match(guardChatReply('Right away, sir. Opening YouTube for you now.'), /have not opened anything/)
  assert.match(guardChatReply("I've opened Facebook, sir."), /have not opened anything/)
  assert.equal(guardChatReply('YouTube is a video sharing website.'), 'YouTube is a video sharing website.')
})

test('understands clock and interval schedules without guessing AM or PM', () => {
  assert.equal(parseSchedule('in five minutes', now), now.getTime() + 300000)
  assert.equal(parseSchedule('7 AM', now), new Date(2026, 10, 21, 7).getTime())
  assert.equal(parseSchedule('seven thirty pm', now), new Date(2026, 10, 20, 19, 30).getTime())
  assert.equal(parseSchedule('19:30', now), new Date(2026, 10, 20, 19, 30).getTime())
  assert.equal(parseSchedule('7', now), null)
  assert.equal(parseSchedule('25:00', now), null)
  assert.equal(parseSchedule('today at 7 am', now), null)
  assert.equal(parseSchedule('tomorrow at 7 pm', now), new Date(2026, 10, 21, 19).getTime())
  assert.deepEqual(parseSmartCommand('Remind me to finish my homework in 10 minutes', now), {
    type: 'schedule', kind: 'reminder', task: 'finish my homework', dueAt: now.getTime() + 600000,
  })
  assert.equal(parseSmartCommand('Set an alarm for 7 AM', now).dueAt, new Date(2026, 10, 21, 7).getTime())
  assert.equal(parseSmartCommand('Remind me to study tomorrow at 7 pm', now).dueAt, new Date(2026, 10, 21, 19).getTime())
  assert.equal(parseSmartCommand('Set a timer for 30 seconds', now).kind, 'timer')
})

test('reminder persists, alerts once, follows up once and remains due until acknowledged', () => {
  const store = new Map()
  const storage = { getItem: (name) => store.get(name) ?? null, setItem: (name, value) => store.set(name, value) }
  const due = now.getTime() + 1000
  const reminder = createReminder({ kind: 'reminder', task: 'study', dueAt: due }, 'test-id')
  assert.equal(saveReminders([reminder], storage), true)
  let reminders = loadReminders(storage)
  assert.equal(nextDueReminder(reminders, due - 1), null)
  assert.equal(nextDueReminder(reminders, due).id, 'test-id')
  reminders = markAlert(reminders, 'test-id', due)
  assert.equal(nextDueReminder(reminders, due + FOLLOW_UP_DELAY_MS - 1), null)
  assert.equal(nextDueReminder(reminders, due + FOLLOW_UP_DELAY_MS).id, 'test-id')
  reminders = markAlert(reminders, 'test-id', due + FOLLOW_UP_DELAY_MS)
  assert.equal(nextDueReminder(reminders, due + FOLLOW_UP_DELAY_MS * 2), null)
  assert.equal(reminders[0].attempts, 2)
  assert.equal(saveReminders([], storage), true)
  assert.deepEqual(loadReminders(storage), [])
})

test('weather lookup transmits only the requested city and public coordinates to Open-Meteo', async () => {
  assert.deepEqual(parseSmartCommand('What is the temperature in Mumbai?'), { type: 'weather', city: 'Mumbai' })
  assert.deepEqual(parseSmartCommand('What is the temperature of my location?'), { type: 'weather', city: null })
  const store = new Map()
  const storage = { getItem: (name) => store.get(name) ?? null, setItem: (name, value) => store.set(name, value) }
  assert.equal(setWeatherCity('Mumbai', storage), true)
  assert.equal(getWeatherCity(storage), 'Mumbai')
  const requests = []
  const fakeFetch = async (input) => {
    const url = new URL(input)
    requests.push(url)
    if (url.hostname === 'geocoding-api.open-meteo.com') return { ok: true, json: async () => ({ results: [{ name: 'Mumbai', country: 'India', latitude: 19.07, longitude: 72.88 }] }) }
    return { ok: true, json: async () => ({ current: { temperature_2m: 30.2, apparent_temperature: 34.4 } }) }
  }
  const weather = await getTemperature('Mumbai', undefined, fakeFetch)
  assert.deepEqual(weather, { location: 'Mumbai, India', temperature: 30, feelsLike: 34 })
  assert.equal(requests[0].searchParams.get('name'), 'Mumbai')
  assert.equal(requests[1].hostname, 'api.open-meteo.com')
  assert.equal(requests[1].searchParams.get('latitude'), '19.07')
})

test('launch actions request only the explicit URL or app name at the local endpoint', async () => {
  const calls = []
  await openTarget(parseSmartCommand('Open Notepad'), undefined, async (url, options) => {
    calls.push({ url, body: JSON.parse(options.body) })
    return { ok: true, json: async () => ({ status: 'opened' }) }
  })
  assert.deepEqual(calls, [{ url: 'http://127.0.0.1:8000/api/action', body: { action: 'open_app', target: 'notepad' } }])
})
