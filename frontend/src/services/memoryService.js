const STORAGE_KEY = 'jarvis.saved-memory.v1'
const MAX_MEMORIES = 20
const MAX_MEMORY_LENGTH = 300

function readMemories(storage) {
  const raw = storage.getItem(STORAGE_KEY)
  if (raw === null) return []

  const memories = JSON.parse(raw)
  if (!Array.isArray(memories) || memories.length > MAX_MEMORIES || memories.some(
    (note) => typeof note !== 'string' || !note.trim() || note.length > MAX_MEMORY_LENGTH
  )) {
    throw new Error('Invalid saved memories')
  }
  return memories
}

function writeMemories(storage, memories) {
  if (memories.length === 0) storage.removeItem(STORAGE_KEY)
  else storage.setItem(STORAGE_KEY, JSON.stringify(memories))
}

function clean(text) {
  return text.trim().replace(/[.!?]+$/, '').trim()
}

function normalize(text) {
  return text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim()
}

export function getSavedMemories(storage) {
  try {
    return readMemories(storage ?? globalThis.localStorage)
  } catch {
    return []
  }
}

// Memory changes are local and explicit. Ordinary conversation is never saved here.
export function handleMemoryCommand(message, storage) {
  const command = clean(message).replace(/^jarvis[,:]?\s+/i, '').replace(/^please\s+/i, '')
  const query = normalize(command)
  const rememberMatch = command.match(/^(?:can you |could you )?remember\s+(?:that\s+|this\s*:?\s+)(.+)$/i)
    ?? command.match(/^(?:can you |could you )?remember\s+((?:i|we)\s+.+|my\s+.+\s+(?:is|are|was|were|has|have|likes|prefers)\s+.+)$/i)
  const forgetMatch = command.match(/^(?:can you |could you )?forget(?:\s+that|\s+about)?\s+(.+)$/i)
  const listRequested = /^(?:what do you remember about me|what have you remembered|(?:show|list) (?:me )?(?:your |my |all )?(?:saved )?memor(?:y|ies)|what (?:are|is) (?:in )?(?:your |my )?saved memor(?:y|ies))$/.test(query)
  const recallMatch = command.match(/^(?:what (?:is|are)|what['’]s|who is|who['’]s)\s+(my\s+.+)$/i)
    ?? command.match(/^what did i (?:tell you|ask you to remember) about\s+(.+)$/i)
  const recallSubject = recallMatch ? normalize(recallMatch[1])
    : query === 'what do i like' ? 'i like'
      : query === 'what do i prefer' ? 'i prefer' : ''

  const rememberHelp = /^(?:remember|remember that|remember this)$/.test(query)
  if (!rememberMatch && !forgetMatch && !listRequested && !recallSubject && !rememberHelp && query !== 'forget') return null

  const result = (reply, resetHistory = false, privateReply = false) => ({ reply, resetHistory, privateReply })

  try {
    const store = storage ?? globalThis.localStorage
    if (rememberHelp) return result('What would you like me to remember, sir? Say remember that, followed by the fact.')
    if (query === 'forget') return result('Which saved memory should I forget, sir?')

    // Allow an explicit clear even if an older storage value cannot be decoded.
    if (forgetMatch && /^(?:everything|all|all memories|all my memories|all saved memories|everything about me)$/.test(normalize(forgetMatch[1]))) {
      store.removeItem(STORAGE_KEY)
      return result('All saved memories have been cleared, sir.', true)
    }

    const memories = readMemories(store)

    if (listRequested) {
      if (!memories.length) return result('I have no saved memories yet, sir.')
      return result(`I have ${memories.length} saved ${memories.length === 1 ? 'memory' : 'memories'}, sir. ${memories.map((note, index) => `${index + 1}. ${note}`).join('. ')}.`, false, true)
    }

    if (recallSubject && !rememberMatch && !forgetMatch) {
      const matches = memories.filter((note) => ` ${normalize(note)} `.includes(` ${recallSubject} `))
      // With no stored match, let the usual short-term conversation handle the question.
      if (!matches.length) return null
      return result(`My latest saved note on that is: ${matches.at(-1)}.`, false, true)
    }

    if (rememberMatch) {
      const note = clean(rememberMatch[1])
      if (!note || !normalize(note)) return result('Please tell me what to remember, sir.')
      if (note.length > MAX_MEMORY_LENGTH) return result(`That is too long for a saved memory, sir. Please keep it under ${MAX_MEMORY_LENGTH} characters.`)
      if (memories.some((saved) => normalize(saved) === normalize(note))) return result('I already have that in memory, sir.')
      if (memories.length >= MAX_MEMORIES) return result('My saved memory is full, sir. Please ask me to forget a memory before adding another.')
      writeMemories(store, [...memories, note])
      return result('Noted, sir. I will remember that in future conversations.')
    }

    const subject = normalize(clean(forgetMatch[1]))
    const exact = memories.findIndex((note) => normalize(note) === subject)
    const matches = exact >= 0 ? [exact] : memories.flatMap((note, index) => (
      subject.split(' ').length >= 2 && ` ${normalize(note)} `.includes(` ${subject} `) ? [index] : []
    ))

    if (matches.length === 0) return result('I could not find that saved memory, sir. Try saying show my saved memories.')
    if (matches.length > 1) return result('Several memories match that, sir. Please tell me more precisely which one to forget.')

    writeMemories(store, memories.filter((_, index) => index !== matches[0]))
    return result('Understood, sir. I have removed that saved memory.', true)
  } catch {
    return result('I cannot access my saved memory at present, sir. No memory changes have been confirmed.')
  }
}
