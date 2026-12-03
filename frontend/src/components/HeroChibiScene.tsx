import React, { useEffect, useRef, useState } from "react";
import { Pause, Play } from "lucide-react";
import { HERO_EXCHANGES, HERO_LOOP_DURATION_S } from "./heroSceneConfig";

type StudentId =
  | "coat"
  | "backpack"
  | "scarf"
  | "walker"
  | "jacket"
  | "sweater"
  | "yellowScarf"
  | "navyHoodie"
  | "headphones"
  | "whitePack";

interface Keyframe {
  t: number;
  x: number;
  faceWorld: 1 | -1;
}

interface WalkerFrame {
  xPct: number;
  flipX: 1 | -1;
  bobPx: number;
}

interface BubbleFrame {
  speaker: StudentId;
  text: string;
  opacity: number;
  scale: number;
  risePx: number;
}

interface SceneFrame {
  poses: Record<StudentId, WalkerFrame>;
  bubbles: BubbleFrame[];
}

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

function easeInOutSine(t: number): number {
  const x = clamp(t, 0, 1);
  return -(Math.cos(Math.PI * x) - 1) / 2;
}

function smoothCruise(p: number): number {
  const x = clamp(p, 0, 1);
  const ss = x * x * (3 - 2 * x);
  return 0.65 * x + 0.35 * ss;
}

function evalTrack(
  t: number,
  keys: Keyframe[],
  naturalDir: 1 | -1,
  stepRate = 0.78,
): WalkerFrame {
  for (let i = 0; i < keys.length - 1; i++) {
    const a = keys[i];
    const b = keys[i + 1];
    if (t >= a.t && t <= b.t) {
      const span = Math.max(0.001, b.t - a.t);
      const p = (t - a.t) / span;
      const dist = b.x - a.x;

      if (Math.abs(dist) < 0.05) {
        const face = p < 0.5 ? a.faceWorld : b.faceWorld;
        return {
          xPct: a.x,
          flipX: face === naturalDir ? 1 : -1,
          bobPx: 0,
        };
      }

      const xPct = a.x + dist * smoothCruise(p);
      const moveDir: 1 | -1 = dist > 0 ? 1 : -1;
      const envelope = Math.min(1, Math.sin(Math.PI * p) * 2.2);
      // Very slow, relaxed stroll bobbing (~2.2px)
      const steps = Math.max(2, Math.abs(dist) * 0.16 * stepRate);
      const bobPx = -Math.abs(Math.sin(p * Math.PI * steps)) * 2.2 * envelope;

      return {
        xPct,
        flipX: moveDir === naturalDir ? 1 : -1,
        bobPx,
      };
    }
  }
  const last = keys[keys.length - 1];
  return {
    xPct: last.x,
    flipX: last.faceWorld === naturalDir ? 1 : -1,
    bobPx: 0,
  };
}

/**
 * 72s calm stroll loop. Each character patrols its own non-overlapping horizontal
 * zone so characters on the same path never collide or walk through one another.
 */
