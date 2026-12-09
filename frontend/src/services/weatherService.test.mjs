import assert from 'node:assert/strict'
import test from 'node:test'
import { fetchWeather, formatWeather, getDeviceLocation, getLocationPreference, setLocationPreference } from './weatherService.js'
import { parseSmartCommand } from './smartService.js'

const fixture = { location: 'Mumbai, India', locationType: 'city', source: 'Open-Meteo', timezone: 'Asia/Kolkata', current: {time:'2026-11-21T01:15', temperature:23.5, feelsLike:23.7, humidity:74, wind:5.8, condition:'partly cloudy'}, daily:[{date:'2026-11-21', condition:'partly cloudy', high:30.3, low:21.1, rainChance:5},{date:'2026-11-22', condition:'light rain', high:29.4, low:20.5, rainChance:85}] }

test('weather commands understand forecast, device location, and named cities', () => {
  assert.deepEqual(parseSmartCommand('What is the weather forecast in Mumbai tomorrow?'), { type:'weather', city:'Mumbai', period:'tomorrow' })
  assert.deepEqual(parseSmartCommand('Weather in Delhi for next five days'), {type:'weather',city:'Delhi',period:'forecast',days:5})
  assert.deepEqual(parseSmartCommand('How is the weather outside?'), {type:'weather',city:null})
  assert.deepEqual(parseSmartCommand('Will it rain in Pune tomorrow?'), {type:'weather',city:'Pune',period:'tomorrow'})
  assert.deepEqual(parseSmartCommand('Allow my location permission'), {type:'weather_location',enable:true})
  assert.equal(parseSmartCommand('What causes weather?'), null)
})

test('location is obtained only when requested and denial is not bypassed', async () => {
  const calls = []
  const geolocation = { getCurrentPosition: (success, _err, options) => { calls.push(options); success({coords:{latitude:19.123456,longitude:72.987654,accuracy:23}}) } }
  const location = await getDeviceLocation(undefined, geolocation)
  assert.deepEqual(location, {latitude:19.123,longitude:72.988,accuracy:23})
  assert.equal(calls[0].maximumAge, 0)
  await assert.rejects(() => getDeviceLocation(undefined, {getCurrentPosition: (_ok, fail) => fail({code:1})}), /permission was denied/)
  const store = new Map()
  const storage = {getItem: (k) => store.get(k), setItem: (k,v) => store.set(k,v)}
  assert.equal(getLocationPreference(storage), 'ask')
  setLocationPreference('enabled', storage)
  assert.equal(getLocationPreference(storage), 'enabled')
  assert.deepEqual([...store.values()], ['enabled'])
})

test('weather uses local endpoint and presents actual current and next-day values', async () => {
  const result = await fetchWeather({city:'Mumbai'}, undefined, async (url, options) => {
    assert.equal(url, 'http://127.0.0.1:8000/api/weather')
    assert.deepEqual(JSON.parse(options.body), {city:'Mumbai'})
    return {ok:true,json:async()=>fixture}
  })
  assert.match(formatWeather(result, {}), /23\.5 degrees Celsius/)
  assert.match(formatWeather(result, {period:'tomorrow'}), /85 percent maximum chance of precipitation/)
  assert.match(formatWeather(result, {}, true), /using your saved city/)
})
