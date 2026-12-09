import { useEffect, useMemo, useRef } from 'react'
import { Canvas, useFrame } from '@react-three/fiber'
import { Bloom, EffectComposer } from '@react-three/postprocessing'
import * as THREE from 'three'
import { advanceAudioMotion } from './orbMotion'

// Keep the existing Fibonacci particle sphere, colours, core and three orbital rings.
const PARTICLE_COUNT = 7000

function particleRandom(index, salt) {
  let hash = Math.imul(index + 1, 0x9e3779b1) ^ Math.imul(salt + 1, 0x85ebca77)
  hash = Math.imul(hash ^ (hash >>> 16), 0x7feb352d)
  return ((hash ^ (hash >>> 15)) >>> 0) / 4294967296
}

function FlowingParticles({ motion }) {
  const pointsRef = useRef()
  const materialRef = useRef()

  const geometry = useMemo(() => {
    const positions = new Float32Array(PARTICLE_COUNT * 3)
    const sizes = new Float32Array(PARTICLE_COUNT)
    const phases = new Float32Array(PARTICLE_COUNT)
    const colors = new Float32Array(PARTICLE_COUNT * 3)
    const blue = new THREE.Color('#0873d6')
    const cyan = new THREE.Color('#79e9ff')
    const goldenAngle = Math.PI * (3 - Math.sqrt(5))
    for (let i = 0; i < PARTICLE_COUNT; i++) {
      const y = 1 - (i / (PARTICLE_COUNT - 1)) * 2
      const ring = Math.sqrt(Math.max(0, 1 - y * y))
      const angle = i * goldenAngle
      const depth = particleRandom(i, 0)
      const radius = depth < .15 ? 1.45 + particleRandom(i, 1) * .48 : 1.95 + particleRandom(i, 1) * .33
      positions[i * 3] = Math.cos(angle) * ring * radius
      positions[i * 3 + 1] = y * radius
      positions[i * 3 + 2] = Math.sin(angle) * ring * radius
      sizes[i] = 1.5 + particleRandom(i, 2) * 2.2
      phases[i] = particleRandom(i, 3) * Math.PI * 2
      const color = blue.clone().lerp(cyan, particleRandom(i, 4))
      colors[i * 3] = color.r
      colors[i * 3 + 1] = color.g
      colors[i * 3 + 2] = color.b
    }
    const result = new THREE.BufferGeometry()
    result.setAttribute('position', new THREE.BufferAttribute(positions, 3))
    result.setAttribute('aSize', new THREE.BufferAttribute(sizes, 1))
    result.setAttribute('aPhase', new THREE.BufferAttribute(phases, 1))
    result.setAttribute('color', new THREE.BufferAttribute(colors, 3))
    // Hover and voice dynamics can expand beyond the original geometry bounds.
    result.boundingSphere = new THREE.Sphere(new THREE.Vector3(), 4.2)
    return result
  }, [])

  const uniforms = useMemo(() => ({
    uTime: { value: 0 }, uMouse: { value: new THREE.Vector2() }, uHover: { value: 0 },
    uAudio: { value: 0 }, uEnergy: { value: 0 }, uPhase: { value: 0 }, uThinking: { value: 0 }, uActivity: { value: 0 }, uPixelRatio: { value: 1 },
  }), [])

  useFrame((state, delta) => {
    if (!pointsRef.current || !materialRef.current) return
    const m = motion.current
    const t = m.time
    const u = materialRef.current.uniforms
    u.uTime.value = t
    u.uPixelRatio.value = state.gl.getPixelRatio()
    u.uMouse.value.set(m.x, m.y)
    u.uHover.value = m.hover
    u.uAudio.value = m.level
    u.uEnergy.value = m.energy
    u.uPhase.value = m.phase
    u.uThinking.value = m.thinking
    u.uActivity.value = m.activity
    const points = pointsRef.current
    points.rotation.y += Math.min(delta, .1) * (0.035 + m.energy * m.listening * 0.11)
    points.rotation.x = THREE.MathUtils.damp(points.rotation.x, Math.sin(t * 0.19) * 0.10 + m.y * m.hover * 0.23, 3.5, delta)
    points.rotation.z = THREE.MathUtils.damp(points.rotation.z, Math.cos(t * 0.14) * 0.08 - m.x * m.hover * 0.23, 3.5, delta)
  })

  return (
    <points ref={pointsRef} geometry={geometry} frustumCulled={false}>
      <shaderMaterial ref={materialRef} uniforms={uniforms} vertexColors transparent depthWrite={false} blending={THREE.AdditiveBlending}
        vertexShader={`
          attribute float aSize;
          attribute float aPhase;
          uniform float uTime, uPixelRatio, uHover, uAudio, uEnergy, uPhase, uThinking, uActivity;
          uniform vec2 uMouse;
          varying vec3 vColor;
          varying float vAlpha;
          vec3 rotateAxis(vec3 p, vec3 axis, float angle) {
            float s = sin(angle), c = cos(angle);
            return p * c + cross(axis, p) * s + axis * dot(axis, p) * (1.0 - c);
          }
          void main() {
            float t = uTime;
            float radius = length(position);
            vec3 n = position / radius;
            float lane = aPhase / 6.2831853;
            // Three intersecting spherical currents. Directions travel around the shell continuously,
            // with different streamline velocities rather than jumping to random positions.
            vec3 axisA = normalize(vec3(0.22, 0.94, 0.24));
            vec3 axisB = normalize(vec3(0.88, -0.24, 0.41));
            vec3 axisC = normalize(vec3(-0.35, 0.34, 0.87));
            n = rotateAxis(n, axisA, uPhase * (0.36 + lane * 0.59));
            n = rotateAxis(n, axisB, -uPhase * (0.27 + (1.0 - lane) * 0.43));
            float drift = sin(uPhase * 0.72 + position.y * 2.5 + aPhase) * (0.15 + uEnergy * 0.23);
            n = rotateAxis(n, axisC, drift);
            vec3 focusAxis = normalize(vec3(cos(uPhase * 0.48), sin(uPhase * 0.37) * 0.72, sin(uPhase * 0.48)));
            float latitude = dot(n, focusAxis);
            float curl = sin(dot(n, axisB) * 4.4 - uPhase * 0.62);
            float crest = smoothstep(0.10, 0.84, latitude + curl * 0.23);
            // Compress a moving band of trajectories into a luminous arc, keeping every particle inside the sphere.
            n = rotateAxis(n, axisC, (sin(latitude * 4.0 + uPhase * 0.73 + curl * 0.65) * (0.19 + uEnergy * 0.30)));
            float breathing = sin(t * 1.1 + aPhase) * 0.026;
            float ripple = sin(uPhase * 1.35 + dot(n, axisA) * 5.0 + lane * 4.0);
            radius = clamp(radius + breathing + ripple * (0.022 + uAudio * 0.072) + uHover * 0.025, 1.35, 2.29);
            vec3 p = normalize(n) * radius;
            vec4 mvPosition = modelViewMatrix * vec4(p, 1.0);

            // Cursor influence is evaluated in camera space at each point's depth,
            // so it correctly pushes particles away even as the sphere rotates.
            vec2 pointerView = uMouse * (-mvPosition.z) / vec2(projectionMatrix[0][0], projectionMatrix[1][1]);
            vec2 away = mvPosition.xy - pointerView;
            float distanceToPointer = length(away);
            float influence = (1.0 - smoothstep(0.12, 1.75, distanceToPointer)) * uHover;
            vec2 direction = away / max(0.09, distanceToPointer);
            vec3 center = (modelViewMatrix * vec4(0.0, 0.0, 0.0, 1.0)).xyz;
            vec3 relative = mvPosition.xyz - center;
            vec3 unit = normalize(relative);
            vec3 push = vec3(direction, 0.0);
            // Cursor repulsion slides along the glass surface; it can never rupture the silhouette.
            push -= unit * dot(push, unit);
            mvPosition.xyz = center + normalize(relative + push * influence * (0.73 + lane * 0.18)) * radius;

            gl_Position = projectionMatrix * mvPosition;
            gl_PointSize = min(10.0, aSize * uPixelRatio * (7.0 / -mvPosition.z) * (1.0 + uEnergy * crest * .15));
            float glowEnergy = 0.34 + uEnergy * 0.66;
            vec3 waveColor = mix(color, vec3(0.018, 0.81, 1.0), crest * glowEnergy * 0.48);
            vColor = waveColor * (mix(0.92, 0.48, uEnergy) + 0.06 * uActivity + glowEnergy * crest * 2.35);
            float idleAlpha = 0.62 + 0.25 * sin(t * 1.1 + aPhase);
            float speechAlpha = 0.40 + crest * 0.50 + sin(t * 0.7 + aPhase) * 0.045;
            vAlpha = clamp(mix(idleAlpha, speechAlpha, uEnergy * 0.9), 0.22, 0.98);
          }
        `}
        fragmentShader={`
          varying vec3 vColor;
          varying float vAlpha;
          void main() {
            float d = length(gl_PointCoord - vec2(0.5));
            if (d > 0.5) discard;
            float glow = exp(-d * d * 22.0);
            float core = 1.0 - smoothstep(0.0, 0.25, d);
            float alpha = (glow * 0.6 + core * 0.7) * vAlpha;
            gl_FragColor = vec4(vColor * (1.2 + core * 1.5), alpha);
          }
        `}
      />
    </points>
  )
}

