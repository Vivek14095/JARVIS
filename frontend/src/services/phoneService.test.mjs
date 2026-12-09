import assert from 'node:assert/strict'
import test from 'node:test'
import { closePhoneReminder, createPhoneReminder, mergePhoneReminders, phoneDeliveryText } from './phoneService.js'

test('phone acknowledgement and snooze synchronize without removing local-only reminders', () => {
  const local = { id: 'local', task: 'local alarm', attempts: 1, kind: 'alarm' }
  const previous = { id: 'remote', phoneBacked: true, generation: 0, attempts: 1, lastAlertAt: 100, dueAt: 90 }
  const remote = { id: 'remote', phoneBacked: true, generation: 0, dueAt: 90, smsState: 'accepted' }
  assert.deepEqual(mergePhoneReminders([local, previous], [remote]), [local, { ...remote, attempts: 1, lastAlertAt: 100 }])
  const snoozed = { ...remote, generation: 1, dueAt: 200, smsState: 'pending' }
  assert.deepEqual(mergePhoneReminders([local, previous], [snoozed]), [local, { ...snoozed, attempts: 0, lastAlertAt: null }])
  assert.deepEqual(mergePhoneReminders([local, previous], []), [local])
  assert.equal(phoneDeliveryText('accepted'), 'Requested')
})

test('the browser sends opted-in task details only to the local backend', async (t) => {
  const requests = []
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    requests.push({ url, options })
    return { ok: true, json: async () => ({ id: 'test-id', closed: true }) }
  })
  await createPhoneReminder({ id: 'test-id', task: 'Test task', dueAt: 123456, attempts: 0 })
  await closePhoneReminder('test-id', true)
  assert.equal(requests[0].url, 'http://127.0.0.1:8000/api/phone/reminders')
  assert.deepEqual(JSON.parse(requests[0].options.body), { id: 'test-id', task: 'Test task', dueAt: 123456 })
  assert.equal(requests[1].url, 'http://127.0.0.1:8000/api/phone/reminders/test-id/acknowledge')
})
