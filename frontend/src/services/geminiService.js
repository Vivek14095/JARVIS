const MAX_HISTORY_EXCHANGES = 8
const MAX_HISTORY_TEXT_LENGTH = 4000

export function rememberExchange(history, user, assistant) {
  return [
    ...history,
    {
      user: user.slice(0, MAX_HISTORY_TEXT_LENGTH),
      assistant: assistant.slice(0, MAX_HISTORY_TEXT_LENGTH),
    },
  ].slice(-MAX_HISTORY_EXCHANGES)
}

export async function askJarvis(message, signal, history = []) {
  const response = await fetch('http://127.0.0.1:8000/api/chat', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ message, history }),
    signal,
  })

  if (!response.ok) {
    throw new Error(`JARVIS API error: ${response.status}`)
  }

  const data = await response.json()
  if (typeof data.response !== 'string' || !data.response.trim()) {
    throw new Error('JARVIS returned an empty response')
  }
  return data.response
}