function OrbParticleField({ motion }) {
  const material = useRef()
  const geometry = useMemo(() => {
    const positions = new Float32Array(1800 * 3)
    const seeds = new Float32Array(1800)
    for (let i = 0; i < seeds.length; i++) {
      const angle = particleRandom(i, 13) * Math.PI * 2
      const radius = 2.45 + Math.pow(particleRandom(i, 14), 1.7) * 4.7
      positions[i * 3] = Math.cos(angle) * radius * 1.35
      positions[i * 3 + 1] = Math.sin(angle) * radius * .77
      positions[i * 3 + 2] = -1.6 - particleRandom(i, 15) * 3
      seeds[i] = particleRandom(i, 16)
    }
    const result = new THREE.BufferGeometry()
    result.setAttribute('position', new THREE.BufferAttribute(positions, 3))
    result.setAttribute('aSeed', new THREE.BufferAttribute(seeds, 1))
    return result
  }, [])
  const uniforms = useMemo(() => ({ uTime: { value: 0 }, uEnergy: { value: 0 }, uDpr: { value: 1 }, uPointer: { value: new THREE.Vector2() }, uHover: { value: 0 } }), [])
  useFrame(({ gl }) => {
    if (!material.current) return
    material.current.uniforms.uTime.value = motion.current.time
    material.current.uniforms.uEnergy.value = motion.current.energy
    material.current.uniforms.uDpr.value = gl.getPixelRatio()
    material.current.uniforms.uPointer.value.set(motion.current.x, motion.current.y)
    material.current.uniforms.uHover.value = motion.current.hover
  })
  return <points geometry={geometry} frustumCulled={false}>
    <shaderMaterial ref={material} uniforms={uniforms} transparent depthWrite={false} blending={THREE.AdditiveBlending}
      vertexShader={`attribute float aSeed; uniform float uTime,uEnergy,uDpr,uHover; uniform vec2 uPointer; varying float vAlpha;
        void main(){vec3 p=position; float r=length(p.xy); float a=.05*sin(uTime*.24+r*.6)+uEnergy*.09;
        p.xy=mat2(cos(a),-sin(a),sin(a),cos(a))*p.xy;
        p.xy+=normalize(p.xy)*uEnergy*(.14+aSeed*.22);
        p.xy-=uPointer*uHover*(.20+aSeed*.37);
        gl_Position=projectionMatrix*modelViewMatrix*vec4(p,1.0);
        gl_PointSize=uDpr*(1.1+aSeed*2.2);
        vAlpha=(.15+.42*aSeed)*(.66+.34*cos(uTime*(.9+aSeed)+aSeed*43.0))*(1.0-smoothstep(6.2,10.0,r));}`}
      fragmentShader={`varying float vAlpha; void main(){float d=length(gl_PointCoord-.5);gl_FragColor=vec4(.15,.88,.87,vAlpha*(1.0-smoothstep(.05,.5,d)));}`}
    />
  </points>
}

