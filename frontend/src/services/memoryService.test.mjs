import assert from 'node:assert/strict'
import test from 'node:test'
import { getSavedMemories, handleMemoryCommand } from './memoryService.js'

function createStorage() {
  const data = new Map()
  return {
    getItem: (key) => data.get(key) ?? null,
    setItem: (key, value) => data.set(key, value),
    removeItem: (key) => data.delete(key),
  }
}

test('memory is explicitly saved, survives new conversation calls, and avoids duplicates', () => {
  const storage = createStorage()
  assert.equal(handleMemoryCommand('My favourite colour is red', storage), null)
  assert.equal(handleMemoryCommand('Remember when we talked about music?', storage), null)
  assert.equal(handleMemoryCommand('Remember my name?', storage), null)
  assert.deepEqual(getSavedMemories(storage), [])
  assert.match(handleMemoryCommand('JARVIS, please remember that my favourite colour is blue.', storage).reply, /will remember/)
  assert.match(handleMemoryCommand('Remember I like jazz', storage).reply, /will remember/)
  assert.match(handleMemoryCommand('Remember my name is Alex', storage).reply, /will remember/)
  assert.match(handleMemoryCommand('Remember that MY FAVOURITE COLOUR IS BLUE!', storage).reply, /already/)
  assert.deepEqual(getSavedMemories(storage), ['my favourite colour is blue', 'I like jazz', 'my name is Alex'])
  const list = handleMemoryCommand('What do you remember about me?', storage)
  assert.match(list.reply, /my favourite colour is blue/)
  assert.equal(list.privateReply, true)
  const recall = handleMemoryCommand('What is my favourite colour?', storage)
  assert.match(recall.reply, /blue/)
  assert.equal(recall.privateReply, true)
  assert.equal(handleMemoryCommand('What is my favourite food?', storage), null)
  assert.deepEqual(getSavedMemories(createStorage()), [])
})

test('forgetting is specific, ambiguous matches are not deleted, and clear resets history', () => {
  const storage = createStorage()
  handleMemoryCommand('Remember that my favourite song is Song A', storage)
  handleMemoryCommand('Remember that my favourite song is Song B', storage)
  assert.match(handleMemoryCommand('Forget my favourite song', storage).reply, /Several memories/)
  assert.equal(getSavedMemories(storage).length, 2)
  assert.equal(handleMemoryCommand('Forget my favourite song is Song A', storage).resetHistory, true)
  assert.deepEqual(getSavedMemories(storage), ['my favourite song is Song B'])
  assert.equal(handleMemoryCommand('Forget something else', storage).resetHistory, false)
  assert.equal(handleMemoryCommand('Forget all memories', storage).resetHistory, true)
  assert.deepEqual(getSavedMemories(storage), [])
})

test('limits and storage errors do not falsely confirm a memory write', () => {
  const storage = createStorage()
  assert.match(handleMemoryCommand(`Remember that ${'x'.repeat(301)}`, storage).reply, /too long/)
  for (let n = 0; n < 20; n += 1) handleMemoryCommand(`Remember that note ${n}`, storage)
  assert.match(handleMemoryCommand('Remember that one extra note', storage).reply, /memory is full/)
  assert.equal(getSavedMemories(storage).length, 20)

  const brokenStorage = { ...createStorage(), setItem: () => { throw new Error('Storage blocked') } }
  assert.match(handleMemoryCommand('Remember that I like tea', brokenStorage).reply, /cannot access/)
  assert.deepEqual(getSavedMemories(brokenStorage), [])
})
