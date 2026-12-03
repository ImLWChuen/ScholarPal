import React, { useEffect, useRef, useState } from "react";
import { Pause, Play } from "lucide-react";
import { HERO_EXCHANGES, HERO_LOOP_DURATION_S } from "./heroSceneConfig";

type StudentId = "coat" | "backpack" | "scarf" | "walker";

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
  // Smoothstep blended with linear (0.65 linear + 0.35 smoothstep)
  const ss = x * x * (3 - 2 * x);
  return 0.65 * x + 0.35 * ss;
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
        // Paused segment (no bob)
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
      const steps = Math.max(2, Math.abs(dist) * 0.22 * stepRate);
      const bobPx = -Math.abs(Math.sin(p * Math.PI * steps)) * 3.4 * envelope;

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

// Foreground A: Coat (natural right-facing: +1). Starts at x=24 moving right immediately!
const COAT_KEYS: Keyframe[] = [
  { t: 0.0, x: 24, faceWorld: 1 },
  { t: 3.1, x: 43, faceWorld: 1 },
  { t: 6.9, x: 43, faceWorld: 1 }, // brief conversation pause with B
  { t: 12.2, x: 14, faceWorld: -1 }, // turns left and walks to left edge
  { t: 12.7, x: 14, faceWorld: 1 }, // turns right
  { t: 19.2, x: 74, faceWorld: 1 }, // crosses courtyard
  { t: 19.7, x: 74, faceWorld: -1 },
  { t: 24.0, x: 24, faceWorld: -1 }, // returns cleanly to t=0 position
];

// Foreground B: Backpack (natural left-facing: -1). Starts at x=76 moving left immediately!
const BACKPACK_KEYS: Keyframe[] = [
  { t: 0.0, x: 76, faceWorld: -1 },
  { t: 3.2, x: 57, faceWorld: -1 },
  { t: 7.0, x: 57, faceWorld: -1 }, // brief conversation pause with A
  { t: 11.8, x: 85, faceWorld: 1 }, // turns right and walks to right edge
  { t: 12.2, x: 85, faceWorld: -1 },
  { t: 17.1, x: 63, faceWorld: -1 }, // slows to ask C
  { t: 21.0, x: 63, faceWorld: -1 },
  { t: 23.4, x: 76, faceWorld: 1 },
  { t: 24.0, x: 76, faceWorld: -1 },
];

// Background C: Scarf (natural left-facing: -1). Starts at x=64 moving right!
const SCARF_KEYS: Keyframe[] = [
  { t: 0.0, x: 64, faceWorld: 1 },
  { t: 3.4, x: 86, faceWorld: 1 },
  { t: 3.8, x: 86, faceWorld: -1 },
  { t: 10.1, x: 53, faceWorld: -1 }, // approaches D
  { t: 13.8, x: 53, faceWorld: -1 }, // brief conversation pause with D
  { t: 14.1, x: 53, faceWorld: 1 },
  { t: 17.2, x: 74, faceWorld: 1 }, // approaches B
  { t: 20.9, x: 74, faceWorld: -1 }, // replies to B
  { t: 24.0, x: 64, faceWorld: -1 },
];

// Background D: Walker (natural left-facing: -1). Starts at x=34 moving left!
const WALKER_KEYS: Keyframe[] = [
  { t: 0.0, x: 34, faceWorld: -1 },
  { t: 3.2, x: 14, faceWorld: -1 },
  { t: 3.6, x: 14, faceWorld: 1 },
  { t: 10.1, x: 39, faceWorld: 1 }, // approaches C
  { t: 13.8, x: 39, faceWorld: 1 }, // brief conversation pause with C
  { t: 19.0, x: 82, faceWorld: 1 }, // continues right
  { t: 19.4, x: 82, faceWorld: -1 },
  { t: 24.0, x: 34, faceWorld: -1 },
];

interface BubbleWindow {
  start: number;
  end: number;
  speaker: StudentId;
  text: string;
}

