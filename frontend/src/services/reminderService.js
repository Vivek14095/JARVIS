const STORAGE_KEY = 'jarvis.reminders.v1'
export const MAX_REMINDERS = 30
export const FOLLOW_UP_DELAY_MS = 2 * 60 * 1000

export function loadReminders(storage) {
  try {
    const data = JSON.parse((storage ?? globalThis.localStorage).getItem(STORAGE_KEY) || '[]')
    if (!Array.isArray(data)) return []
    return data.filter((item) => item && typeof item.id === 'string' && typeof item.task === 'string'
      && ['reminder', 'alarm', 'timer'].includes(item.kind) && Number.isFinite(item.dueAt)
      && Number.isInteger(item.attempts) && item.attempts >= 0 && item.attempts <= 2
      && (item.lastAlertAt === null || Number.isFinite(item.lastAlertAt))).slice(0, MAX_REMINDERS)
  } catch {
    return []
  }
}

export function saveReminders(reminders, storage) {
  try {
    (storage ?? globalThis.localStorage).setItem(STORAGE_KEY, JSON.stringify(reminders))
    return true
  } catch {
    return false
  }
}

export function createReminder(command, id = globalThis.crypto.randomUUID()) {
  return { id, kind: command.kind, task: command.task.trim().slice(0, 200), dueAt: command.dueAt, attempts: 0, lastAlertAt: null }
}

export function sortedReminders(reminders) {
  return [...reminders].sort((first, second) => first.dueAt - second.dueAt)
}

export function nextDueReminder(reminders, now = Date.now()) {
  return sortedReminders(reminders).find((item) => item.dueAt <= now && (
    item.attempts === 0 || (item.attempts === 1 && item.lastAlertAt !== null && now - item.lastAlertAt >= FOLLOW_UP_DELAY_MS)
  )) ?? null
}

export function markAlert(reminders, id, now = Date.now()) {
  return reminders.map((item) => item.id === id ? { ...item, attempts: Math.min(item.attempts + 1, 2), lastAlertAt: now } : item)
}

export function formatDueDate(dueAt) {
  return new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(dueAt))
}

export function reminderAnnouncement(item) {
  const followUp = item.attempts > 0
  if (item.kind === 'alarm' || item.kind === 'timer') return followUp
    ? `Your ${item.kind} is still awaiting acknowledgement, sir. Say acknowledge reminder or use the button.`
    : `Your ${item.kind} is due, sir. Say acknowledge reminder when you are ready.`
  return followUp
    ? `Sir, your task is overdue: ${item.task}. Please acknowledge the reminder when you are ready.`
    : `A reminder for you, sir. It is time to ${item.task}. Say acknowledge reminder when you have taken note.`
}
