import { askJarvis, rememberExchange } from './services/geminiService'
import { handleMemoryCommand } from './services/memoryService'
import { getWeatherCity, guardChatReply, openTarget, parseSmartCommand, setWeatherCity } from './services/smartService'
import { fetchWeather, formatWeather, getDeviceLocation, getLocationPreference, setLocationPreference, weatherDate } from './services/weatherService'
import { createReminder, formatDueDate, loadReminders, markAlert, MAX_REMINDERS, nextDueReminder, reminderAnnouncement, saveReminders, sortedReminders } from './services/reminderService'
import { closePhoneReminder, createPhoneReminder, fetchPhoneReminders, mergePhoneReminders, phoneDeliveryText, setPhonePaused } from './services/phoneService'
import { claimDesktopWake, expectsReply, extractWakeCommand, getDesktopStatus, isStandbyPhrase, releaseDesktopActivity, reportDesktopActivity, resumeDesktopActivity } from './services/desktopService'
import { useCallback, useEffect, useRef, useState } from 'react'
import { AnimatePresence, LazyMotion, MotionConfig, domAnimation, m, useAnimationFrame, useMotionValue, useReducedMotion, useSpring } from 'framer-motion'
import useSpeechSynthesis from './hooks/useSpeechSynthesis'
import JarvisOrb from './components/JarvisOrb'
import useVoiceRecognition from './hooks/useVoiceRecognition'
import './App.css'

const checkInQuestions = [
  'Are you there, sir?',
  'Still with me, sir?',
  'Is there anything else I can assist you with, sir?',
  'Shall we continue, sir?',
  'Awaiting your instructions, sir. Are you still there?',
  'Do you require anything further, sir?',
]

function SignalMeter({ levelRef }) {
  const input = useMotionValue(.12)
  const scaleY = useSpring(input, { stiffness: 185, damping: 24 })
  useAnimationFrame(() => input.set(.12 + .88 * Math.max(0, Math.min(1, levelRef.current || 0))))
  return <div className="hud-meter" aria-hidden="true">
    <m.div className="hud-meter-wave" style={{ scaleY }}>
      {[3, 6, 4, 9, 12, 7, 10, 5, 8, 3, 5, 2].map((height, index) => <i key={index} style={{ height: height * 2 }} />)}
    </m.div>
  </div>
}

function LiveWords({ text }) {
  return text.split(/(\s+)/).map((word, index) => /\S/.test(word)
    ? <m.span className="live-word" key={`${index}:${word}`} initial={{ opacity: .35, y: 3 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: .2 }}>{word}</m.span>
    : word)
}

function CursorLight({ surfaceRef }) {
  const reducedMotion = useReducedMotion()
  const px = useMotionValue(0)
  const py = useMotionValue(0)
  const visible = useMotionValue(0)
  const x = useSpring(px, { stiffness: 150, damping: 26, mass: .9 })
  const y = useSpring(py, { stiffness: 150, damping: 26, mass: .9 })
  const opacity = useSpring(visible, { stiffness: 100, damping: 23 })

  useEffect(() => {
    const surface = surfaceRef.current
    if (!surface || reducedMotion) return
    const move = (event) => {
      if (event.pointerType === 'touch') return
      px.set(event.clientX - 200)
      py.set(event.clientY - 200)
      visible.set(1)
    }
    const leave = () => visible.set(0)
    surface.addEventListener('pointermove', move, { passive: true })
    surface.addEventListener('pointerleave', leave)
    window.addEventListener('blur', leave)
    return () => {
      surface.removeEventListener('pointermove', move)
      surface.removeEventListener('pointerleave', leave)
      window.removeEventListener('blur', leave)
      leave()
    }
  }, [surfaceRef, px, py, visible, reducedMotion])

  if (reducedMotion) return null
  return <m.div className="hud-cursor-light" style={{ x, y, opacity }} aria-hidden="true" />
}

