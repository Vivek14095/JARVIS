const LOCATION_KEY = 'jarvis.location-preference.v1'

export function getLocationPreference(storage = globalThis.localStorage) {
  try { return storage?.getItem(LOCATION_KEY) || 'ask' } catch { return 'ask' }
}

export function setLocationPreference(value, storage = globalThis.localStorage) {
  try { storage?.setItem(LOCATION_KEY, value) } catch { /* Browser permission still applies. */ }
}

export function getDeviceLocation(signal, geolocation = globalThis.navigator?.geolocation) {
  return new Promise((resolve, reject) => {
    if (!geolocation) return reject(new Error('Device location is unavailable in this window.'))
    if (signal?.aborted) return reject(new DOMException('Cancelled', 'AbortError'))
    let done = false
    const finish = (error, location) => {
      if (done) return
      done = true
      signal?.removeEventListener('abort', cancel)
      if (error) reject(error)
      else resolve(location)
    }
    const cancel = () => finish(new DOMException('Cancelled', 'AbortError'))
    signal?.addEventListener('abort', cancel, { once: true })
    geolocation.getCurrentPosition(({ coords }) => {
      if (!Number.isFinite(coords.latitude) || !Number.isFinite(coords.longitude)) return finish(new Error('Device location is unavailable.'))
      finish(null, { latitude: +coords.latitude.toFixed(3), longitude: +coords.longitude.toFixed(3), accuracy: Number.isFinite(coords.accuracy) ? coords.accuracy : undefined })
    }, (error) => {
      const message = error.code === 1 ? 'Location permission was denied. Click LOCATION and allow it, or check Windows location settings.'
        : error.code === 3 ? 'Location lookup timed out. Check that Windows Location services are on.'
          : 'Windows or the browser could not determine your location. Check Location services or set your weather city.'
      finish(new Error(message))
    }, { enableHighAccuracy: true, maximumAge: 0, timeout: 15000 })
  })
}

export async function fetchWeather(location, signal, fetcher = fetch) {
  const response = await fetcher('http://127.0.0.1:8000/api/weather', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(location), signal,
  })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Live weather data is unavailable.')
  if (!Number.isFinite(data.current?.temperature) || !Array.isArray(data.daily)) throw new Error('Weather provider returned incomplete data.')
  return data
}

export function weatherDate(value) {
  const date = new Date(`${value}T12:00:00Z`)
  return Number.isNaN(date.valueOf()) ? value : new Intl.DateTimeFormat('en-IN', { weekday: 'short', day: 'numeric', month: 'short', timeZone: 'UTC' }).format(date)
}

function numberText(value, units) { return Number.isFinite(value) ? `${value} ${units}` : 'unavailable' }

export function formatWeather(data, command, savedCityFallback = false) {
  const { current, daily, location } = data
  const prefix = savedCityFallback ? `Device location is unavailable, so I am using your saved city, ${location}. ` : ''
  const limit = command.days || 3
  const describeDay = (day, label) => `${label}: ${day.condition}, low ${numberText(day.low, 'degrees')}, high ${numberText(day.high, 'degrees Celsius')}, ${numberText(day.rainChance, 'percent maximum chance of precipitation')}.`
  const precision = data.locationType === 'device' && Number.isFinite(data.accuracy) && data.accuracy > 10000 ? ' Your device location is approximate.' : ''
  const source = ` Source: ${data.source || 'Open-Meteo'}.${precision}`
  if (command.period === 'tomorrow') return daily[1] ? `${prefix}Tomorrow's forecast for ${location}, sir. ${describeDay(daily[1], weatherDate(daily[1].date))}${source}` : `${prefix}Tomorrow's forecast is unavailable, sir.`
  if (command.period === 'forecast') {
    const days = daily.slice(0, limit)
    if (!days.length) return `${prefix}The forecast for ${location} is unavailable, sir.`
    return `${prefix}Here is the ${days.length}-day forecast for ${location}, sir. ${days.map((day) => describeDay(day, weatherDate(day.date))).join(' ')}${source}`
  }
  const observation = `In ${location}, at ${current.time?.replace('T', ' ') || 'the latest available update'} local time, it is ${numberText(current.temperature, 'degrees Celsius')} with ${current.condition}, sir. It feels like ${numberText(current.feelsLike, 'degrees Celsius')}. Humidity is ${numberText(current.humidity, 'percent')}, and wind speed is ${numberText(current.wind, 'kilometres per hour')}.`
  const today = daily[0] ? ` ${describeDay(daily[0], "Today's forecast")}` : ''
  return `${prefix}${observation}${today}${source}`
}
