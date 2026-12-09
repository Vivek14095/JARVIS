import assert from 'node:assert/strict'
import test from 'node:test'
import { askJarvis, rememberExchange } from './geminiService.js'

test('recent conversation exchanges are bounded and do not mutate other sessions', () => {
  const fresh = []
  let history = fresh
  for (let index = 1; index <= 10; index += 1) {
    history = rememberExchange(history, `question ${index}`, `answer ${index}`)
  }
  assert.equal(history.length, 8)
  assert.deepEqual(history[0], { user: 'question 3', assistant: 'answer 3' })
  assert.deepEqual(history[7], { user: 'question 10', assistant: 'answer 10' })
  assert.deepEqual(fresh, [])
  const bounded = rememberExchange(history, 'x'.repeat(5000), 'y'.repeat(5000))
  assert.equal(bounded.at(-1).user.length, 4000)
  assert.equal(bounded.at(-1).assistant.length, 4000)
})

test('API requests include recent exchanges, with empty history by default', async (t) => {
  const signal = new AbortController().signal
  const exchange = { user: 'Call me Alex', assistant: 'Of course, sir.' }
  const fetch = t.mock.method(globalThis, 'fetch', async () => ({
    ok: true,
    json: async () => ({ response: 'Alex.' }),
  }))
  assert.equal(await askJarvis('What is my name?', signal, [exchange]), 'Alex.')
  assert.deepEqual(JSON.parse(fetch.mock.calls[0].arguments[1].body), {
    message: 'What is my name?', history: [exchange],
  })
  assert.equal(fetch.mock.calls[0].arguments[1].signal, signal)
  await askJarvis('Hello', signal)
  assert.deepEqual(JSON.parse(fetch.mock.calls[1].arguments[1].body), {
    message: 'Hello', history: [],
  })
})