const TRACKS: Record<StudentId, { natural: 1 | -1; keys: Keyframe[] }> = {
  // Foreground 5 (zones: 11-21, 30-41, 49-60, 69-79, 86-95)
  jacket: {
    natural: 1,
    keys: [
      { t: 0, x: 11, faceWorld: 1 },
      { t: 16, x: 21, faceWorld: 1 },
      { t: 24, x: 21, faceWorld: 1 },
      { t: 25.5, x: 21, faceWorld: -1 },
      { t: 44, x: 11, faceWorld: -1 },
      { t: 54, x: 11, faceWorld: 1 },
      { t: 66, x: 18, faceWorld: 1 },
      { t: 72, x: 11, faceWorld: -1 },
    ],
  },
  coat: {
    natural: 1,
    keys: [
      { t: 0, x: 30, faceWorld: 1 },
      { t: 14, x: 41, faceWorld: 1 },
      { t: 23, x: 41, faceWorld: 1 },
      { t: 24.5, x: 41, faceWorld: -1 },
      { t: 42, x: 30, faceWorld: -1 },
      { t: 52, x: 30, faceWorld: 1 },
      { t: 64, x: 39, faceWorld: 1 },
      { t: 72, x: 30, faceWorld: -1 },
    ],
  },
  backpack: {
    natural: -1,
    keys: [
      { t: 0, x: 60, faceWorld: -1 },
      { t: 15, x: 49, faceWorld: -1 },
      { t: 24, x: 49, faceWorld: -1 },
      { t: 25.5, x: 49, faceWorld: 1 },
      { t: 45, x: 60, faceWorld: 1 },
      { t: 54, x: 60, faceWorld: -1 },
      { t: 65, x: 51, faceWorld: -1 },
      { t: 72, x: 60, faceWorld: 1 },
    ],
  },
  navyHoodie: {
    natural: 1,
    keys: [
      { t: 0, x: 69, faceWorld: 1 },
      { t: 18, x: 79, faceWorld: 1 },
      { t: 28, x: 79, faceWorld: 1 },
      { t: 29.5, x: 79, faceWorld: -1 },
      { t: 48, x: 69, faceWorld: -1 },
      { t: 58, x: 69, faceWorld: 1 },
      { t: 72, x: 69, faceWorld: -1 },
    ],
  },
  headphones: {
    natural: -1,
    keys: [
      { t: 0, x: 95, faceWorld: -1 },
      { t: 17, x: 86, faceWorld: -1 },
      { t: 29, x: 86, faceWorld: -1 },
      { t: 30.5, x: 86, faceWorld: 1 },
      { t: 50, x: 95, faceWorld: 1 },
      { t: 60, x: 95, faceWorld: -1 },
      { t: 72, x: 95, faceWorld: -1 },
    ],
  },

  // Background 5 (zones: 6-16, 25-36, 45-55, 64-74, 83-93)
  yellowScarf: {
    natural: -1,
    keys: [
      { t: 0, x: 6, faceWorld: 1 },
      { t: 19, x: 16, faceWorld: 1 },
      { t: 29, x: 16, faceWorld: 1 },
      { t: 30.5, x: 16, faceWorld: -1 },
      { t: 51, x: 6, faceWorld: -1 },
      { t: 62, x: 6, faceWorld: 1 },
      { t: 72, x: 6, faceWorld: 1 },
    ],
  },
  walker: {
    natural: -1,
    keys: [
      { t: 0, x: 36, faceWorld: -1 },
      { t: 18, x: 25, faceWorld: -1 },
      { t: 29, x: 25, faceWorld: -1 },
      { t: 30.5, x: 25, faceWorld: 1 },
      { t: 52, x: 36, faceWorld: 1 },
      { t: 62, x: 36, faceWorld: -1 },
      { t: 72, x: 36, faceWorld: -1 },
    ],
  },
  whitePack: {
    natural: -1,
    keys: [
      { t: 0, x: 45, faceWorld: 1 },
      { t: 20, x: 55, faceWorld: 1 },
      { t: 31, x: 55, faceWorld: -1 },
      { t: 53, x: 45, faceWorld: -1 },
      { t: 63, x: 45, faceWorld: 1 },
      { t: 72, x: 45, faceWorld: 1 },
    ],
  },
  sweater: {
    natural: 1,
    keys: [
      { t: 0, x: 64, faceWorld: 1 },
      { t: 16, x: 74, faceWorld: 1 },
      { t: 26, x: 74, faceWorld: 1 },
      { t: 27.5, x: 74, faceWorld: -1 },
      { t: 47, x: 64, faceWorld: -1 },
      { t: 58, x: 64, faceWorld: 1 },
      { t: 72, x: 64, faceWorld: 1 },
    ],
  },
  scarf: {
    natural: -1,
    keys: [
      { t: 0, x: 93, faceWorld: -1 },
      { t: 16, x: 83, faceWorld: -1 },
      { t: 26, x: 83, faceWorld: -1 },
      { t: 27.5, x: 83, faceWorld: 1 },
      { t: 49, x: 93, faceWorld: 1 },
      { t: 59, x: 93, faceWorld: -1 },
      { t: 72, x: 93, faceWorld: -1 },
    ],
  },
};

interface BubbleWindow {
  start: number;
  end: number;
  speaker: StudentId;
  text: string;
}

