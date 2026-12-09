const APP_NAMES = new Map([
  ['calculator', 'calculator'], ['calc', 'calculator'], ['notepad', 'notepad'],
  ['paint', 'paint'], ['file explorer', 'file explorer'], ['explorer', 'file explorer'],
  ['settings', 'settings'], ['windows settings', 'settings'], ['task manager', 'task manager'],
  ['chrome', 'chrome'], ['google chrome', 'chrome'], ['edge', 'edge'], ['microsoft edge', 'edge'],
  ['brave', 'brave'], ['brave browser', 'brave'],
  ['vs code', 'visual studio code'], ['vscode', 'visual studio code'], ['visual studio code', 'visual studio code'],
])

const WEBSITE_NAMES = new Map([
  ['google', 'https://www.google.com'], ['youtube', 'https://www.youtube.com'],
  ['you tube', 'https://www.youtube.com'], ['youtube.com', 'https://www.youtube.com'], ['www.youtube.com', 'https://www.youtube.com'],
  ['gmail', 'https://mail.google.com'], ['instagram', 'https://www.instagram.com'],
  ['github', 'https://github.com'], ['whatsapp', 'https://web.whatsapp.com'],
  ['chatgpt', 'https://chatgpt.com'], ['spotify', 'https://open.spotify.com'],
  ['netflix', 'https://www.netflix.com'], ['wikipedia', 'https://www.wikipedia.org'],
])

const CITY_KEY = 'jarvis.weather-city.v1'
const NUMBER_WORDS = new Map(Object.entries({ zero: 0, a: 1, an: 1, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10, eleven: 11, twelve: 12, fifteen: 15, twenty: 20, thirty: 30, forty: 40, fifty: 50, sixty: 60 }))

function clean(message) {
  return message.trim().replace(/’/g, "'")
    .replace(/[.!?]+$/, '').trim()
    .replace(/^(?:(?:um|uh|erm|well|okay|ok)\b[,\s]+)+/i, '')
    .replace(/^(?:(?:hey|hi|hello)[,\s]+)?(?:jarvis|darvis|jervis)[,!:\s]+/i, '')
    .replace(/,\s*(?:jarvis|darvis|jervis)\s*,\s*/gi, ' ')
    .replace(/\s*[,;]?\s+\b(?:jarvis|darvis|jervis)\b[.!?]*$/i, '')
    .replace(/^(?:(?:um|uh|erm|well|okay|ok)\b[,\s]+)+/i, '')
    .replace(/^(?:please\s+)?(?:(?:can|could|would|will) you\s+)?(?:please\s+)?/i, '')
    .replace(/\s*[,;]?\s+(?:for me\s+)?please$/i, '')
    .replace(/\s+for me$/i, '').trim()
}

function number(value) {
  return /^\d+$/.test(value) ? Number(value) : NUMBER_WORDS.get(value)
}

export function parseSchedule(value, now = new Date()) {
  let input = value.toLowerCase().trim().replace(/a\.m\.?/g, 'am').replace(/p\.m\.?/g, 'pm').replace(/^(?:for|at)\s+/, '')
  const namedDay = input.match(/^(today|tomorrow)\s+(?:at\s+)?(.+)$/)
  if (namedDay) input = namedDay[2]
  const duration = input.match(/^(?:in\s+)?(\d+|\w+)\s*(seconds?|minutes?|hours?)$/)
  if (duration) {
    const amount = number(duration[1])
    const milliseconds = amount * (duration[2].startsWith('second') ? 1000 : duration[2].startsWith('minute') ? 60000 : 3600000)
    return !namedDay && Number.isFinite(milliseconds) && milliseconds > 0 && milliseconds <= 7 * 86400000 ? now.getTime() + milliseconds : null
  }
  const meridiem = input.match(/\s*(am|pm)$/)?.[1]
  const clockInput = input.replace(/\s*(?:am|pm)$/, '').trim()
  const clock = clockInput.match(/^(\d{1,2}|[a-z]+)(?:[:\s]+(\d{1,2}|[a-z]+))?$/)
  if (!clock) return null
  let hour = number(clock[1])
  const minute = clock[2] ? number(clock[2]) : 0
  if (!Number.isInteger(hour) || !Number.isInteger(minute) || minute < 0 || minute > 59 || hour < 0 || hour > 23) return null
  if (meridiem) {
    if (hour < 1 || hour > 12) return null
    hour = (hour % 12) + (meridiem === 'pm' ? 12 : 0)
  } else if (!clock[2]) {
    return null // Ask for AM/PM rather than guessing a bare hour.
  }
  const due = new Date(now)
  if (namedDay?.[1] === 'tomorrow') due.setDate(due.getDate() + 1)
  due.setHours(hour, minute, 0, 0)
  if (due <= now) {
    if (namedDay?.[1] === 'today') return null
    due.setDate(due.getDate() + 1)
  }
  return due.getTime()
}

