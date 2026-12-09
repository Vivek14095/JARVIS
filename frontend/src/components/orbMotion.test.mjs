import assert from 'node:assert/strict'
import test from 'node:test'
import { advanceAudioMotion } from './orbMotion.js'

test('speech samples advance wave phase continuously rather than jumping per syllable', () => {
  const m = { level: 0, energy: 0, envelope: 0, phase: 2500 }
  const dt = 1 / 60
  for (let frame = 0; frame < 900; frame++) {
    const before = m.phase
    const previousEnergy = m.energy
    const sample = frame % 12 < 6 ? 1 : 0
    advanceAudioMotion(m, sample, dt)
    assert.ok(m.phase > before)
    assert.ok(m.phase - before < .138)
    assert.ok(Math.abs(m.energy - previousEnergy) < .16)
    assert.ok(m.level >= 0 && m.level <= 1)
  }
})

test('speech develops gradually and smoothly returns to idle after silence', () => {
  const m = { level: 0, energy: 0, envelope: 0, phase: 0 }
  for (let i = 0; i < 30; i++) advanceAudioMotion(m, .85, 1 / 60)
  assert.ok(m.level > .5)
  assert.ok(m.energy > .3 && m.energy < .85)
  for (let i = 0; i < 180; i++) advanceAudioMotion(m, 0, 1 / 60)
  assert.ok(m.energy < .03)
  assert.ok(m.level < .01)
})

test('audible input accelerates the currents promptly without an angular jump', () => {
  const m = { level: 0, energy: 0, envelope: 0, phase: 0 }
  const dt = 1 / 60
  for (let i = 0; i < 12; i++) advanceAudioMotion(m, 1, dt)
  assert.ok(m.level > .8, `response level: ${m.level}`)
  assert.ok(m.phase > .5, `integrated travel: ${m.phase}`)
  for (let i = 0; i < 60; i++) advanceAudioMotion(m, 0, dt)
  assert.ok(m.level < .02)
})

test('speaking playback does not accelerate the particle currents', () => {
  const m = { level: 0, energy: 0, envelope: 0, phase: 0 }
  for (let i = 0; i < 60; i++) advanceAudioMotion(m, 1, 1 / 60, 1, false)
  assert.ok(m.level > .95)
  assert.ok(Math.abs(m.phase - .65) < 1e-8)
})