function GlassShell({ motion }) {
  const ref = useRef()
  const uniforms = useMemo(() => ({ uPhase: { value: 0 }, uEnergy: { value: 0 }, uAim: { value: new THREE.Vector2() } }), [])
  useFrame(() => {
    if (ref.current) {
      ref.current.uniforms.uPhase.value = motion.current.phase
      ref.current.uniforms.uEnergy.value = motion.current.energy
      ref.current.uniforms.uAim.value.set(motion.current.x * motion.current.hover, motion.current.y * motion.current.hover)
    }
  })
  return <mesh renderOrder={2}>
    <sphereGeometry args={[2.36, 64, 48]} />
    <shaderMaterial ref={ref} uniforms={uniforms} transparent depthWrite={false} blending={THREE.AdditiveBlending}
      vertexShader={`varying vec3 vN; varying vec3 vV; void main(){vec4 mv=modelViewMatrix*vec4(position,1.0);vN=normalize(normalMatrix*normal);vV=-mv.xyz;gl_Position=projectionMatrix*mv;}`}
      fragmentShader={`uniform float uPhase,uEnergy; uniform vec2 uAim; varying vec3 vN,vV;
        void main(){vec3 n=normalize(vN); float facing=max(0.0,dot(n,normalize(vV)));
        float rim=pow(1.0-facing,3.2);
        vec3 lightDir=normalize(vec3(cos(uPhase*.31)*.45+uAim.x*.9,.68+uAim.y*.7,sin(uPhase*.31)*.28+.38));
        float reflection=pow(max(0.0,dot(n,lightDir)),13.0);
        float ribbon=pow(.5+.5*cos(n.y*20.0+sin(n.x*6.0+n.z*5.0+uPhase*.43)*1.8),18.0);
        vec3 glow=mix(vec3(.05,.42,.53),vec3(.29,1.0,.91),min(1.0,rim+reflection*.16+ribbon*.19));
        gl_FragColor=vec4(glow,.024+rim*(.25+uEnergy*.08)+ribbon*(.065+uEnergy*.04)+reflection*.05);}`}
    />
  </mesh>
}