function websiteAddress(target) {
  const spoken = target.replace(/\s+dot\s+/gi, '.').replace(/\s+slash\s+/gi, '/').trim()
  if (/\s/.test(spoken) || /^(?!https?:)[a-z][a-z0-9+.-]*:/i.test(spoken) || /\.(?:exe|bat|cmd|ps1|msi|dll|lnk|vbs|scr)$/i.test(spoken)) return null
  try {
    const url = new URL(/^https?:\/\//i.test(spoken) ? spoken : `https://${spoken}`)
    if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password || url.port || !/^[a-z0-9.-]+\.[a-z][a-z0-9-]+$/i.test(url.hostname)) return null
    return url.href
  } catch {
    return null
  }
}

function launchTarget(target) {
  const cleanTarget = target.trim().replace(/^["“]|["”]$/g, '').replace(/\s+(?:app|website|site)$/, '').trim()
  const alias = cleanTarget.toLowerCase()
  if (APP_NAMES.has(alias)) return { type: 'open', action: 'open_app', target: APP_NAMES.get(alias) }
  const url = WEBSITE_NAMES.get(alias) ?? websiteAddress(cleanTarget)
  return url ? { type: 'open', action: 'open_website', target: url } : null
}

function parseWeather(command) {
  let text = command.trim()
  const forecastWord = /\bforecast\b/i.test(text)
  let period = null
  let days
  const range = text.match(/\b(?:(?:for|over)\s+)?(?:the\s+)?(?:next|coming|upcoming)\s+(\d+|one|two|three|four|five|six|seven)\s+days?\b/i)
    ?? text.match(/\b(\d+|one|two|three|four|five|six|seven)[ -]day\s+forecast\b/i)
  if (range) {
    period = 'forecast'
    days = Math.min(7, Math.max(1, number(range[1].toLowerCase()) || 3))
    text = text.replace(range[0], range[0].toLowerCase().endsWith('forecast') ? 'forecast' : '').trim()
  } else if (/\b(?:next week|this week|weekly)\b/i.test(text)) {
    period = 'forecast'; days = 7
    text = text.replace(/\b(?:(?:for|over)\s+)?(?:the\s+)?(?:next week|this week|weekly)\b/gi, '').trim()
  } else if (/\btomorrow(?:'s)?\b/i.test(text)) {
    period = 'tomorrow'
    text = text.replace(/\b(?:for\s+)?tomorrow(?:'s)?\b/gi, '').trim()
  } else if (/\btoday(?:'s)?\b/i.test(text)) {
    period = 'today'
    text = text.replace(/\b(?:for\s+)?today(?:'s)?\b/gi, '').trim()
  } else if (forecastWord) { period = 'forecast'; days = 3 }

  text = text.replace(/\b(?:right now|currently|now)\b/gi, '').replace(/\s+/g, ' ').trim()
  let match = text.match(/^how (?:hot|cold|warm|windy|humid) is it(?:\s+(?:(?:in|at|of|for)\s+)?(.+))?$/i)
    ?? text.match(/^(?:will it|is it going to) (?:rain|snow)(?:\s+(?:(?:in|at|of|for)\s+)?(.+))?$/i)
    ?? text.match(/^is it (?:raining|snowing)(?:\s+(?:(?:in|at|of|for)\s+)?(.+))?$/i)
  if (!match) {
    const noun = '(?:weather(?: forecast| conditions| report| like)?|temperature|forecast|chance of rain|rain forecast|humidity|wind speed)'
    const prefix = '(?:(?:what(?: is|\'s| will)|how(?: is|\'s)|tell(?: me)?|show(?: me)?|give(?: me)?|get|check|what about)\\s+)?(?:me\\s+)?(?:the\\s+)?(?:current\\s+|latest\\s+)?'
    match = text.match(new RegExp(`^${prefix}${noun}(?:\\s+be)?(?:\\s+(?:(?:in|at|of|for)\\s+)?(.+))?$`, 'i'))
    if (!match && !/^(?:what|why|how|when|who|explain|describe|tell)\b/i.test(text)) match = text.match(new RegExp(`^(.+?)\\s+${noun}$`, 'i'))
  }
  if (!match) return null
  let city = match[1]?.trim().replace(/^(?:the )?city of\s+/i, '').replace(/\s+in (?:degrees )?celsius$/i, '')
  if (!city || /^(?:my (?:current )?(?:location|city|area|place)|current location|local|here|outside|near me|around me)$/i.test(city)) city = null
  const result = { type: 'weather', city }
  if (period) result.period = period
  if (days) result.days = days
  return result
}

export function parseSmartCommand(message, now = new Date()) {
  const command = clean(message)
  const query = command.toLowerCase()

  const city = command.match(/^(?:set|change) (?:my )?(?:weather city|home city) to\s+(.+)$/i)
  if (city) return { type: 'set_city', city: city[1].trim() }

  if (/^(?:enable|allow|use|turn on|grant) (?:my |device |current )?(?:location(?: access| permission)?)(?: for weather)?$/i.test(query)) return { type: 'weather_location', enable: true }
  if (/^(?:disable|turn off|stop using|revoke) (?:my |device |current )?location(?: access| permission)?$/i.test(query)) return { type: 'weather_location', enable: false }

  if (/^(?:what(?: is|'s) the (?:time|date)|tell me the (?:time|date)|current (?:time|date))$/i.test(query)) {
    return { type: query.includes('date') ? 'date' : 'time' }
  }

  const weather = parseWeather(command)
  if (weather) return weather
  if (/\b(?:weather|temperature|forecast|chance of rain)\b/i.test(query) && /\b(?:today|tomorrow|current|here|outside|my location|next week)\b/i.test(query) && !/^(?:explain|why|how does)\b/.test(query)) return { type: 'help', reply: 'Which city and time period should I check for live weather, sir?' }

  const alarm = command.match(/^set (?:an? )?alarm(?:\s+for)?\s+(.+)$/i)
  const reminder = command.match(/^remind me to\s+(.+)\s+(today|tomorrow)\s+(?:at\s+)?(.+)$/i)
    ?? command.match(/^remind me to\s+(.+)\s+(in|at|for)\s+(.+)$/i)
  const timer = command.match(/^set (?:a )?timer(?:\s+for)?\s+(.+)$/i)
  if (alarm || reminder || timer) {
    const schedule = reminder ? `${reminder[2]} ${reminder[3]}` : (alarm ?? timer)[1]
    const dueAt = parseSchedule(schedule, now)
    if (!dueAt) return { type: 'help', reply: 'Please give me a time such as seven AM, six thirty PM as 6:30 PM, or in five minutes, sir.' }
    return { type: 'schedule', kind: reminder ? 'reminder' : timer ? 'timer' : 'alarm', task: reminder ? reminder[1].trim() : timer ? 'Timer' : 'Alarm', dueAt }
  }
  if (/^(?:set (?:an? )?alarm|set (?:a )?timer|remind me)$/i.test(query)) return { type: 'help', reply: 'Tell me a time, sir. For example, set an alarm in five minutes, or remind me to study at seven PM.' }
  if (/^remind me to\b/i.test(query)) return { type: 'help', reply: 'When should I remind you, sir? Please say the task and the time together.' }

  if (/^(?:show|list)(?: me)? (?:my |all )?(?:reminders|alarms|tasks|timers)$/.test(query)) return { type: 'list_reminders' }
  if (/^(?:acknowledge|dismiss|mark done|complete)(?: (?:the|my))? (?:reminder|alarm|timer|task)$/.test(query)) return { type: 'acknowledge' }
  if (/^(?:cancel|delete)(?: (?:the|my))? (?:reminder|alarm|timer)$/.test(query)) return { type: 'cancel_one' }

  const open = command.match(/^(?:(?:i (?:want|would like)(?: you)?|i'd like(?: you)?) to\s+)?(?:open(?: up)?|launch|start|go to|navigate to|visit|take me to|bring up|run)\s+(?:(?:the|a)\s+)?(?:website\s+(?:of\s+|called\s+)?)?(.+)$/i)
  if (open) {
    const result = launchTarget(open[1])
    if (result) return result
    return { type: 'help', reply: 'That app is not currently supported, sir. Try Calculator, Notepad, File Explorer, Chrome, Brave, Edge, VS Code, or say the website address.' }
  }
  // A bare recognized name or complete public URL is a natural launch shorthand.
  // Never interpret arbitrary conversational text as an executable action.
  const bare = launchTarget(command)
  if (bare) return bare
  if (/^(?:open(?: up)?|launch|start|go to|navigate to|visit|take me to|bring up|run)(?:\s+it)?$/i.test(command)) {
    return { type: 'help', reply: 'Which app or website should I open, sir?' }
  }
  return null
}

export function guardChatReply(reply) {
  // The generic AI chat endpoint cannot perform desktop actions. A spoken claim
  // must never substitute for a successful call to the local action service.
  const claim = /\b(?:i(?:\s+(?:am|have|will)|['’](?:m|ve|ll))\s+(?:(?:just|now|already)\s+)?(?:open(?:ed|ing)?|launch(?:ed|ing)?)\s+(?!with\b|(?:a|the)\s+discussion\b)|(?:^|[.!?]\s+)(?:opening|launching)\s+[^.!?]+(?:for you|now)\b|(?:right away|certainly|of course|understood)[^.!?]*[.!?]\s*(?:opening|launching)\b)/i
  return claim.test(reply) ? 'I have not opened anything yet, sir. Which app or website would you like me to open?' : reply
}

export function getWeatherCity(storage) {
  try { return (storage ?? globalThis.localStorage).getItem(CITY_KEY) || null } catch { return null }
}

export function setWeatherCity(city, storage) {
  if (!validCity(city)) return false
  try { (storage ?? globalThis.localStorage).setItem(CITY_KEY, city); return true } catch { return false }
}

function validCity(city) {
  return typeof city === 'string' && city.length >= 2 && city.length <= 80 && /^[\p{L}\p{N}\s.,'’()-]+$/u.test(city)
}

export async function getTemperature(city, signal, fetcher = fetch) {
  if (!validCity(city)) throw new Error('Please specify a city')
  // Only the requested city and its public city-centre coordinates go to Open-Meteo.
  const locationResponse = await fetcher(`https://geocoding-api.open-meteo.com/v1/search?${new URLSearchParams({ name: city, count: '1', language: 'en', format: 'json' })}`, { signal })
  if (!locationResponse.ok) throw new Error('Weather lookup failed')
  const place = (await locationResponse.json()).results?.[0]
  if (!place || !Number.isFinite(place.latitude) || !Number.isFinite(place.longitude)) return null
  const parameters = new URLSearchParams({ latitude: String(place.latitude), longitude: String(place.longitude), current: 'temperature_2m,apparent_temperature', temperature_unit: 'celsius' })
  const weatherResponse = await fetcher(`https://api.open-meteo.com/v1/forecast?${parameters}`, { signal })
  if (!weatherResponse.ok) throw new Error('Weather lookup failed')
  const current = (await weatherResponse.json()).current
  if (!Number.isFinite(current?.temperature_2m)) throw new Error('Temperature unavailable')
  return {
    location: [...new Set([place.name, place.admin1, place.country].filter(Boolean))].join(', '),
    temperature: Math.round(current.temperature_2m),
    feelsLike: Number.isFinite(current.apparent_temperature) ? Math.round(current.apparent_temperature) : null,
  }
}

export async function openTarget(command, signal, fetcher = fetch) {
  const response = await fetcher('http://127.0.0.1:8000/api/action', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action: command.action, target: command.target }), signal,
  })
  if (!response.ok) {
    const error = await response.json().catch(() => ({}))
    throw new Error(typeof error.detail === 'string' ? error.detail : 'Could not open your request')
  }
  if ((await response.json()).status !== 'opened') throw new Error('Could not open your request')
}
