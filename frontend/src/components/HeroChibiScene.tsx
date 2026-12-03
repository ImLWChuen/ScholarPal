import React, { useEffect, useRef, useState } from "react";
import { Pause, Play } from "lucide-react";
import { HERO_EXCHANGES, HERO_LOOP_DURATION_S } from "./heroSceneConfig";

type StudentId = "coat" | "backpack" | "scarf" | "walker" | "jacket" | "sweater";

interface Keyframe {
  t: number;
  x: number;
  /** Which direction the character faces in world space: 1 = right, -1 = left */
  faceWorld: 1 | -1;
}

interface WalkerFrame {
  xPct: number;
  /** 1 = natural artwork direction, -1 = mirrored horizontally */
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
  coat: WalkerFrame;
  backpack: WalkerFrame;
  scarf: WalkerFrame;
  walker: WalkerFrame;
  jacket: WalkerFrame;
  sweater: WalkerFrame;
  bubble: BubbleFrame | null;
}

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

function easeInOutSine(t: number): number {
  const x = clamp(t, 0, 1);
  return -(Math.cos(Math.PI * x) - 1) / 2;
}

/**
 * Steady cruising walk with gentle ease at start/end of a segment so motion is
 * immediately obvious rather than lingering at zero velocity.
 */
function smoothCruise(p: number): number {
  const x = clamp(p, 0, 1);
  const ss = x * x * (3 - 2 * x);
  return 0.7 * x + 0.3 * ss;
}

