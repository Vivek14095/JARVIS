const BASE = 'http://127.0.0.1:8000/api/desktop'
let clientId
let pageClosing = false

function getClientId() {
  return clientId ??= globalThis.crypto.randomUUID()
}

async function jsonRequest(path, options) {
  const response = await fetch(`${BASE}${path}`, options)
  if (!response.ok) throw new Error('Desktop controller is unavailable')
  return response.json()
}

function post(path, body, signal) {
  return jsonRequest(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal })
}

export function getDesktopStatus(signal) { return jsonRequest('/status', { signal }) }
export function reportDesktopActivity(busy, signal) { return pageClosing ? Promise.resolve({ ok: true }) : post('/activity', { clientId: getClientId(), busy }, signal) }
export function claimDesktopWake(wakeId, signal) { return pageClosing ? Promise.resolve({ claimed: false }) : post('/claim-wake', { clientId: getClientId(), wakeId }, signal) }
async function withTurnMeter(turnPath, payload, signal, onPartial, onLevel, onReady) {
  const id = getClientId()
  const turnId = globalThis.crypto.randomUUID()
  let complete = false
  let polling = false
  const query = new URLSearchParams({ clientId: id, turnId })
  const poll = async () => {
    if (complete || polling || signal.aborted) return
    polling = true
    try {
      const data = await jsonRequest(`/partial?${query}`, { signal })
      if (!complete && !signal.aborted) {
        if (data.ready) onReady?.()
        if (data.text) onPartial?.(data.text)
        onLevel?.(Number.isFinite(data.level) ? data.level : 0)
      }
    } catch { /* The final response remains authoritative. */ }
    finally { polling = false }
  }
  const timer = window.setInterval(poll, 100)
  try { return await post(turnPath, { ...payload, clientId: id, turnId }, signal) }
  finally { complete = true; window.clearInterval(timer); onLevel?.(0) }
}
export async function listenOffline(signal, onPartial, onLevel, onReady) {
  for (let attempt = 0; attempt < 5; attempt++) {
    if (signal.aborted) return { status: 'cancelled' }
    await reportDesktopActivity(true, signal)
    const result = await withTurnMeter('/listen', {}, signal, onPartial, onLevel, onReady)
    if (result.status !== 'busy' || attempt === 4) return result
    await new Promise((resolve) => window.setTimeout(resolve, 750))
  }
}
export function releaseDesktopActivity() {
  pageClosing = true
  if (!clientId) return
  const id = clientId
  // Plain-text beacon is sent without a CORS preflight while the window is closing.
  const body = new Blob([id], { type: 'text/plain' })
  if (!navigator.sendBeacon?.(`${BASE}/release`, body)) {
    void fetch(`${BASE}/release`, { method: 'POST', body, keepalive: true }).catch(() => {})
  }
  clientId = undefined
}
export function resumeDesktopActivity() { pageClosing = false }
export async function speakDesktop(text, localOnly, signal, onLevel) {
  await reportDesktopActivity(true, signal)
  return withTurnMeter('/speak', { text, localOnly }, signal, undefined, onLevel)
}

export function isStandbyPhrase(text) {
  const normalized = text.toLowerCase().replace(/[^a-z\s]/g, ' ').trim().replace(/\s+/g, ' ')
  const name = '(?:jarvis|darvis|jervis|jarves|garvis)'
  return new RegExp(`^(?:${name} )?(?:good ?bye|bye|go to standby|go to sleep|stand by|standby|good night|stop listening|end conversation)(?: ${name})?(?: sir| please)?$`).test(normalized)
    || new RegExp(`^via ${name}$`).test(normalized)
}

export function expectsReply(text) {
  // Only genuine follow-up questions should reopen the conversation microphone.
  return /\?\s*["'”’)]*\s*$/.test(text.trim())
}

export function extractWakeCommand(text = '') {
  return text.trim()
    .replace(/\b(?:ja+rvis|jervis|darvis|jarves|garvis|jar\s+(?:vis|base|ves|vice))\b/gi, 'Jarvis')
    .replace(/^(?:hey|hello|hi|okay|ok)\s*[,!]?\s*/i, '')
    .replace(/^(?:wake\s+up\s*[,!]?\s*)?(?:jarvis|darvis|jervis)\b\s*[,!:.?-]*\s*/i, '')
    .replace(/\s*[,!:.?-]?\s*\b(?:jarvis|darvis|jervis)\b[.!?,\s]*$/i, '')
    .replace(/^(?:wake\s+up|hey|hello|hi|okay|ok|are\s+you\s+(?:there|listening)|can\s+you\s+hear\s+me)[.!?,\s]*$/i, '')
    .trim()
}
