import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { EffectComposer } from "three/examples/jsm/postprocessing/EffectComposer.js";
import { OutputPass } from "three/examples/jsm/postprocessing/OutputPass.js";
import { RenderPass } from "three/examples/jsm/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/examples/jsm/postprocessing/UnrealBloomPass.js";
import type { OrbState } from "@/types";

const PALETTE: Record<OrbState, number> = {
  idle: 0x60a5fa,
  listening: 0x34d399,
  thinking: 0xa78bfa,
  speaking: 0xf59e0b,
  interrupted: 0xf43f5e,
};

const STATE_CONFIG: Record<OrbState, { speed: number; noise: number; base: number; label: string }> = {
  idle: { speed: 0.35, noise: 0.9, base: 0.05, label: "Standby" },
  listening: { speed: 0.55, noise: 1.25, base: 0.08, label: "Listening" },
  thinking: { speed: 1.5, noise: 1.85, base: 0.14, label: "Working in CRM" },
  speaking: { speed: 0.95, noise: 1.45, base: 0.2, label: "Speaking" },
  interrupted: { speed: 2.3, noise: 2.4, base: 0.3, label: "Interrupted" },
};

const NOISE_GLSL = /* glsl */ `
vec3 mod289(vec3 x){return x - floor(x*(1.0/289.0))*289.0;}
vec4 mod289(vec4 x){return x - floor(x*(1.0/289.0))*289.0;}
vec4 permute(vec4 x){return mod289(((x*34.0)+1.0)*x);}
vec4 taylorInvSqrt(vec4 r){return 1.79284291400159 - 0.85373472095314*r;}
float snoise(vec3 v){
  const vec2 C = vec2(1.0/6.0, 1.0/3.0);
  const vec4 D = vec4(0.0, 0.5, 1.0, 2.0);
  vec3 i = floor(v + dot(v, C.yyy));
  vec3 x0 = v - i + dot(i, C.xxx);
  vec3 g = step(x0.yzx, x0.xyz);
  vec3 l = 1.0 - g;
  vec3 i1 = min(g.xyz, l.zxy);
  vec3 i2 = max(g.xyz, l.zxy);
  vec3 x1 = x0 - i1 + C.xxx;
  vec3 x2 = x0 - i2 + C.yyy;
  vec3 x3 = x0 - D.yyy;
  i = mod289(i);
  vec4 p = permute(permute(permute(i.z + vec4(0.0, i1.z, i2.z, 1.0)) + i.y + vec4(0.0, i1.y, i2.y, 1.0)) + i.x + vec4(0.0, i1.x, i2.x, 1.0));
  float n_ = 0.142857142857;
  vec3 ns = n_ * D.wyz - D.xzx;
  vec4 j = p - 49.0 * floor(p * ns.z * ns.z);
  vec4 x_ = floor(j * ns.z);
  vec4 y_ = floor(j - 7.0 * x_);
  vec4 x = x_ * ns.x + ns.yyyy;
  vec4 y = y_ * ns.x + ns.yyyy;
  vec4 h = 1.0 - abs(x) - abs(y);
  vec4 b0 = vec4(x.xy, y.xy);
  vec4 b1 = vec4(x.zw, y.zw);
  vec4 s0 = floor(b0)*2.0 + 1.0;
  vec4 s1 = floor(b1)*2.0 + 1.0;
  vec4 sh = -step(h, vec4(0.0));
  vec4 a0 = b0.xzyw + s0.xzyw*sh.xxyy;
  vec4 a1 = b1.xzyw + s1.xzyw*sh.zzww;
  vec3 p0 = vec3(a0.xy, h.x);
  vec3 p1 = vec3(a0.zw, h.y);
  vec3 p2 = vec3(a1.xy, h.z);
  vec3 p3 = vec3(a1.zw, h.w);
  vec4 norm = taylorInvSqrt(vec4(dot(p0,p0), dot(p1,p1), dot(p2,p2), dot(p3,p3)));
  p0 *= norm.x; p1 *= norm.y; p2 *= norm.z; p3 *= norm.w;
  vec4 m = max(0.6 - vec4(dot(x0,x0), dot(x1,x1), dot(x2,x2), dot(x3,x3)), 0.0);
  m = m*m;
  return 42.0 * dot(m*m, vec4(dot(p0,x0), dot(p1,x1), dot(p2,x2), dot(p3,x3)));
}`;