function EnergyCore({ motion }) {
  const groupRef = useRef()
  useFrame(() => {
    if (!groupRef.current) return
    const m = motion.current
    groupRef.current.scale.setScalar(1 + Math.sin(m.time * 2.2) * 0.07 + m.energy * 0.16 + m.level * 0.045 + m.hover * 0.06)
  })
  return <group ref={groupRef}>
    <mesh><sphereGeometry args={[0.13, 32, 32]} /><meshBasicMaterial color="#d8ffff" toneMapped={false} /></mesh>
    <mesh><sphereGeometry args={[0.27, 32, 32]} /><meshBasicMaterial color="#38dfff" transparent opacity={0.25} depthWrite={false} blending={THREE.AdditiveBlending} toneMapped={false} /></mesh>
    <mesh><sphereGeometry args={[0.55, 32, 32]} /><meshBasicMaterial color="#087dff" transparent opacity={0.045} depthWrite={false} blending={THREE.AdditiveBlending} toneMapped={false} /></mesh>
  </group>
}

function HolographicRings({ motion }) {
  const groupRef = useRef()
  useFrame((_state, delta) => {
    if (!groupRef.current) return
    const m = motion.current
    const group = groupRef.current
    group.rotation.y += Math.min(delta, .05) * (0.06 + m.energy * 0.08 + m.thinking * 0.08)
    group.rotation.z = THREE.MathUtils.damp(group.rotation.z, Math.sin(m.time * 0.25) * 0.1 - m.x * m.hover * 0.12, 3, delta)
    group.scale.setScalar(1 + m.hover * 0.06 + m.energy * 0.035)
    group.children.forEach((ring, index) => { ring.material.opacity = [0.18, 0.12, 0.15][index] * (1 - m.energy * 0.52) })
  })
  return <group ref={groupRef}>
    <mesh rotation={[1.1, 0.3, 0]}><torusGeometry args={[2.45, 0.005, 4, 160]} /><meshBasicMaterial color="#1498dc" transparent opacity={0.28} depthWrite={false} /></mesh>
    <mesh rotation={[0.3, 1.1, 0.5]}><torusGeometry args={[2.6, 0.004, 4, 160]} /><meshBasicMaterial color="#37caff" transparent opacity={0.16} depthWrite={false} /></mesh>
    <mesh rotation={[1.5, 0.2, 0.8]}><torusGeometry args={[2.3, 0.003, 4, 160]} /><meshBasicMaterial color="#54dfff" transparent opacity={0.2} depthWrite={false} /></mesh>
  </group>
}

