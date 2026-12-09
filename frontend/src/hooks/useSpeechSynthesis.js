import { useCallback, useEffect, useRef } from 'react'
import { speakDesktop } from '../services/desktopService'

function playAudio(blob, signal) {
  return new Promise((resolve, reject) => {
    if (signal.aborted) return resolve(false)

    const url = URL.createObjectURL(blob)
    const audio = new Audio(url)
    let settled = false

    function finish(error, completed = false) {
      if (settled) return
      settled = true
      signal.removeEventListener('abort', cancel)
      audio.removeEventListener('ended', ended)
      audio.removeEventListener('error', failed)
      audio.pause()
      audio.removeAttribute('src')
      audio.load()
      URL.revokeObjectURL(url)
      if (error) reject(error)
      else resolve(completed)
    }

    const cancel = () => finish(null)
    const ended = () => finish(null, true)
    const failed = () => finish(new Error('Local voice playback failed'))

    signal.addEventListener('abort', cancel, { once: true })
    audio.addEventListener('ended', ended, { once: true })
    audio.addEventListener('error', failed, { once: true })

    try {
      Promise.resolve(audio.play()).catch((error) => finish(error))
    } catch (error) {
      finish(error)
    }
  })
}

function browserFallback(text, signal, localOnly = false) {
  return new Promise((resolve) => {
    if (signal.aborted || !window.speechSynthesis || !window.SpeechSynthesisUtterance) {
      return resolve(false)
    }

    const availableVoices = window.speechSynthesis.getVoices()
    const voices = localOnly ? availableVoices.filter((voice) => voice.localService) : availableVoices
    const selectedVoice = voices.find((voice) => voice.lang === 'en-GB')
      ?? (localOnly ? voices.find((voice) => voice.lang.startsWith('en')) ?? voices[0] : undefined)
    if (localOnly && !selectedVoice) return resolve(false)

    const utterance = new window.SpeechSynthesisUtterance(text)
    utterance.lang = 'en-GB'
    utterance.rate = 0.95
    utterance.pitch = 0.9
    utterance.volume = 1

    if (selectedVoice) utterance.voice = selectedVoice

    let settled = false
    function finish(completed) {
      if (settled) return
      settled = true
      utterance.onend = null
      utterance.onerror = null
      signal.removeEventListener('abort', cancel)
      resolve(completed)
    }

    function cancel() {
      finish(false)
      window.speechSynthesis.cancel()
    }

    utterance.onend = () => finish(true)
    utterance.onerror = () => finish(false)
    signal.addEventListener('abort', cancel, { once: true })

    try {
      window.speechSynthesis.speak(utterance)
    } catch {
      finish(false)
    }
  })
}

export default function useSpeechSynthesis(nativePlayback = false) {
  const controllerRef = useRef(null)
  const outputLevelRef = useRef(0)

  const stop = useCallback(() => {
    const controller = controllerRef.current
    controllerRef.current = null
    outputLevelRef.current = 0
    controller?.abort()
  }, [])

  const speakWithFallback = useCallback(async (text, localOnly) => {
    stop()
    if (!text?.trim()) return false

    const controller = new AbortController()
    const { signal } = controller
    controllerRef.current = controller

    try {
      if (nativePlayback) {
        const result = await speakDesktop(text, localOnly, signal, (level) => {
          if (controllerRef.current === controller) outputLevelRef.current = level
        })
        if (result.status === 'fallback') return await browserFallback(text, signal, localOnly)
        return result.status === 'complete'
      }
      const response = await fetch('http://127.0.0.1:8000/api/speak', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text }),
        signal,
      })

      if (!response.ok) throw new Error(`Local voice error: ${response.status}`)
      const blob = await response.blob()
      return await playAudio(blob, signal)
    } catch (error) {
      if (signal.aborted) return false
      console.warn('Piper unavailable. Using browser voice:', error)
      return await browserFallback(text, signal, localOnly)
    } finally {
      if (controllerRef.current === controller) { controllerRef.current = null; outputLevelRef.current = 0 }
    }
  }, [stop, nativePlayback])

  const speak = useCallback((text) => speakWithFallback(text, false), [speakWithFallback])
  const speakLocal = useCallback((text) => speakWithFallback(text, true), [speakWithFallback])

  useEffect(() => () => stop(), [stop])

  return { speak, speakLocal, stop, outputLevelRef }
}