const ORB_VERT = /* glsl */ `
uniform float uTime;
uniform float uAmp;
uniform float uNoise;
uniform float uSpeed;
varying float vNoise;
varying vec3 vNormalW;
varying vec3 vViewDirW;
${NOISE_GLSL}
void main() {
  float n = snoise(normal * uNoise + vec3(uTime * uSpeed));
  float displacement = n * (0.06 + uAmp * 0.44);
  vec3 pos = position + normal * displacement;
  vec4 world = modelMatrix * vec4(pos, 1.0);
  vNoise = n;
  vNormalW = normalize(mat3(modelMatrix) * normal);
  vViewDirW = normalize(cameraPosition - world.xyz);
  gl_Position = projectionMatrix * viewMatrix * world;
}`;

const ORB_FRAG = /* glsl */ `
uniform vec3 uColor;
uniform float uAmp;
varying float vNoise;
varying vec3 vNormalW;
varying vec3 vViewDirW;
void main() {
  float fresnel = pow(1.0 - max(dot(normalize(vNormalW), normalize(vViewDirW)), 0.0), 2.4);
  float body = smoothstep(-0.7, 0.9, vNoise);
  vec3 core = uColor * (0.28 + 0.55 * body) * (1.0 + uAmp * 0.8);
  vec3 rim = uColor * fresnel * 1.85;
  gl_FragColor = vec4(core + rim, 0.95);
}`;

interface AgentOrbProps {
  state: OrbState;
  micLevelRef: React.RefObject<number>;
  pulseKey: number;
}