const BUBBLE_WINDOWS: BubbleWindow[] = [
  // Stream A (left & center)
  { start: 1.0, end: 6.0, speaker: HERO_EXCHANGES[0].speakerA, text: HERO_EXCHANGES[0].question },
  { start: 6.5, end: 11.5, speaker: HERO_EXCHANGES[0].speakerB, text: HERO_EXCHANGES[0].reply },
  { start: 16.0, end: 21.0, speaker: HERO_EXCHANGES[3].speakerA, text: HERO_EXCHANGES[3].question },
  { start: 21.5, end: 26.5, speaker: HERO_EXCHANGES[3].speakerB, text: HERO_EXCHANGES[3].reply },
  { start: 34.0, end: 39.0, speaker: HERO_EXCHANGES[4].speakerA, text: HERO_EXCHANGES[4].question },
  { start: 39.5, end: 44.5, speaker: HERO_EXCHANGES[4].speakerB, text: HERO_EXCHANGES[4].reply },
  { start: 52.0, end: 57.0, speaker: HERO_EXCHANGES[0].speakerA, text: HERO_EXCHANGES[0].question },
  { start: 57.5, end: 62.5, speaker: HERO_EXCHANGES[0].speakerB, text: HERO_EXCHANGES[0].reply },

  // Stream B (right side, staggered so bubbles never overlap)
  { start: 3.0, end: 8.0, speaker: HERO_EXCHANGES[1].speakerA, text: HERO_EXCHANGES[1].question },
  { start: 8.5, end: 13.5, speaker: HERO_EXCHANGES[1].speakerB, text: HERO_EXCHANGES[1].reply },
  { start: 24.0, end: 29.0, speaker: HERO_EXCHANGES[2].speakerA, text: HERO_EXCHANGES[2].question },
  { start: 29.5, end: 34.5, speaker: HERO_EXCHANGES[2].speakerB, text: HERO_EXCHANGES[2].reply },
  { start: 46.0, end: 51.0, speaker: HERO_EXCHANGES[1].speakerA, text: HERO_EXCHANGES[1].question },
  { start: 51.5, end: 56.5, speaker: HERO_EXCHANGES[1].speakerB, text: HERO_EXCHANGES[1].reply },
  { start: 63.0, end: 68.0, speaker: HERO_EXCHANGES[2].speakerA, text: HERO_EXCHANGES[2].question },
  { start: 68.5, end: 71.8, speaker: HERO_EXCHANGES[2].speakerB, text: HERO_EXCHANGES[2].reply },
];

function sampleBubbles(t: number): BubbleFrame[] {
  const active: BubbleFrame[] = [];
  for (const w of BUBBLE_WINDOWS) {
    if (t >= w.start && t < w.end) {
      const elapsed = t - w.start;
      const remaining = w.end - t;
      const popIn = 0.28;
      const fadeOut = 0.35;

      if (elapsed < popIn) {
        const e = easeInOutSine(elapsed / popIn);
        active.push({
          speaker: w.speaker,
          text: w.text,
          opacity: e,
          scale: 0.92 + 0.08 * e,
          risePx: (1 - e) * 6,
        });
      } else if (remaining < fadeOut) {
        const p = remaining / fadeOut;
        active.push({
          speaker: w.speaker,
          text: w.text,
          opacity: p,
          scale: 0.96 + 0.04 * p,
          risePx: (1 - p) * -3,
        });
      } else {
        active.push({
          speaker: w.speaker,
          text: w.text,
          opacity: 1,
          scale: 1,
          risePx: 0,
        });
      }
    }
  }
  return active;
}

function sampleScene(t: number): SceneFrame {
  const poses = {} as Record<StudentId, WalkerFrame>;
  (Object.keys(TRACKS) as StudentId[]).forEach((id) => {
    const tr = TRACKS[id];
    poses[id] = evalTrack(t, tr.keys, tr.natural, 0.78);
  });
  return {
    poses,
    bubbles: sampleBubbles(t),
  };
}

function getBubbleAnchorStyle(
  speakerXPct: number,
  headBottomPct: number,
  env: BubbleFrame,
): React.CSSProperties {
  const clampedX = clamp(speakerXPct, 15, 85);
  const shiftPct = clampedX - speakerXPct;
  const tailLeftPct = clamp(50 - shiftPct * 2.2, 18, 82);

  return {
    left: `${clampedX.toFixed(2)}%`,
    bottom: `${headBottomPct}%`,
    opacity: env.opacity,
    transform: `translate(-50%, ${env.risePx.toFixed(1)}px) scale(${env.scale.toFixed(3)})`,
    "--tail-left": `${tailLeftPct.toFixed(1)}%`,
  } as React.CSSProperties;
}