function App() {
  const hudSurfaceRef = useRef(null)
  const [backendStatus, setBackendStatus] = useState('CHECKING')
  const [response, setResponse] = useState('')
  const [isThinking, setIsThinking] = useState(false)
  const [isSpeaking, setIsSpeaking] = useState(false)
  const [conversationActive, setConversationActive] = useState(false)
  const [reminders, setReminders] = useState(() => loadReminders())
  const [clockNow, setClockNow] = useState(() => Date.now())
  const [reminderError, setReminderError] = useState('')
  const [phoneStatus, setPhoneStatus] = useState(null)
  const [phoneMode, setPhoneMode] = useState(false)
  const [phonePanelOpen, setPhonePanelOpen] = useState(false)
  const [phoneBusy, setPhoneBusy] = useState(false)
  const [desktopStatus, setDesktopStatus] = useState(null)
  const [locationStatus, setLocationStatus] = useState(() => getLocationPreference() === 'enabled' ? 'ON' : 'OFF')
  const [locationNotice, setLocationNotice] = useState('')
  const [weatherData, setWeatherData] = useState(null)
  const [typedMessage, setTypedMessage] = useState('')
  const [inputKind, setInputKind] = useState('voice')
  const [fullscreen, setFullscreen] = useState(false)
  const sessionRef = useRef(null)
  const nextCheckInRef = useRef(0)
  const remindersRef = useRef(reminders)
  const alertRef = useRef(null)
  const phoneModeRef = useRef(false)
  const phoneStatusRef = useRef(null)
  const phoneVersionRef = useRef(0)
  const phoneMutationsRef = useRef(0)
  const startConversationRef = useRef(null)
  const replyTextRef = useRef(null)
  const typedHistoryRef = useRef([])
  const typedWeatherRef = useRef(null)
  const desktopView = new URLSearchParams(window.location.search).get('desktop') === '1'

  const { isListening, isPreparing, transcript, setTranscript, error, setError, startListening, stopListening, inputLevelRef } = useVoiceRecognition(desktopView || !!desktopStatus?.running)
  const { speak, speakLocal, stop, outputLevelRef } = useSpeechSynthesis(desktopView || !!desktopStatus?.running)
  const orbMode = isListening ? 'listening' : isThinking ? 'thinking' : isSpeaking ? 'speaking' : 'idle'
  const hudStatus = isPreparing ? 'Opening microphone' : isListening ? 'Listening' : isThinking ? 'Processing' : isSpeaking ? 'Speaking' : conversationActive ? 'Conversation active' : 'Standby'

  useEffect(() => {
    const update = () => setFullscreen(Boolean(document.fullscreenElement))
    document.addEventListener('fullscreenchange', update)
    return () => document.removeEventListener('fullscreenchange', update)
  }, [])

  const toggleFullscreen = async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen()
      else await document.documentElement.requestFullscreen()
    } catch { /* Keep the interface usable in browsers that deny fullscreen. */ }
  }

  useEffect(() => { if (replyTextRef.current) replyTextRef.current.scrollTop = 0 }, [response])

  useEffect(() => {
    if (desktopView) document.title = 'JARVIS Desktop Assistant'
  }, [desktopView])

  useEffect(() => {
    const pageClosing = () => {
      sessionRef.current?.abort()
      sessionRef.current = null
      alertRef.current = null
      stopListening()
      stop()
      releaseDesktopActivity()
      setConversationActive(false)
      setIsSpeaking(false)
      setIsThinking(false)
    }
    window.addEventListener('pagehide', pageClosing)
    window.addEventListener('pageshow', resumeDesktopActivity)
    return () => {
      window.removeEventListener('pagehide', pageClosing)
      window.removeEventListener('pageshow', resumeDesktopActivity)
    }
  }, [stopListening, stop])

  // Heartbeat prevents the local standby listener from competing with browser recognition or speech.
  useEffect(() => {
    const busy = conversationActive || isListening || isThinking || isSpeaking
    const post = () => void reportDesktopActivity(busy, AbortSignal.timeout(2000)).catch(() => {})
    post()
    const timer = window.setInterval(post, 2000)
    return () => window.clearInterval(timer)
  }, [conversationActive, isListening, isThinking, isSpeaking])

  useEffect(() => {
    const controller = new AbortController()
    let polling = false
    const poll = async () => {
      if (polling || controller.signal.aborted) return
      polling = true
      try {
        const data = await getDesktopStatus(controller.signal)
        if (controller.signal.aborted) return
        setDesktopStatus(data)
        if (desktopView && data.pendingWake && !sessionRef.current && !alertRef.current) {
          const result = await claimDesktopWake(data.pendingWake, controller.signal)
          if (!controller.signal.aborted && result.claimed && !sessionRef.current) void startConversationRef.current?.(true, result.transcript)
        }
      } catch {
        if (!controller.signal.aborted) setDesktopStatus(null)
      } finally { polling = false }
    }
    const first = window.setTimeout(poll, 0)
    const timer = window.setInterval(poll, desktopView ? 400 : 1000)
    return () => { controller.abort(); window.clearTimeout(first); window.clearInterval(timer) }
  }, [desktopView])

  const commitReminders = useCallback((next, requireStorage = true) => {
    const saved = saveReminders(next)
    if (!saved && requireStorage) return false
    remindersRef.current = next
    setReminders(next)
    setClockNow(Date.now())
    return saved
  }, [])

  // Phone-backed tasks live on the backend; polling also picks up SMS/call acknowledgement and snoozes.
  useEffect(() => {
    const controller = new AbortController()
    let polling = false
    const sync = async () => {
      if (polling || phoneMutationsRef.current) return
      polling = true
      const version = phoneVersionRef.current
      try {
        const data = await fetchPhoneReminders(controller.signal)
        if (controller.signal.aborted || version !== phoneVersionRef.current) return
        phoneStatusRef.current = data
        setPhoneStatus(data)
        if (!data.ready || data.paused) {
          phoneModeRef.current = false
          setPhoneMode(false)
        }
        const next = mergePhoneReminders(remindersRef.current, data.reminders)
        if (JSON.stringify(next) !== JSON.stringify(remindersRef.current)) commitReminders(next, false)
      } catch {
        if (!controller.signal.aborted && version === phoneVersionRef.current) {
          phoneStatusRef.current = null
          setPhoneStatus(null)
        }
      } finally { polling = false }
    }
    const first = window.setTimeout(sync, 0)
    const timer = window.setInterval(sync, 5000)
    return () => { controller.abort(); window.clearTimeout(first); window.clearInterval(timer) }
  }, [commitReminders])

  const phoneMutation = async (operation) => {
    phoneMutationsRef.current += 1
    phoneVersionRef.current += 1
    setPhoneBusy(true)
    try { return await operation() }
    finally {
      phoneMutationsRef.current -= 1
      phoneVersionRef.current += 1
      setPhoneBusy(phoneMutationsRef.current > 0)
    }
  }

  const changePhonePause = async () => {
    const paused = !phoneStatusRef.current?.paused
    if (!paused && !window.confirm('Resume phone escalation for existing pending phone reminders? Due tasks may trigger an SMS or call.')) return
    try {
      await phoneMutation(() => setPhonePaused(paused))
      phoneStatusRef.current = { ...phoneStatusRef.current, paused }
      setPhoneStatus(phoneStatusRef.current)
      if (paused) { phoneModeRef.current = false; setPhoneMode(false) }
      setReminderError('')
    } catch { setReminderError('Could not change phone alert status. Please check the backend.') }
  }

  const announceDueReminder = useCallback(async () => {
    if (alertRef.current) return false
    const item = nextDueReminder(remindersRef.current)
    if (!item) return false
    const alert = { id: item.id }
    alertRef.current = alert
    // Mark before speaking so the same alert cannot repeatedly fire during playback.
    commitReminders(markAlert(remindersRef.current, item.id), false)
    const text = reminderAnnouncement(item)
    setResponse(text)
    setIsSpeaking(true)
    try {
      const spoken = await speakLocal(text)
      if (alertRef.current === alert && !spoken) await speak('A scheduled reminder is due, sir. Please check your screen.')
    } catch {
      // The due reminder remains visible even if sound is unavailable.
    } finally {
      if (alertRef.current === alert) {
        alertRef.current = null
        setIsSpeaking(false)
      }
    }
    return true
  }, [commitReminders, speak, speakLocal])

  useEffect(() => {
    const timer = window.setInterval(() => {
      if (remindersRef.current.length) setClockNow(Date.now())
      if (!sessionRef.current) void announceDueReminder()
    }, 1000)
    return () => window.clearInterval(timer)
  }, [announceDueReminder])

  const removeReminder = async (id) => {
    const item = remindersRef.current.find((entry) => entry.id === id)
    if (!item) return true
    if (item.phoneBacked) {
      try {
        await phoneMutation(() => closePhoneReminder(id, item.dueAt <= Date.now()))
      } catch {
        setReminderError('Could not stop the server reminder. Phone escalation may still be active; please retry.')
        return false
      }
    }
    const saved = commitReminders(remindersRef.current.filter((entry) => entry.id !== id), !item.phoneBacked)
    const closed = saved || item.phoneBacked
    setReminderError(closed ? '' : 'Could not update saved reminders.')
    if (closed && alertRef.current?.id === id) {
      alertRef.current = null
      stop()
      setIsSpeaking(false)
    }
    return closed
  }

  const requestWeatherLocation = async (signal) => {
    setLocationStatus('LOCATING')
    try {
      const location = await getDeviceLocation(signal)
      if (signal?.aborted) return null
      setLocationPreference('enabled')
      setLocationStatus('ON')
      setLocationNotice('Location enabled for requested weather only. Click LOCATION ON to turn this off.')
      return location
    } catch (err) {
      if (!signal?.aborted) {
        setLocationStatus('UNAVAILABLE')
        setLocationNotice(err.message)
      } else setLocationStatus(getLocationPreference() === 'enabled' ? 'ON' : 'OFF')
      throw err
    }
  }

  const disableWeatherLocation = () => {
    setLocationPreference('disabled')
    setLocationStatus('OFF')
    setLocationNotice('Device location disabled. JARVIS can still look up named cities.')
  }

  const toggleWeatherLocation = async () => {
    if (locationStatus === 'ON') { disableWeatherLocation(); return }
    try { await requestWeatherLocation() } catch { /* Location panel displays the reason. */ }
  }

  const executeSmartCommand = async (command, signal) => {
    const answer = (reply, privateReply = false) => ({ reply, privateReply })
    switch (command.type) {
      case 'help': return { ...answer(command.reply), awaitReply: expectsReply(command.reply) || /^(?:please give me a time|tell me a time)/i.test(command.reply) }
      case 'time': return answer(`It is ${new Intl.DateTimeFormat(undefined, { timeStyle: 'short' }).format(new Date())}, sir.`)
      case 'date': return answer(`Today is ${new Intl.DateTimeFormat(undefined, { dateStyle: 'full' }).format(new Date())}, sir.`)
      case 'open': {
        try {
          await openTarget(command, signal)
          return answer(command.action === 'open_app' ? `I've opened ${command.target}, sir.` : `I've opened ${new URL(command.target).hostname.replace(/^www\./, '')}, sir.`)
        } catch (err) {
          return answer(`I could not open that, sir. ${err.message}`)
        }
      }
      case 'set_city': {
        try {
          const result = await fetchWeather({ city: command.city }, signal)
          if (!setWeatherCity(command.city)) return answer('I could not save that weather city, sir. Please try a city name.')
          setWeatherData(result)
          return answer(`${result.location} is now your saved weather city, sir. I will use it as a fallback when device location is unavailable.`, true)
        } catch (err) { return { ...answer(`I could not save that city, sir. ${err.message} Which city and country should I use?`), awaitReply: true, weatherFollowup: { type: 'set_city' } } }
      }
      case 'weather_location': {
        if (!command.enable) { disableWeatherLocation(); return answer('Device location is disabled, sir. I can still look up named cities.') }
        try {
          await requestWeatherLocation(signal)
          return answer('Location permission is enabled, sir. I will use it only when you ask about local weather.')
        } catch (err) { return answer(`I could not obtain your location, sir. ${err.message}`) }
      }
      case 'weather': {
        setWeatherData(null)
        let target = command.city ? { city: command.city } : null
        let savedCityFallback = false
        if (!target && getLocationPreference() !== 'disabled') {
          try { target = await requestWeatherLocation(signal) } catch { /* Fall back to an explicitly saved city only. */ }
        }
        if (signal?.aborted) return answer('Weather request cancelled, sir.')
        if (!target) {
          const saved = getWeatherCity()
          if (saved) { target = { city: saved }; savedCityFallback = true }
          else return { ...answer('I need a location to get accurate weather, sir. Click LOCATION and allow access, or tell me a city. Which city should I use?'), awaitReply: true, weatherFollowup: command }
        }
        try {
          const result = await fetchWeather(target, signal)
          if (signal?.aborted) return answer('Weather request cancelled, sir.')
          setWeatherData(result)
          return answer(formatWeather(result, command, savedCityFallback), true)
        } catch (err) {
          if (/city not found/i.test(err.message)) return { ...answer(`I could not find that city, sir. ${err.message} What is the city and country?`), awaitReply: true, weatherFollowup: command }
          return answer(`I cannot retrieve live weather right now, sir. ${err.message}`)
        }
      }
      case 'schedule': {
        if (remindersRef.current.length >= MAX_REMINDERS) return answer('My reminder list is full, sir. Please acknowledge or cancel an existing reminder.')
        const item = createReminder(command)
        if (item.kind === 'reminder' && phoneModeRef.current) {
          if (!phoneStatusRef.current?.ready || phoneStatusRef.current?.paused) return answer('Phone escalation is not available, sir. Please check the phone setup or turn it off for a local-only reminder.')
          try {
            const result = await phoneMutation(() => createPhoneReminder(item))
            commitReminders([...remindersRef.current.filter((entry) => entry.id !== result.id), { ...result, attempts: 0, lastAlertAt: null }], false)
            const escalation = phoneStatusRef.current?.mode === 'voice_only'
              ? 'If it remains unacknowledged, I will request one phone call five minutes after it is due.'
              : phoneStatusRef.current?.mode === 'trial_sms_then_voice'
                ? 'If unacknowledged, I will request a preset trial SMS after two minutes and a personalised call five minutes later.'
                : 'If unacknowledged, I will request an SMS after two minutes and a call five minutes later.'
            return answer(`Your task is scheduled for ${formatDueDate(result.dueAt)}, sir. ${escalation}`, true)
          } catch {
            return answer('I could not confirm the phone reminder, sir. Check the scheduled tasks panel before retrying.')
          }
        }
        if (!commitReminders([...remindersRef.current, item])) return answer('I could not save that schedule, sir. Browser storage may be unavailable.')
        return answer(`Your ${item.kind} is set for ${formatDueDate(item.dueAt)}, sir. Keep JARVIS open for audible alerts.`, true)
      }
      case 'list_reminders': {
        const list = sortedReminders(remindersRef.current)
        if (!list.length) return answer('You have no active alarms or reminders, sir.')
        return answer(`You have ${list.length} scheduled ${list.length === 1 ? 'item' : 'items'}, sir. ${list.map((item) => `${item.task}, ${formatDueDate(item.dueAt)}${item.dueAt <= Date.now() ? ', awaiting acknowledgement' : ''}`).join('. ')}.`, true)
      }
      case 'acknowledge':
      case 'cancel_one': {
        const candidates = command.type === 'acknowledge'
          ? remindersRef.current.filter((item) => item.dueAt <= Date.now())
          : remindersRef.current
        if (!candidates.length) return answer('There is no matching reminder to remove, sir.')
        if (candidates.length > 1) return answer('There are several reminders, sir. Please choose the specific one on your screen.')
        if (!await removeReminder(candidates[0].id)) return answer('I could not update that reminder, sir.')
        return answer(command.type === 'acknowledge' ? 'Reminder acknowledged, sir.' : 'Scheduled reminder cancelled, sir.')
      }
      default: return null
    }
  }

  // Check backend connection.
  useEffect(() => {
    const controller = new AbortController()
    const check = () => fetch('http://127.0.0.1:8000/api/status', { signal: controller.signal })
      .then((res) => {
        if (!res.ok) throw new Error('Backend unavailable')
        return res.json()
      })
      .then((data) => {
        if (!controller.signal.aborted) {
          setBackendStatus(data.backend === 'connected' ? 'CONNECTED' : 'OFFLINE')
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) setBackendStatus('OFFLINE')
      })
    void check()
    const timer = window.setInterval(check, 10000)
    return () => { controller.abort(); window.clearInterval(timer) }
  }, [])

  useEffect(() => () => {
    sessionRef.current?.abort()
    sessionRef.current = null
    alertRef.current = null
    stop()
  }, [stop])

  const endConversation = (release = true) => {
    const session = sessionRef.current
    sessionRef.current = null
    session?.abort()
    alertRef.current = null
    stopListening()
    stop()
    setConversationActive(false)
    setIsThinking(false)
    setIsSpeaking(false)
    if (release) void reportDesktopActivity(false, AbortSignal.timeout(1500)).catch(() => {})
  }

  const startConversation = async (woke = false, wakeTranscript = '', typed = '') => {
    if (sessionRef.current) return
    if (alertRef.current) {
      alertRef.current = null
      stop()
      setIsSpeaking(false)
    }

    const session = new AbortController()
    sessionRef.current = session
    const isCurrent = () => sessionRef.current === session && !session.signal.aborted
    let checkedIn = false
    let waitingForWeatherCity = typed ? typedWeatherRef.current : null
    const initialCommand = typed || (woke ? extractWakeCommand(wakeTranscript) : '')
    let pendingTurn = initialCommand ? { status: 'complete', text: initialCommand } : null
    // Each conversation has its own short-term memory, discarded when it ends.
    let history = typed ? typedHistoryRef.current : []

    setConversationActive(true)
    setResponse('')
    setInputKind(typed ? 'text' : 'voice')
    setError('')
    if (typed) { setTranscript(typed); setIsThinking(true) }

    try {
      // Claim the microphone before the first speech turn; manual mode still works if controller is absent.
      await reportDesktopActivity(true, AbortSignal.timeout(1500)).catch(() => {})
      if (!isCurrent()) return
      if (woke && !pendingTurn) {
        const greeting = 'Yes, sir?'
        setResponse(greeting)
        setIsSpeaking(true)
        try {
          const spoken = await speakLocal(greeting)
          if (isCurrent() && !spoken) await speak(greeting)
        }
        catch { /* The visual greeting remains if browser audio is blocked. */ }
        finally { if (isCurrent()) setIsSpeaking(false) }
      }
      while (isCurrent()) {
        await announceDueReminder()
        if (!isCurrent()) return
        // Start the next turn only when the previous reply is finished.
        const turn = pendingTurn ?? await startListening()
        if (pendingTurn) setTranscript(typed || wakeTranscript || pendingTurn.text)
        pendingTurn = null
        if (!isCurrent()) return
        if (turn.status === 'error' || turn.status === 'cancelled') break

        if (turn.status === 'empty') {
          if (await announceDueReminder()) {
            checkedIn = false
            continue
          }
          if (!isCurrent()) return
          // One check-in per stretch of silence, followed by one last chance to respond.
          if (checkedIn) break
          checkedIn = true
          const question = checkInQuestions[nextCheckInRef.current]
          nextCheckInRef.current = (nextCheckInRef.current + 1) % checkInQuestions.length
          setResponse(question)
          setIsSpeaking(true)
          try {
            await speak(question)
          } catch (err) {
            if (isCurrent()) console.warn('JARVIS check-in voice error:', err)
          } finally {
            if (isCurrent()) setIsSpeaking(false)
          }
          continue
        }

        // A real response starts a fresh conversation turn and resets the silence limit.
        checkedIn = false
        if (isStandbyPhrase(turn.text)) {
          const farewell = 'Standing by, sir.'
          setResponse(farewell)
          setIsSpeaking(true)
          try { await speak(farewell) } catch { /* Standby still resumes. */ }
          break
        }
        setIsThinking(true)
        setResponse('')

        try {
          const memoryCommand = handleMemoryCommand(turn.text)
          let smartCommand = memoryCommand ? null : parseSmartCommand(turn.text)
          if (!memoryCommand && !smartCommand && waitingForWeatherCity && /^[\p{L}\p{N} .,'’()-]{2,100}$/u.test(turn.text.trim())) {
            smartCommand = { ...waitingForWeatherCity, city: turn.text.trim().replace(/[.!?]+$/, '') }
          }
          waitingForWeatherCity = null
          const handled = memoryCommand ?? (smartCommand ? await executeSmartCommand(smartCommand, session.signal) : null)
          if (handled?.weatherFollowup) waitingForWeatherCity = handled.weatherFollowup
          const reply = handled
            ? handled.reply
            : guardChatReply(await askJarvis(turn.text, session.signal, history))
          if (!isCurrent()) return

          // Forgetting also clears temporary history so the deleted fact is not resent.
          if (memoryCommand?.resetHistory) history = []
          else if (!handled) history = rememberExchange(history, turn.text, reply)
          if (typed) { typedHistoryRef.current = history; typedWeatherRef.current = waitingForWeatherCity }
          setResponse(reply)
          setIsThinking(false)
          setIsSpeaking(true)

          // Resolves at playback completion, not when audio starts.
          if (handled?.privateReply) {
            // Saved notes, task details and local weather are not sent to cloud text-to-speech.
            const spoken = await speakLocal(reply)
            if (isCurrent() && !spoken) await speak('I have displayed the details on your screen, sir.')
          } else {
            await speak(reply)
          }
          if (!isCurrent()) return
          if (typed || !(handled ? handled.awaitReply === true : expectsReply(reply))) break
        } catch (err) {
          if (!isCurrent()) return
          console.error('JARVIS AI Error:', err)
          setResponse('I am having trouble connecting to my AI brain. Please try again.')
          break
        } finally {
          if (isCurrent()) {
            setIsThinking(false)
            setIsSpeaking(false)
          }
        }
      }
    } finally {
      if (isCurrent()) endConversation()
    }
  }

  const handleMicrophone = () => {
    if (sessionRef.current) endConversation()
    else void startConversation()
  }

  const sendTypedMessage = (event) => {
    event.preventDefault()
    const message = typedMessage.trim()
    if (!message || isThinking || isSpeaking) return
    if (sessionRef.current) endConversation(false)
    setTypedMessage('')
    void startConversation(false, '', message)
  }

  useEffect(() => { startConversationRef.current = startConversation })

  return (
    <LazyMotion features={domAnimation}>
    <MotionConfig reducedMotion="user">
    <div ref={hudSurfaceRef} className="jarvis-app" data-mode={orbMode}>
      <CursorLight surfaceRef={hudSurfaceRef} />
      <header className="topbar">
        <div className="brand">J.A.R.V.I.S.</div>

        <div className="system-status">
          <span className="desktop-wake-status" title="Control wake standby from the JARVIS Windows tray icon">
            WAKE {desktopStatus?.running ? (desktopStatus.listening ? 'LISTENING' : desktopStatus.status === 'microphone_or_model_unavailable' ? 'MIC ERROR' : desktopStatus.enabled ? 'PAUSED' : 'OFF') : 'DESKTOP OFF'}
          </span>
          <button className="phone-status-button location-status-button" type="button" disabled={locationStatus === 'LOCATING'} onClick={() => void toggleWeatherLocation()} title="Enable or disable device location for requested weather">
            LOCATION {locationStatus}
          </button>
          <button className="phone-status-button" type="button" onClick={() => setPhonePanelOpen((open) => !open)} aria-expanded={phonePanelOpen}>
            PHONE {phoneStatus?.ready ? (phoneStatus.paused ? 'PAUSED' : 'READY') : phoneStatus?.enabled && phoneStatus?.autoTunnel ? 'CONNECTING' : 'SETUP'}
          </button>
          <span className="status-dot" data-connected={backendStatus === 'CONNECTED'} />
          BACKEND {backendStatus}
          {document.fullscreenEnabled && <button className="phone-status-button hud-fullscreen" type="button" onClick={() => void toggleFullscreen()} aria-pressed={fullscreen}>{fullscreen ? 'Exit full screen' : 'Full screen'} <span aria-hidden="true">⛶</span></button>}
        </div>
      </header>

      <main className="orb-section">
        <div className="orb-stage">
          <div className="hud-reticle" aria-hidden="true"><i /><i /><i /><i /></div>
          <div className="hud-stage-ring" aria-hidden="true" />
          <JarvisOrb mode={orbMode} inputLevelRef={inputLevelRef} outputLevelRef={outputLevelRef} />
          <div className="hud-rail hud-rail-input" data-active={isListening}>
            <span>VOICE INPUT</span>
            <strong>{isPreparing ? 'Connecting' : isListening ? 'Listening' : desktopStatus?.listening ? 'Wake standby' : 'Idle'}</strong>
            <SignalMeter levelRef={inputLevelRef} />
            {desktopStatus?.microphone && <small title={desktopStatus.microphone}>{desktopStatus.microphone}</small>}
          </div>
          <div className="hud-rail hud-rail-output" data-active={isSpeaking}>
            <span>VOICE OUTPUT</span>
            <strong>{isSpeaking ? 'Speaking' : 'Ready'}</strong>
            <SignalMeter levelRef={outputLevelRef} />
          </div>
        </div>

        <div className="interaction-panel">
          <div className="hud-identity">
          <h1>JARVIS</h1>
          <div className="hud-status" role="status">
            <i aria-hidden="true" />
            <AnimatePresence mode="wait" initial={false}>
              <m.span key={hudStatus} initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: .13 }}>{hudStatus}</m.span>
            </AnimatePresence>
          </div>
          </div>

          <m.button
            className="mic-button"
            type="button"
            onClick={handleMicrophone}
            aria-pressed={conversationActive}
            whileHover={{ scale: 1.025 }}
            whileTap={{ scale: .97 }}
          >
            <span aria-hidden="true" className="hud-mic-mark">{conversationActive ? '■' : '◉'}</span>
            {conversationActive ? 'End conversation' : 'Start conversation'}
          </m.button>

          <AnimatePresence initial={false}>
          {(transcript || isListening || isThinking || response || error) && (
          <m.div className={`conversation-feed${(transcript || isListening) && (isThinking || response) ? ' two-turns' : ''}`} aria-live={isListening ? 'off' : 'polite'} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: 4 }} transition={{ duration: .2 }}>
          {(transcript || isListening) && (
            <article className={`transcript user-turn${isListening ? ' caption-live' : ''}`}>
              <span>{inputKind === 'text' ? 'YOU TYPED' : isListening ? 'LIVE TRANSCRIPT' : 'YOU SAID'}</span>
              <p className="turn-copy" tabIndex={0}>
                {isListening ? <><LiveWords text={transcript} />{!transcript && <span className="caption-placeholder">Waiting for speech</span>}<i className="caption-caret" aria-hidden="true" /></> : transcript}
              </p>
            </article>
          )}

          {isThinking && (
            <article className="transcript jarvis-response assistant-turn">
              <span>JARVIS IS THINKING</span>
              <p className="turn-copy hud-processing"><i /><i /><i /><span className="visually-hidden">Processing your request</span></p>
            </article>
          )}

          {!isThinking && response && (
            <article className="transcript jarvis-response assistant-turn">
              <span>JARVIS RESPONDS</span>
              <p className="turn-copy" ref={replyTextRef} tabIndex={0}>{response}</p>
            </article>
          )}

          {error && (
            <p className="voice-error dialogue-error">{error}</p>
          )}
          </m.div>
          )}
          </AnimatePresence>

          <form className="message-composer" onSubmit={sendTypedMessage}>
            <input aria-label="Message JARVIS" placeholder="Type a message to JARVIS…" maxLength={2000} value={typedMessage} onChange={(event) => setTypedMessage(event.target.value)} autoComplete="off" />
            <m.button type="submit" disabled={!typedMessage.trim() || isThinking || isSpeaking} whileTap={{ scale: .95 }}>Send <span aria-hidden="true">↑</span></m.button>
          </form>

          <span className="hint">
            {isPreparing ? 'WAIT FOR MICROPHONE TO BE READY' : isListening
              ? 'SPEAK NOW'
              : isThinking
                ? ''
                : isSpeaking
                  ? 'WAIT FOR JARVIS TO FINISH'
                  : conversationActive
                    ? 'CONVERSATION ACTIVE'
                    : desktopStatus?.enabled ? 'SAY JARVIS TO SPEAK' : 'CLICK THE MICROPHONE TO SPEAK'}
          </span>
        </div>
      </main>

      {(weatherData || locationNotice) && (
        <aside className="weather-panel" aria-label="Live weather and forecast">
          <div className="reminder-panel-heading">WEATHER <button type="button" aria-label="Close weather panel" onClick={() => { setWeatherData(null); setLocationNotice('') }}>×</button></div>
          {locationNotice && <p className="weather-location-notice">{locationNotice}</p>}
          {weatherData && <>
            <h2>{weatherData.location}</h2>
            <div className="weather-current">{weatherData.current.temperature}°C <span>{weatherData.current.condition}</span></div>
            <p>Feels {weatherData.current.feelsLike ?? '—'}°C · Humidity {weatherData.current.humidity ?? '—'}% · Wind {weatherData.current.wind ?? '—'} km/h</p>
            <p className="weather-update">As of {weatherData.current.time.replace('T', ' ')} ({weatherData.timezone || 'local time'})</p>
            <div className="weather-forecast-heading">7-DAY FORECAST</div>
            {weatherData.daily.map((day) => <div className="weather-day" key={day.date}>
              <span>{weatherDate(day.date)}</span><span>{day.condition}</span><b>{day.low ?? '—'}° / {day.high ?? '—'}°</b><small>{day.rainChance ?? '—'}% max precip.</small>
            </div>)}
            <p className="weather-update">Source: {weatherData.source} · Model-based estimates</p>
          </>}
        </aside>
      )}

      {(reminders.length > 0 || phonePanelOpen) && (
        <aside className="reminder-panel" aria-label="Scheduled reminders">
          <div className="reminder-panel-heading">SCHEDULED TASKS <span>{reminders.length}</span></div>
          {phonePanelOpen && (
            <div className="phone-controls">
              <div className="phone-controls-title">PHONE ESCALATION</div>
              {!phoneStatus?.ready ? (
                <p>{phoneStatus?.enabled && phoneStatus?.autoTunnel ? 'Waiting for the automatic secure phone connection. No calls or messages are sent until it is ready.' : 'Not active. Configure the verified number, Twilio account and secure webhook using PHONE_REMINDERS.md.'}</p>
              ) : (
                <>
                  <label><input type="checkbox" checked={phoneMode} disabled={phoneStatus.paused || phoneBusy} onChange={(event) => { phoneModeRef.current = event.target.checked; setPhoneMode(event.target.checked) }} /> Phone escalation for new tasks</label>
                  <p>{phoneStatus.mode === 'voice_only' ? 'Voice-only mode: an unacknowledged task triggers one call to your configured number after 5 minutes. No SMS.' : phoneStatus.mode === 'trial_sms_then_voice' ? 'Trial SMS after 2 minutes, using a provider preset (no personal task text). A personalised call follows 5 minutes later if still unacknowledged, even if SMS fails. Acknowledge here or by phone.' : 'Overdue task text goes to your configured number via Twilio. SMS after 2 minutes; call 5 minutes later. Charges may apply.'}</p>
                  <button type="button" disabled={phoneBusy} onClick={() => void changePhonePause()}>{phoneStatus.paused ? 'RESUME PHONE ALERTS' : 'PAUSE ALL PHONE ALERTS'}</button>
                </>
              )}
            </div>
          )}
          {sortedReminders(reminders).map((item) => {
            const due = item.dueAt <= clockNow
            return (
              <div key={item.id} className={`reminder-item${due ? ' reminder-due' : ''}`}>
                <div className="reminder-badge">{due ? (item.attempts >= 2 ? 'OVERDUE' : 'DUE NOW') : item.kind.toUpperCase()}</div>
                <div className="reminder-task">{item.task}</div>
                <time dateTime={new Date(item.dueAt).toISOString()}>{formatDueDate(item.dueAt)}</time>
                {item.phoneBacked && <div className="phone-reminder-state">PHONE {item.phoneCode} · SMS: {phoneDeliveryText(item.smsState)} · Call: {phoneDeliveryText(item.callState)}</div>}
                <button type="button" disabled={item.phoneBacked && phoneBusy} onClick={() => void removeReminder(item.id)}>{due ? 'ACKNOWLEDGE' : 'CANCEL'}</button>
              </div>
            )
          })}
          {reminderError && <div className="reminder-error">{reminderError}</div>}
        </aside>
      )}

      <footer className="bottom-bar">
        <span>NEURAL INTERFACE / V5.0</span>

        <span>
          {isListening
            ? 'VOICE INPUT ACTIVE'
            : isThinking
              ? 'AI PROCESSING'
              : isSpeaking
                ? 'VOICE OUTPUT ACTIVE'
                : 'AWAITING INPUT'}
        </span>
      </footer>
    </div>
    </MotionConfig>
    </LazyMotion>
  )
}

export default App