export function AgentOrb({ state, micLevelRef, pulseKey }: AgentOrbProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const stateRef = useRef<OrbState>(state);
  const kickRef = useRef(0);
  const [webglOk, setWebglOk] = useState(true);

  useEffect(() => {
    stateRef.current = state;
  }, [state]);

  useEffect(() => {
    if (pulseKey > 0) kickRef.current = 1;
  }, [pulseKey]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({
        canvas,
        antialias: true,
        alpha: true,
        powerPreference: "low-power",
      });
    } catch {
      setWebglOk(false);
      return;
    }

    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setClearColor(0x000000, 0);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(42, 1, 0.1, 50);
    camera.position.set(0, 0, 5.4);

    const color = new THREE.Color(PALETTE[stateRef.current]);
    const targetColor = new THREE.Color(PALETTE[stateRef.current]);

    const orbUniforms = {
      uTime: { value: 0 },
      uAmp: { value: 0 },
      uNoise: { value: STATE_CONFIG.idle.noise },
      uSpeed: { value: STATE_CONFIG.idle.speed },
      uColor: { value: color },
    };
    const orbMaterial = new THREE.ShaderMaterial({
      uniforms: orbUniforms,
      vertexShader: ORB_VERT,
      fragmentShader: ORB_FRAG,
      transparent: true,
    });
    const orbGeo = new THREE.IcosahedronGeometry(1.25, 48);
    const orb = new THREE.Mesh(orbGeo, orbMaterial);
    scene.add(orb);

    const particleCount = reduceMotion ? 220 : 720;
    const positions = new Float32Array(particleCount * 3);
    for (let i = 0; i < particleCount; i++) {
      const r = 1.9 + Math.random() * 1.4;
      const theta = Math.random() * Math.PI * 2;
      const phi = Math.acos(2 * Math.random() - 1);
      positions[i * 3] = r * Math.sin(phi) * Math.cos(theta);
      positions[i * 3 + 1] = r * Math.sin(phi) * Math.sin(theta);
      positions[i * 3 + 2] = r * Math.cos(phi);
    }
    const particleGeo = new THREE.BufferGeometry();
    particleGeo.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    const particleMat = new THREE.PointsMaterial({
      size: 0.028,
      color: color.clone(),
      transparent: true,
      opacity: 0.75,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    });
    const halo = new THREE.Points(particleGeo, particleMat);
    scene.add(halo);

    const ringGeo = new THREE.TorusGeometry(1.55, 0.012, 16, 180);
    const ringMat = new THREE.MeshBasicMaterial({
      color: color.clone(),
      transparent: true,
      opacity: 0,
      depthWrite: false,
    });
    const ring = new THREE.Mesh(ringGeo, ringMat);
    ring.rotation.x = Math.PI / 2.3;
    scene.add(ring);

    const composer = new EffectComposer(renderer);
    composer.addPass(new RenderPass(scene, camera));
    const bloom = new UnrealBloomPass(new THREE.Vector2(256, 256), 0.85, 0.45, 0.12);
    composer.addPass(bloom);
    composer.addPass(new OutputPass());

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      const width = Math.max(1, Math.floor(rect.width));
      const height = Math.max(1, Math.floor(rect.height));
      renderer.setSize(width, height, false);
      composer.setSize(width, height);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      bloom.setSize(width, height);
    };
    const observer = new ResizeObserver(resize);
    observer.observe(canvas);
    resize();

    let amp = 0;
    let last = performance.now();
    let elapsed = 0;
    let rafId = 0;

    const tick = (now: number) => {
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      elapsed += dt;
      const current = stateRef.current;
      const cfg = STATE_CONFIG[current];
      const motion = reduceMotion ? 0.25 : 1;

      targetColor.setHex(PALETTE[current]);
      color.lerp(targetColor, Math.min(1, dt * 4));
      particleMat.color.copy(color);
      ringMat.color.copy(color);

      let wanted = cfg.base;
      if (current === "listening") wanted += (micLevelRef.current ?? 0) * 0.9;
      if (current === "speaking") wanted += 0.18 * (0.5 + 0.5 * Math.sin(elapsed * 11));
      if (current === "thinking") wanted += 0.06 * Math.sin(elapsed * 3.5);
      amp += (wanted - amp) * Math.min(1, dt * 8);

      orbUniforms.uTime.value += dt * motion;
      orbUniforms.uAmp.value = amp;
      orbUniforms.uNoise.value += (cfg.noise - orbUniforms.uNoise.value) * Math.min(1, dt * 3);
      orbUniforms.uSpeed.value += (cfg.speed - orbUniforms.uSpeed.value) * Math.min(1, dt * 3);

      orb.rotation.y += dt * 0.15 * motion;
      orb.rotation.x = Math.sin(elapsed * 0.3) * 0.12 * motion;
      halo.rotation.y -= dt * 0.05 * motion;
      halo.rotation.z += dt * 0.02 * motion;

      kickRef.current = Math.max(0, kickRef.current - dt * 1.6);
      ring.scale.setScalar(1 + (1 - kickRef.current) * 0.65);
      ringMat.opacity = kickRef.current * 0.9;

      composer.render();
      rafId = requestAnimationFrame(tick);
    };
    rafId = requestAnimationFrame(tick);

    return () => {
      cancelAnimationFrame(rafId);
      observer.disconnect();
      particleGeo.dispose();
      particleMat.dispose();
      ringGeo.dispose();
      ringMat.dispose();
      orbGeo.dispose();
      orbMaterial.dispose();
      composer.dispose();
      renderer.dispose();
    };
  }, [micLevelRef]);

  return (
    <div className="relative h-48 w-full overflow-hidden rounded-xl border border-border/80 bg-[radial-gradient(circle_at_50%_45%,rgba(96,165,250,0.22),transparent_62%),linear-gradient(160deg,#090d1a,#0f172a_60%,#1a133c)] shadow-inner">
      {webglOk ? (
        <canvas ref={canvasRef} className="block h-full w-full" aria-hidden="true" />
      ) : (
        <div className="flex h-full w-full items-center justify-center">
          <div className="h-24 w-24 rounded-full bg-primary/35 blur-md" />
        </div>
      )}
      <div className="pointer-events-none absolute inset-x-0 bottom-2.5 flex justify-center">
        <span className="rounded-full border border-white/10 bg-black/45 px-3 py-0.5 text-[11px] font-medium uppercase tracking-widest text-slate-200 backdrop-blur-xs">
          {STATE_CONFIG[state].label}
        </span>
      </div>
    </div>
  );
}