const STUDENT_LAYERS: Array<{
  id: StudentId;
  src: string;
  layerClass: string;
  bubbleBottomPct: number;
}> = [
  // Background 5 (strictly behind foreground)
  { id: "yellowScarf", src: "/sprites/student-yellow-scarf.svg", layerClass: "hero-walker-outer--bg-yellow-scarf", bubbleBottomPct: 77 },
  { id: "walker", src: "/sprites/student-walker.svg", layerClass: "hero-walker-outer--bg-walker", bubbleBottomPct: 77 },
  { id: "whitePack", src: "/sprites/student-white-pack.svg", layerClass: "hero-walker-outer--bg-white-pack", bubbleBottomPct: 77 },
  { id: "sweater", src: "/sprites/student-sweater.svg", layerClass: "hero-walker-outer--bg-sweater", bubbleBottomPct: 75 },
  { id: "scarf", src: "/sprites/student-scarf.svg", layerClass: "hero-walker-outer--bg-scarf", bubbleBottomPct: 77 },
  // Foreground 5 (strictly in front)
  { id: "jacket", src: "/sprites/student-jacket.svg", layerClass: "hero-walker-outer--fg-jacket", bubbleBottomPct: 75 },
  { id: "coat", src: "/sprites/student-coat.svg", layerClass: "hero-walker-outer--fg-coat", bubbleBottomPct: 76 },
  { id: "backpack", src: "/sprites/student-backpack.svg", layerClass: "hero-walker-outer--fg-backpack", bubbleBottomPct: 75 },
  { id: "navyHoodie", src: "/sprites/student-navy-hoodie.svg", layerClass: "hero-walker-outer--fg-hoodie", bubbleBottomPct: 75 },
  { id: "headphones", src: "/sprites/student-headphones.svg", layerClass: "hero-walker-outer--fg-headphones", bubbleBottomPct: 75 },
];