function OrbScene({ pointer, mode, inputLevelRef, outputLevelRef, reducedMotion }) {
  const rig = useRef(null)
  const motion = useRef({ time: 0, x: 0, y: 0, hover: 0, envelope: 0, level: 0, energy: 0, phase: 0, thinking: 0, activity: 0, listening: 0 })
  useFrame((_state, dt) => {
    const delta = Math.min(dt, 0.1)
    const m = motion.current
    const target = pointer.current
    const level = mode === 'listening' ? inputLevelRef?.current ?? 0 : mode === 'speaking' ? outputLevelRef?.current ?? 0 : 0
    const intensity = reducedMotion ? 0.35 : 1
    m.time += delta * (reducedMotion ? 0.45 : 1)
    m.x = THREE.MathUtils.damp(m.x, target.x, 8.3, delta)
    m.y = THREE.MathUtils.damp(m.y, target.y, 8.3, delta)
    m.hover = THREE.MathUtils.damp(m.hover, target.range * (reducedMotion ? 0 : 1), target.range > m.hover ? 4.7 : 3.5, delta)
    if (rig.current) {
      rig.current.rotation.set(-m.y * m.hover * .21, m.x * m.hover * .28, 0)
      rig.current.position.set(m.x * m.hover * .24, m.y * m.hover * .16, 0)
    }
    m.listening = THREE.MathUtils.damp(m.listening, mode === 'listening' ? 1 : 0, 12, delta)
    advanceAudioMotion(m, level, delta, intensity, mode === 'listening')
    m.thinking = THREE.MathUtils.damp(m.thinking, mode === 'thinking' ? intensity : 0, 3, delta)
    m.activity = THREE.MathUtils.damp(m.activity, mode === 'idle' ? 0 : intensity, 4, delta)
  }, -1)
  return <>
    <OrbParticleField motion={motion} />
    <group ref={rig}>
      <FlowingParticles motion={motion} />
      <GlassShell motion={motion} />
      <EnergyCore motion={motion} />
      <HolographicRings motion={motion} />
    </group>
    <EffectComposer><Bloom intensity={1.1} luminanceThreshold={0.65} luminanceSmoothing={0.2} mipmapBlur /></EffectComposer>
  </>
}

export default function JarvisOrb({ mode = 'idle', inputLevelRef, outputLevelRef }) {
  const pointer = useRef({ x: 0, y: 0, range: 0 })
  const surface = useRef(null)
  const bounds = useRef(null)
  const reducedMotion = useMemo(() => window.matchMedia('(prefers-reduced-motion: reduce)').matches, [])
  useEffect(() => {
    const element = surface.current
    if (!element) return
    const measure = () => { bounds.current = element.getBoundingClientRect() }
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    measure()
    return () => observer.disconnect()
  }, [])
  function updatePointer(event) {
    if (reducedMotion || event.pointerType === 'touch') return
    const rect = bounds.current
    if (!rect?.width || !rect.height) return
    const x = (event.clientX - rect.left) / rect.width * 2 - 1
    const y = 1 - (event.clientY - rect.top) / rect.height * 2
    const distance = Math.hypot(x * rect.width / rect.height, y)
    pointer.current = { x, y, range: 1 - THREE.MathUtils.smoothstep(distance, .48, 1.18) }
  }
  function leave() { pointer.current = { x: 0, y: 0, range: 0 } }
  return <div ref={surface} className="orb-container" onPointerEnter={event => { bounds.current = event.currentTarget.getBoundingClientRect() }} onPointerMove={updatePointer} onPointerLeave={leave} onPointerCancel={leave} aria-hidden="true">
    <Canvas camera={{ position: [0, 0, 7.7], fov: 49 }} dpr={[1, 1.5]} gl={{ antialias: true, alpha: true }}
      onCreated={({ gl, scene }) => { gl.setClearColor(0x000000, 0); scene.background = null }}>
      <OrbScene pointer={pointer} mode={mode} inputLevelRef={inputLevelRef} outputLevelRef={outputLevelRef} reducedMotion={reducedMotion} />
    </Canvas>
  </div>
}
