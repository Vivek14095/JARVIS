import { useState, useRef, useEffect, useCallback } from 'react'
import { listenOffline } from '../services/desktopService'

async function playBrowserCue() {
  const AudioContext = window.AudioContext || window.webkitAudioContext
  if (!AudioContext) return
  let context
  try {
    context = new AudioContext()
    if (context.state !== 'running') {
      await Promise.race([context.resume(), new Promise((resolve) => window.setTimeout(resolve, 70))])
    }
    if (context.state !== 'running') return
    const oscillator = context.createOscillator()
    const gain = context.createGain()
    const now = context.currentTime
    oscillator.frequency.setValueAtTime(450, now)
    oscillator.frequency.linearRampToValueAtTime(374, now + .19)
    gain.gain.setValueAtTime(0, now)
    gain.gain.linearRampToValueAtTime(.04, now + .03)
    gain.gain.linearRampToValueAtTime(0, now + .19)
    oscillator.connect(gain).connect(context.destination)
    oscillator.start(now)
    oscillator.stop(now + .19)
    await new Promise((resolve) => window.setTimeout(resolve, 205))
  } catch { /* Recognition remains available when autoplay is blocked. */ }
  finally { if (context) void context.close().catch(() => {}) }
}

export default function useVoiceRecognition(offline = false) {
  const [isListening, setIsListening] = useState(false)
  const [isPreparing, setIsPreparing] = useState(false)
  const [transcript, setTranscript] = useState('')
  const [error, setError] = useState('')
  const activeRef = useRef(null)
  const inputLevelRef = useRef(0)

  const startListening = useCallback(() => {
    if (activeRef.current) return activeRef.current.promise

    if (offline) {
      const controller = new AbortController()
      let resolveTurn
      const promise = new Promise((resolve) => { resolveTurn = resolve })
      const session = { promise, cancel(updateUI = true) {
        controller.abort()
        finish({ status: 'cancelled' }, updateUI)
      } }
      function finish(result, updateUI = true) {
        if (activeRef.current !== session) return
        activeRef.current = null
        inputLevelRef.current = 0
        if (updateUI) { setIsListening(false); setIsPreparing(false) }
        resolveTurn(result)
      }
      activeRef.current = session
      setTranscript('')
      setError('')
      setIsPreparing(true)
      const timeout = window.setTimeout(() => controller.abort('timeout'), 65000)
      inputLevelRef.current = 0
      void listenOffline(controller.signal, (partial) => {
        if (activeRef.current === session && !controller.signal.aborted) setTranscript(partial)
      }, (level) => {
        if (activeRef.current === session) inputLevelRef.current = level
      }, () => {
        if (activeRef.current === session && !controller.signal.aborted) { setIsPreparing(false); setIsListening(true) }
      }).then((result) => {
        if (activeRef.current !== session) return
        if (result.status === 'complete' && result.text) {
          setTranscript(result.text)
          finish({ status: 'complete', text: result.text })
        } else if (result.status === 'empty' || result.status === 'cancelled') {
          if (result.status === 'empty') setTranscript('')
          finish({ status: result.status })
        } else if (result.status === 'unclear') {
          setTranscript('')
          setError('JARVIS could not make out the full message. Try again or type it below.')
          finish({ status: 'error' })
        } else {
          setError(result.status === 'busy' ? 'Microphone is busy. Close other active JARVIS conversations and try again.' : result.status === 'mic_unavailable' ? 'JARVIS could not open the headset mic. Reconnect the headset or check whether another app is using it.' : 'JARVIS could not finish the voice turn. Try again or type your message below.')
          finish({ status: 'error' })
        }
      }).catch(() => {
        if (activeRef.current !== session) return
        setError('Offline voice connection unavailable. Check that JARVIS backend is running.')
        finish({ status: 'error' })
      }).finally(() => window.clearTimeout(timeout))
      return promise
    }

    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition
    if (!SpeechRecognition) {
      setError('Speech recognition is not supported in this browser.')
      return Promise.resolve({ status: 'error' })
    }

    const recognition = new SpeechRecognition()
    recognition.continuous = false
    recognition.interimResults = true
    recognition.lang = 'en-IN'

    let finalText = ''
    let recognitionError = ''
    let resolveTurn
    const promise = new Promise((resolve) => { resolveTurn = resolve })
    const session = { promise, cancel: () => cancel() }

    function finish(result, updateUI = true) {
      if (activeRef.current !== session) return
      activeRef.current = null
      recognition.onstart = null
      recognition.onresult = null
      recognition.onerror = null
      recognition.onend = null
      if (updateUI) { setIsListening(false); setIsPreparing(false) }
      resolveTurn(result)
    }

    function cancel(updateUI = true) {
      finish({ status: 'cancelled' }, updateUI)
      try { recognition.abort() } catch { /* Already stopped. */ }
    }

    session.cancel = cancel
    recognition.onresult = (event) => {
      if (activeRef.current !== session) return
      const results = Array.from(event.results)
      finalText = results.filter((result) => result.isFinal).map((result) => result[0].transcript).join(' ').trim()
      setTranscript(results.map((result) => result[0].transcript).join(' '))
    }
    recognition.onerror = (event) => {
      if (activeRef.current !== session) return
      recognitionError = event.error
      if (event.error !== 'no-speech' && event.error !== 'aborted') {
        setError(`Microphone error: ${event.error}`)
      }
    }
    recognition.onend = () => {
      if (activeRef.current !== session) return
      if (recognitionError === 'aborted') finish({ status: 'cancelled' })
      else if (recognitionError && recognitionError !== 'no-speech') finish({ status: 'error' })
      else if (finalText) finish({ status: 'complete', text: finalText })
      else finish({ status: 'empty' })
    }

    activeRef.current = session
    setTranscript('')
    setError('')
    setIsPreparing(true)
    recognition.onstart = () => {
      if (activeRef.current !== session) return
      setIsPreparing(false)
      setIsListening(true)
    }

    void playBrowserCue().then(() => {
      if (activeRef.current !== session) return
      try { recognition.start() }
      catch {
        setError('Could not start microphone.')
        finish({ status: 'error' })
      }
    })

    return promise
  }, [offline])

  const stopListening = useCallback(() => activeRef.current?.cancel(), [])

  useEffect(() => () => activeRef.current?.cancel(false), [])

  return { isListening, isPreparing, transcript, error, setError, startListening, stopListening, setTranscript, inputLevelRef }
}