export const HeroChibiScene: React.FC = () => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [isPaused, setIsPaused] = useState(false);
  const [isInView, setIsInView] = useState(true);

  const loopTimeRef = useRef(0);
  const lastTsRef = useRef<number | null>(null);

  const [frame, setFrame] = useState<SceneFrame>(() => sampleScene(0));

  useEffect(() => {
    const el = containerRef.current;
    if (!el || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(
      (entries) => setIsInView(entries[0]?.isIntersecting ?? true),
      { threshold: 0.05 },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const isAnimating = !isPaused && isInView;

  useEffect(() => {
    if (!isAnimating) {
      lastTsRef.current = null;
      return;
    }

    let rafId = 0;
    const tick = (now: number) => {
      if (lastTsRef.current === null) {
        lastTsRef.current = now;
      }
      const dt = Math.min((now - lastTsRef.current) / 1000, 0.05);
      lastTsRef.current = now;

      let nextT = loopTimeRef.current + dt;
      if (nextT >= HERO_LOOP_DURATION_S) {
        nextT -= HERO_LOOP_DURATION_S;
      }
      loopTimeRef.current = nextT;
      setFrame(sampleScene(nextT));
      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [isAnimating]);

  return (
    <div
      ref={containerRef}
      className={`chibi-scene-card${!isAnimating ? " is-paused" : ""}`}
      role="region"
      aria-label="Animated campus promenade showing ten students strolling along two paths and discussing scholarship deadlines, living costs, eligibility, and funding"
    >
      {/* Warm ivory, soft grey, and beige full-width campus promenade */}
      <div className="chibi-layer-sky" aria-hidden="true">
        <svg
          className="chibi-backdrop-svg"
          viewBox="0 0 1280 340"
          preserveAspectRatio="xMidYMid slice"
        >
          <defs>
            <linearGradient id="spSkyGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#FFF8EB" stopOpacity="0" />
              <stop offset="55%" stopColor="#FFF5DF" stopOpacity="0.85" />
              <stop offset="100%" stopColor="#F5ECD7" stopOpacity="1" />
            </linearGradient>
          </defs>

          <rect width="1280" height="340" fill="url(#spSkyGrad)" />

          <g fill="#E4E2DC" opacity="0.88">
            <rect x="64" y="96" width="230" height="128" rx="6" />
            <polygon points="50,98 179,52 308,98" fill="#D5D2CA" />
            <rect x="330" y="128" width="220" height="96" rx="4" fill="#EAE8E2" />
            <rect x="610" y="112" width="250" height="112" rx="6" fill="#E4E2DC" />
            <polygon points="596,114 735,66 874,114" fill="#D5D2CA" />
            <rect x="920" y="132" width="180" height="92" rx="4" fill="#EAE8E2" />
            <rect x="1120" y="102" width="130" height="122" rx="6" fill="#E1DFD9" />
          </g>
          <g fill="#FBF9F4" opacity="0.9">
            <rect x="98" y="122" width="26" height="36" rx="4" />
            <rect x="166" y="122" width="26" height="36" rx="4" />
            <rect x="234" y="122" width="26" height="36" rx="4" />
            <rect x="366" y="150" width="24" height="30" rx="3" />
            <rect x="428" y="150" width="24" height="30" rx="3" />
            <rect x="490" y="150" width="24" height="30" rx="3" />
            <rect x="652" y="138" width="26" height="34" rx="4" />
            <rect x="722" y="138" width="26" height="34" rx="4" />
            <rect x="792" y="138" width="26" height="34" rx="4" />
            <rect x="954" y="154" width="24" height="30" rx="3" />
            <rect x="1014" y="154" width="24" height="30" rx="3" />
          </g>

          <circle cx="179" cy="76" r="8" fill="#FFC72C" opacity="0.88" />
          <circle cx="735" cy="90" r="8" fill="#FFC72C" opacity="0.88" />

          <rect x="0" y="218" width="1280" height="122" fill="#EFE6D2" />
          <rect x="0" y="218" width="1280" height="5" fill="#DFD3B8" />

          <path d="M0 264 Q 640 250 1280 264 L 1280 340 L 0 340 Z" fill="#FFF8EB" />
          <path d="M0 264 Q 640 250 1280 264" stroke="#E0D3B6" strokeWidth="2.5" fill="none" />
        </svg>
      </div>

      {/* Ten students across two depth-ordered paths (never overlapping) */}
      <div className="chibi-actors-layer">
        {STUDENT_LAYERS.map((s) => {
          const pose = frame.poses[s.id];
          return (
            <div
              key={s.id}
              className={`hero-walker-outer ${s.layerClass}`}
              style={{ left: `${pose.xPct.toFixed(2)}%` }}
            >
              <span className="hero-walker-shadow" aria-hidden="true" />
              <div
                className="hero-walker-inner"
                style={{
                  transform: `translateY(${pose.bobPx.toFixed(2)}px) scaleX(${pose.flipX})`,
                }}
              >
                <img
                  className="hero-walker-img"
                  src={s.src}
                  alt=""
                  aria-hidden="true"
                  draggable={false}
                />
              </div>
            </div>
          );
        })}
      </div>

      {/* Dedicated top speech-bubble overlay layer so bubbles never collide with depth sorting */}
      <div className="hero-bubbles-layer" aria-live="polite">
        {frame.bubbles.map((b) => {
          const meta = STUDENT_LAYERS.find((s) => s.id === b.speaker);
          const pose = frame.poses[b.speaker];
          if (!meta || !pose) return null;
          return (
            <div
              key={b.speaker}
              className="hero-speech-bubble"
              style={getBubbleAnchorStyle(pose.xPct, meta.bubbleBottomPct, b)}
            >
              <span>{b.text}</span>
              <span className="hero-bubble-tail" aria-hidden="true" />
            </div>
          );
        })}
      </div>

      {/* Pause / Play control */}
      <button
        type="button"
        className="chibi-playback-btn"
        onClick={() => setIsPaused((p) => !p)}
        aria-label={isPaused ? "Play campus scene animation" : "Pause campus scene animation"}
        title={isPaused ? "Play animation" : "Pause animation"}
      >
        {isPaused ? <Play size={14} strokeWidth={2.2} /> : <Pause size={14} strokeWidth={2.2} />}
      </button>
    </div>
  );
};