function evalTrack(
  t: number,
  keys: Keyframe[],
  naturalDir: 1 | -1,
  stepRate = 2.6,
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
      const envelope = Math.min(1, Math.sin(Math.PI * p) * 2.6);
      const steps = Math.max(2, Math.abs(dist) * 0.24 * stepRate);
      const bobPx = -Math.abs(Math.sin(p * Math.PI * steps)) * 3.8 * envelope;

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

// Foreground A: Coat (natural right-facing: +1)
const COAT_KEYS: Keyframe[] = [
  { t: 0.0, x: 22, faceWorld: 1 },
  { t: 3.1, x: 42, faceWorld: 1 },
  { t: 6.9, x: 42, faceWorld: 1 },
  { t: 12.2, x: 13, faceWorld: -1 },
  { t: 12.7, x: 13, faceWorld: 1 },
  { t: 19.2, x: 72, faceWorld: 1 },
  { t: 19.7, x: 72, faceWorld: -1 },
  { t: 24.0, x: 22, faceWorld: -1 },
];

// Foreground B: Backpack (natural left-facing: -1)
const BACKPACK_KEYS: Keyframe[] = [
  { t: 0.0, x: 76, faceWorld: -1 },
  { t: 3.2, x: 57, faceWorld: -1 },
  { t: 7.0, x: 57, faceWorld: -1 },
  { t: 11.8, x: 86, faceWorld: 1 },
  { t: 12.2, x: 86, faceWorld: -1 },
  { t: 17.1, x: 63, faceWorld: -1 },
  { t: 21.0, x: 63, faceWorld: -1 },
  { t: 23.4, x: 76, faceWorld: 1 },
  { t: 24.0, x: 76, faceWorld: -1 },
];

// Foreground C2: Jacket (natural right-facing: +1) - walks across foreground
const JACKET_KEYS: Keyframe[] = [
  { t: 0.0, x: 8, faceWorld: 1 },
  { t: 5.8, x: 34, faceWorld: 1 },
  { t: 12.5, x: 88, faceWorld: 1 },
  { t: 13.0, x: 88, faceWorld: -1 },
  { t: 20.5, x: 28, faceWorld: -1 },
  { t: 24.0, x: 8, faceWorld: -1 },
];

// Background C: Scarf (natural left-facing: -1)
const SCARF_KEYS: Keyframe[] = [
  { t: 0.0, x: 64, faceWorld: 1 },
  { t: 3.4, x: 86, faceWorld: 1 },
  { t: 3.8, x: 86, faceWorld: -1 },
  { t: 10.1, x: 53, faceWorld: -1 },
  { t: 13.8, x: 53, faceWorld: -1 },
  { t: 14.1, x: 53, faceWorld: 1 },
  { t: 17.2, x: 74, faceWorld: 1 },
  { t: 20.9, x: 74, faceWorld: -1 },
  { t: 24.0, x: 64, faceWorld: -1 },
];

// Background D: Walker (natural left-facing: -1)
const WALKER_KEYS: Keyframe[] = [
  { t: 0.0, x: 34, faceWorld: -1 },
  { t: 3.2, x: 14, faceWorld: -1 },
  { t: 3.6, x: 14, faceWorld: 1 },
  { t: 10.1, x: 39, faceWorld: 1 },
  { t: 13.8, x: 39, faceWorld: 1 },
  { t: 19.0, x: 82, faceWorld: 1 },
  { t: 19.4, x: 82, faceWorld: -1 },
  { t: 24.0, x: 34, faceWorld: -1 },
];

// Background E: Sweater (natural right-facing: +1) - walks steadily in background
const SWEATER_KEYS: Keyframe[] = [
  { t: 0.0, x: 89, faceWorld: -1 },
  { t: 7.5, x: 46, faceWorld: -1 },
  { t: 13.2, x: 12, faceWorld: -1 },
  { t: 13.7, x: 12, faceWorld: 1 },
  { t: 21.0, x: 66, faceWorld: 1 },
  { t: 24.0, x: 89, faceWorld: 1 },
];

interface BubbleWindow {
  start: number;
  end: number;
  speaker: StudentId;
  text: string;
}

const BUBBLE_WINDOWS: BubbleWindow[] = [
  { start: 0.4, end: 3.4, speaker: HERO_EXCHANGES[0].speakerA, text: HERO_EXCHANGES[0].question },
  { start: 3.65, end: 6.65, speaker: HERO_EXCHANGES[0].speakerB, text: HERO_EXCHANGES[0].reply },
  { start: 7.3, end: 10.3, speaker: HERO_EXCHANGES[1].speakerA, text: HERO_EXCHANGES[1].question },
  { start: 10.6, end: 13.6, speaker: HERO_EXCHANGES[1].speakerB, text: HERO_EXCHANGES[1].reply },
  { start: 14.4, end: 17.4, speaker: HERO_EXCHANGES[2].speakerA, text: HERO_EXCHANGES[2].question },
  { start: 17.7, end: 20.7, speaker: HERO_EXCHANGES[2].speakerB, text: HERO_EXCHANGES[2].reply },
];

function sampleBubble(t: number): BubbleFrame | null {
  for (const w of BUBBLE_WINDOWS) {
    if (t >= w.start && t < w.end) {
      const elapsed = t - w.start;
      const remaining = w.end - t;
      const popIn = 0.2;
      const fadeOut = 0.25;

      if (elapsed < popIn) {
        const p = elapsed / popIn;
        const e = easeInOutSine(p);
        return {
          speaker: w.speaker,
          text: w.text,
          opacity: e,
          scale: 0.9 + 0.1 * e,
          risePx: (1 - e) * 6,
        };
      }
      if (remaining < fadeOut) {
        const p = remaining / fadeOut;
        return {
          speaker: w.speaker,
          text: w.text,
          opacity: p,
          scale: 0.96 + 0.04 * p,
          risePx: (1 - p) * -3,
        };
      }
      return {
        speaker: w.speaker,
        text: w.text,
        opacity: 1,
        scale: 1,
        risePx: 0,
      };
    }
  }
  return null;
}

function sampleScene(t: number): SceneFrame {
  return {
    coat: evalTrack(t, COAT_KEYS, 1, 2.6),
    backpack: evalTrack(t, BACKPACK_KEYS, -1, 2.6),
    jacket: evalTrack(t, JACKET_KEYS, 1, 2.4),
    scarf: evalTrack(t, SCARF_KEYS, -1, 2.3),
    walker: evalTrack(t, WALKER_KEYS, -1, 2.3),
    sweater: evalTrack(t, SWEATER_KEYS, 1, 2.2),
    bubble: sampleBubble(t),
  };
}

function getEdgeSafeBubbleStyle(speakerXPct: number, env: BubbleFrame): React.CSSProperties {
  const clampedCenter = clamp(speakerXPct, 25, 75);
  const shiftPct = clampedCenter - speakerXPct;
  const tailLeftPct = clamp(50 - shiftPct * 2.2, 18, 82);

  return {
    opacity: env.opacity,
    transform: `translate(calc(-50% + ${shiftPct.toFixed(2)}%), ${env.risePx.toFixed(1)}px) scale(${env.scale.toFixed(3)})`,
    "--tail-left": `${tailLeftPct.toFixed(1)}%`,
  } as React.CSSProperties;
}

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

  const students: Array<{
    id: StudentId;
    src: string;
    layerClass: string;
    pose: WalkerFrame;
  }> = [
    // Background path (3 students)
    { id: "sweater", src: "/sprites/student-sweater.svg", layerClass: "hero-walker-outer--bg-sweater", pose: frame.sweater },
    { id: "walker", src: "/sprites/student-walker.svg", layerClass: "hero-walker-outer--bg-walker", pose: frame.walker },
    { id: "scarf", src: "/sprites/student-scarf.svg", layerClass: "hero-walker-outer--bg-scarf", pose: frame.scarf },
    // Foreground path (3 larger students)
    { id: "jacket", src: "/sprites/student-jacket.svg", layerClass: "hero-walker-outer--fg-jacket", pose: frame.jacket },
    { id: "backpack", src: "/sprites/student-backpack.svg", layerClass: "hero-walker-outer--fg-backpack", pose: frame.backpack },
    { id: "coat", src: "/sprites/student-coat.svg", layerClass: "hero-walker-outer--fg-coat", pose: frame.coat },
  ];

  return (
    <div
      ref={containerRef}
      className={`chibi-scene-card${!isAnimating ? " is-paused" : ""}`}
      role="region"
      aria-label="Animated campus courtyard scene showing six students walking along two paths and discussing scholarship deadlines, living costs, and required documents"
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

          {/* Distant campus buildings in soft grey across the wide horizon */}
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

          {/* Background courtyard terrace & path */}
          <rect x="0" y="218" width="1280" height="122" fill="#EFE6D2" />
          <rect x="0" y="218" width="1280" height="5" fill="#DFD3B8" />

          {/* Foreground courtyard promenade */}
          <path d="M0 264 Q 640 250 1280 264 L 1280 340 L 0 340 Z" fill="#FFF8EB" />
          <path d="M0 264 Q 640 250 1280 264" stroke="#E0D3B6" strokeWidth="2.5" fill="none" />
        </svg>
      </div>

      {/* Six students across two paths */}
      <div className="chibi-actors-layer">
        {students.map((s) => {
          const isSpeaking = frame.bubble?.speaker === s.id;
          return (
            <div
              key={s.id}
              className={`hero-walker-outer ${s.layerClass}${isSpeaking ? " is-speaking" : ""}`}
              style={{ left: `${s.pose.xPct.toFixed(2)}%` }}
            >
              <span className="hero-walker-shadow" aria-hidden="true" />
              <div
                className="hero-walker-inner"
                style={{
                  transform: `translateY(${s.pose.bobPx.toFixed(2)}px) scaleX(${s.pose.flipX})`,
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
              {isSpeaking && frame.bubble && (
                <div
                  className="hero-speech-bubble"
                  style={getEdgeSafeBubbleStyle(s.pose.xPct, frame.bubble)}
                  aria-live="polite"
                >
                  <span>{frame.bubble.text}</span>
                  <span className="hero-bubble-tail" aria-hidden="true" />
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* Pause / Play control (always visible so visitors can pause/resume anytime) */}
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
