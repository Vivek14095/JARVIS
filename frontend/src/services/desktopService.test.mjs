import assert from 'node:assert/strict'
import test from 'node:test'
import { expectsReply, extractWakeCommand, isStandbyPhrase, listenOffline } from './desktopService.js'

test('standby commands match complete phrases, not ordinary conversations', () => {
  assert.equal(isStandbyPhrase('Goodbye, JARVIS!'), true)
  assert.equal(isStandbyPhrase('Jarvis, go to sleep.'), true)
  assert.equal(isStandbyPhrase('stand by'), true)
  assert.equal(isStandbyPhrase('How do I say goodbye?'), false)
  assert.equal(isStandbyPhrase('Good bye Darvis'), true)
  assert.equal(isStandbyPhrase('via Jarvis'), true)
  assert.equal(isStandbyPhrase('good bye Jarvis, please'), true)
})

test('the mic reopens only for a question, not for a completed answer', () => {
  assert.equal(expectsReply('Which city, sir?'), true)
  assert.equal(expectsReply('It is 8 PM, sir.'), false)
  assert.equal(expectsReply('The question was "What time is it?". The answer is 8 PM.'), false)
})

test('wake and command can be spoken in the same sentence', () => {
  assert.equal(extractWakeCommand('Jarvis'), '')
  assert.equal(extractWakeCommand('Wake up, Jarvis.'), '')
  assert.equal(extractWakeCommand('Hey, Jarvis, open Calculator.'), 'open Calculator.')
  assert.equal(extractWakeCommand('Open YouTube, Jarvis.'), 'Open YouTube')
  assert.equal(extractWakeCommand('Jaarvis'), '')
  assert.equal(extractWakeCommand('Are you listening, Jar Vis?'), '')
  assert.equal(extractWakeCommand('Jarvis, can you hear me?'), '')
})

test('live microphone meter passes server amplitude and resets on turn completion', async () => {
  const previousWindow = globalThis.window
  const previousFetch = globalThis.fetch
  const levels = []
  let ready = false
  let completeTurn
  globalThis.window = { setInterval, clearInterval }
  globalThis.fetch = async (url) => {
    if (String(url).endsWith('/activity')) return { ok: true, json: async () => ({ ok: true }) }
    if (String(url).includes('/partial?')) return { ok: true, json: async () => ({ text: 'test', level: .67, ready: true }) }
    return await new Promise((resolve) => { completeTurn = () => resolve({ ok: true, json: async () => ({ status: 'complete', text: 'test' }) }) })
  }
  try {
    const pending = listenOffline(new AbortController().signal, undefined, (level) => levels.push(level), () => { ready = true })
    await new Promise((resolve) => setTimeout(resolve, 180))
    completeTurn()
    await pending
    assert.ok(levels.includes(.67))
    assert.ok(ready)
    assert.equal(levels.at(-1), 0)
  } finally {
    globalThis.fetch = previousFetch
    globalThis.window = previousWindow
  }
})
