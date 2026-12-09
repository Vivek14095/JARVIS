const PHONE_BASE = 'http://127.0.0.1:8000/api/phone'

async function request(path, options) {
  const response = await fetch(`${PHONE_BASE}${path}`, options)
  if (!response.ok) {
    const data = await response.json().catch(() => ({}))
    throw new Error(typeof data.detail === 'string' ? data.detail : 'Phone reminder service unavailable')
  }
  return response.json()
}

const jsonPost = (data) => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) })

export function fetchPhoneReminders(signal) {
  return request('/reminders', { signal })
}

export function createPhoneReminder(item) {
  return request('/reminders', jsonPost({ id: item.id, task: item.task, dueAt: item.dueAt }))
}

export function closePhoneReminder(id, acknowledged) {
  return request(`/reminders/${encodeURIComponent(id)}/${acknowledged ? 'acknowledge' : 'cancel'}`, jsonPost({}))
}

export function setPhonePaused(paused) {
  return request('/pause', jsonPost({ paused }))
}

// An authoritative server list removes tasks acknowledged over SMS or via the phone call.
// A snooze changes generation, which resets the browser's local alert attempts.
export function mergePhoneReminders(local, remote) {
  const localOnly = local.filter((item) => !item.phoneBacked)
  const phoneItems = remote.map((item) => {
    const existing = local.find((previous) => previous.id === item.id && previous.phoneBacked && previous.generation === item.generation)
    return { ...item, attempts: existing?.attempts ?? 0, lastAlertAt: existing?.lastAlertAt ?? null }
  })
  return [...localOnly, ...phoneItems]
}

export function phoneDeliveryText(state) {
  return { pending: 'Waiting', claimed: 'Attempting / unconfirmed', accepted: 'Requested', failed: 'Failed', skipped: 'Skipped (SMS unconfirmed)', not_used: 'Not used (voice only)', limited: 'Daily limit reached', expired: 'Expired', configuration_changed: 'Configuration changed' }[state] ?? 'Unknown'
}
