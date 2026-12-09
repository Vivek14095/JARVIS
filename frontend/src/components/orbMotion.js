// A speech envelope and an integrated wave phase. Neither the audio provider's
// sampling cadence nor a changing volume can jump the animation to a new phase.
const damp = (current, target, speed, dt) => current + (target - current) * (1 - Math.exp(-speed * dt))

export function advanceAudioMotion(motion, sample, frameDelta, intensity = 1, accelerate = true) {
  const dt = Math.max(0, Math.min(frameDelta, .1))
  const bounded = Number.isFinite(sample) ? Math.max(0, Math.min(sample, 1)) : 0
  const target = bounded < .035 ? 0 : bounded * intensity
  motion.envelope = damp(motion.envelope, target, target > motion.envelope ? 27 : 11, dt)
  motion.level = damp(motion.level, motion.envelope, motion.envelope > motion.level ? 18 : 7.5, dt)
  motion.energy = damp(motion.energy, motion.level, motion.level > motion.energy ? 10 : 4.8, dt)
  // Integrate frequency over time instead of multiplying elapsedTime by frequency.
  // The latter changes the entire history of the sine phase on every volume sample.
  motion.phase += dt * (0.65 + (accelerate ? motion.level * 5.4 + motion.energy * 1.5 : 0)) * (intensity < 1 ? .48 : 1)
  return motion
}