const BUBBLE_WINDOWS: BubbleWindow[] = [
  // Exchange 1: A asks while walking (0.4..3.4), B replies while paused (3.65..6.65)
  { start: 0.4, end: 3.4, speaker: HERO_EXCHANGES[0].speakerA, text: HERO_EXCHANGES[0].question },
  { start: 3.65, end: 6.65, speaker: HERO_EXCHANGES[0].speakerB, text: HERO_EXCHANGES[0].reply },
  // Exchange 2: C asks while walking (7.3..10.3), D replies while paused (10.6..13.6)
  { start: 7.3, end: 10.3, speaker: HERO_EXCHANGES[1].speakerA, text: HERO_EXCHANGES[1].question },
  { start: 10.6, end: 13.6, speaker: HERO_EXCHANGES[1].speakerB, text: HERO_EXCHANGES[1].reply },
  // Exchange 3: B asks while walking (14.4..17.4), C replies while paused (17.7..20.7)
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
    coat: evalTrack(t, COAT_KEYS, 1, 2.5),
    backpack: evalTrack(t, BACKPACK_KEYS, -1, 2.5),
    scarf: evalTrack(t, SCARF_KEYS, -1, 2.2),
    walker: evalTrack(t, WALKER_KEYS, -1, 2.2),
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
  const [prefersReducedMotion, setPrefersReducedMotion] = useState(false);

  const loopTimeRef = useRef(0);
  const lastTsRef = useRef<number | null>(null);

  // Reduced-motion composed still frame (t = 2.0s: Coat & Backpack mid-crossing with first question)
  const [frame, setFrame] = useState<SceneFrame>(() => sampleScene(2.0));

  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const sync = () => setPrefersReducedMotion(mq.matches);
    sync();
    mq.addEventListener?.("change", sync);
    return () => mq.removeEventListener?.("change", sync);
  }, []);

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

  const isAnimating = !isPaused && isInView && !prefersReducedMotion;

  useEffect(() => {
    if (prefersReducedMotion) {
      setFrame(sampleScene(2.0));
      return;
    }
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
  }, [isAnimating, prefersReducedMotion]);

  const students: Array<{
    id: StudentId;
    src: string;
    layerClass: string;
    pose: WalkerFrame;
  }> = [
    // Background path first (slightly smaller & higher)
    { id: "walker", src: "/sprites/student-walker.svg", layerClass: "hero-walker-outer--bg-walker", pose: frame.walker },
    { id: "scarf", src: "/sprites/student-scarf.svg", layerClass: "hero-walker-outer--bg-scarf", pose: frame.scarf },
    // Foreground path second (slightly larger & lower)
    { id: "backpack", src: "/sprites/student-backpack.svg", layerClass: "hero-walker-outer--fg-backpack", pose: frame.backpack },
    { id: "coat", src: "/sprites/student-coat.svg", layerClass: "hero-walker-outer--fg-coat", pose: frame.coat },
  ];

  return (
    <div
      ref={containerRef}
      className={`chibi-scene-card${!isAnimating ? " is-paused" : ""}`}
      role="region"
      aria-label="Animated campus courtyard scene showing four students walking along two paths and discussing scholarship deadlines, living costs, and required documents"
    >
      {/* Warm ivory, soft grey, and beige campus courtyard backdrop */}
      <div className="chibi-layer-sky" aria-hidden="true">
        <svg
          className="chibi-backdrop-svg"
          viewBox="0 0 800 500"
          preserveAspectRatio="xMidYMid slice"
        >
          <defs>
            <linearGradient id="spSkyGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#FFFDF8" />
              <stop offset="100%" stopColor="#FFF6E2" />
            </linearGradient>
          </defs>

          <rect width="800" height="500" fill="url(#spSkyGrad)" />

          {/* Distant campus buildings in soft grey */}
          <g fill="#DFDDD7">
            <rect x="44" y="148" width="224" height="170" rx="6" />
            <polygon points="32,150 156,100 280,150" fill="#CECBC3" />
            <rect x="256" y="188" width="230" height="130" rx="4" fill="#E7E5E0" />
            <rect x="520" y="168" width="220" height="150" rx="6" fill="#E2E0DA" />
            <polygon points="508,170 630,122 752,170" fill="#D2CFC7" />
          </g>
          <g fill="#F8F6F1">
            <rect x="76" y="180" width="28" height="42" rx="4" />
            <rect x="142" y="180" width="28" height="42" rx="4" />
            <rect x="208" y="180" width="28" height="42" rx="4" />
            <rect x="292" y="214" width="24" height="36" rx="3" />
            <rect x="348" y="214" width="24" height="36" rx="3" />
            <rect x="404" y="214" width="24" height="36" rx="3" />
            <rect x="556" y="198" width="28" height="42" rx="4" />
            <rect x="616" y="198" width="28" height="42" rx="4" />
            <rect x="676" y="198" width="28" height="42" rx="4" />
          </g>

          {/* Subtle golden-yellow campus banner/accents */}
          <rect x="148" y="120" width="16" height="16" rx="8" fill="#FFC72C" opacity="0.85" />
          <rect x="622" y="140" width="16" height="16" rx="8" fill="#FFC72C" opacity="0.85" />

          {/* Background courtyard terrace & path */}
          <rect x="0" y="308" width="800" height="192" fill="#EFE6D2" />
          <rect x="0" y="308" width="800" height="6" fill="#DFD3B8" />

          {/* Foreground courtyard path */}
          <path d="M0 374 Q 400 360 800 374 L 800 500 L 0 500 Z" fill="#FFF8EB" />
          <path d="M0 374 Q 400 360 800 374" stroke="#E0D3B6" strokeWidth="3" fill="none" />
        </svg>
      </div>

      {/* Four students across two paths (no noticeboard) */}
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

      {/* Pause / Play control */}
      {!prefersReducedMotion && (
        <button
          type="button"
          className="chibi-playback-btn"
          onClick={() => setIsPaused((p) => !p)}
          aria-label={isPaused ? "Play campus scene animation" : "Pause campus scene animation"}
          title={isPaused ? "Play animation" : "Pause animation"}
        >
          {isPaused ? <Play size={14} strokeWidth={2.2} /> : <Pause size={14} strokeWidth={2.2} />}
        </button>
      )}
    </div>
  );
};
