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
  /** Smoothly interpolated horizontal scale (-1..1) for natural turnarounds */
  flipX: number;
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
        // Smoothly interpolate horizontal flip during turnarounds with a subtle pivot bob
        const startFlip = a.faceWorld === naturalDir ? 1 : -1;
        const endFlip = b.faceWorld === naturalDir ? 1 : -1;
        const turnProgress = easeInOutSine(p);
        const flipX = startFlip === endFlip ? startFlip : startFlip + (endFlip - startFlip) * turnProgress;
        const turnBob = startFlip === endFlip ? 0 : -Math.sin(Math.PI * p) * 2.0;
        return {
          xPct: a.x,
          flipX,
          bobPx: turnBob,
        };
      }

      const xPct = a.x + dist * smoothCruise(p);
      const moveDir: 1 | -1 = dist > 0 ? 1 : -1;
      const envelope = Math.min(1, Math.sin(Math.PI * p) * 2.4);
      // Silky sinusoidal bob (~3px) so walking feels smooth and gentle
      const steps = Math.max(2, Math.abs(dist) * 0.16 * stepRate);
      const bobPx = -((1 - Math.cos(p * Math.PI * steps * 2)) * 0.5) * 3.0 * envelope;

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
      { t: 24.45, x: 21, faceWorld: -1 },
      { t: 44, x: 11, faceWorld: -1 },
      { t: 54, x: 11, faceWorld: -1 },
      { t: 54.45, x: 11, faceWorld: 1 },
      { t: 66, x: 18, faceWorld: 1 },
      { t: 66.45, x: 18, faceWorld: -1 },
      { t: 71.55, x: 11, faceWorld: -1 },
      { t: 72, x: 11, faceWorld: 1 },
    ],
  },
  coat: {
    natural: 1,
    keys: [
      { t: 0, x: 30, faceWorld: 1 },
      { t: 14, x: 41, faceWorld: 1 },
      { t: 23, x: 41, faceWorld: 1 },
      { t: 23.45, x: 41, faceWorld: -1 },
      { t: 42, x: 30, faceWorld: -1 },
      { t: 52, x: 30, faceWorld: -1 },
      { t: 52.45, x: 30, faceWorld: 1 },
      { t: 64, x: 39, faceWorld: 1 },
      { t: 64.45, x: 39, faceWorld: -1 },
      { t: 71.55, x: 30, faceWorld: -1 },
      { t: 72, x: 30, faceWorld: 1 },
    ],
  },
  backpack: {
    natural: -1,
    keys: [
      { t: 0, x: 60, faceWorld: -1 },
      { t: 15, x: 49, faceWorld: -1 },
      { t: 24, x: 49, faceWorld: -1 },
      { t: 24.45, x: 49, faceWorld: 1 },
      { t: 45, x: 60, faceWorld: 1 },
      { t: 54, x: 60, faceWorld: 1 },
      { t: 54.45, x: 60, faceWorld: -1 },
      { t: 65, x: 51, faceWorld: -1 },
      { t: 65.45, x: 51, faceWorld: 1 },
      { t: 71.55, x: 60, faceWorld: 1 },
      { t: 72, x: 60, faceWorld: -1 },
    ],
  },
  navyHoodie: {
    natural: 1,
    keys: [
      { t: 0, x: 69, faceWorld: 1 },
      { t: 18, x: 79, faceWorld: 1 },
      { t: 28, x: 79, faceWorld: 1 },
      { t: 28.45, x: 79, faceWorld: -1 },
      { t: 48, x: 69, faceWorld: -1 },
      { t: 58, x: 69, faceWorld: -1 },
      { t: 58.45, x: 69, faceWorld: 1 },
      { t: 72, x: 69, faceWorld: 1 },
    ],
  },
  headphones: {
    natural: -1,
    keys: [
      { t: 0, x: 95, faceWorld: -1 },
      { t: 17, x: 86, faceWorld: -1 },
      { t: 29, x: 86, faceWorld: -1 },
      { t: 29.45, x: 86, faceWorld: 1 },
      { t: 50, x: 95, faceWorld: 1 },
      { t: 60, x: 95, faceWorld: 1 },
      { t: 60.45, x: 95, faceWorld: -1 },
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
      { t: 29.45, x: 16, faceWorld: -1 },
      { t: 51, x: 6, faceWorld: -1 },
      { t: 62, x: 6, faceWorld: -1 },
      { t: 62.45, x: 6, faceWorld: 1 },
      { t: 72, x: 6, faceWorld: 1 },
    ],
  },
  walker: {
    natural: -1,
    keys: [
      { t: 0, x: 36, faceWorld: -1 },
      { t: 18, x: 25, faceWorld: -1 },
      { t: 29, x: 25, faceWorld: -1 },
      { t: 29.45, x: 25, faceWorld: 1 },
      { t: 52, x: 36, faceWorld: 1 },
      { t: 62, x: 36, faceWorld: 1 },
      { t: 62.45, x: 36, faceWorld: -1 },
      { t: 72, x: 36, faceWorld: -1 },
    ],
  },
  whitePack: {
    natural: -1,
    keys: [
      { t: 0, x: 45, faceWorld: 1 },
      { t: 20, x: 55, faceWorld: 1 },
      { t: 30, x: 55, faceWorld: 1 },
      { t: 30.45, x: 55, faceWorld: -1 },
      { t: 53, x: 45, faceWorld: -1 },
      { t: 63, x: 45, faceWorld: -1 },
      { t: 63.45, x: 45, faceWorld: 1 },
      { t: 72, x: 45, faceWorld: 1 },
    ],
  },
  sweater: {
    natural: 1,
    keys: [
      { t: 0, x: 64, faceWorld: 1 },
      { t: 16, x: 74, faceWorld: 1 },
      { t: 26, x: 74, faceWorld: 1 },
      { t: 26.45, x: 74, faceWorld: -1 },
      { t: 47, x: 64, faceWorld: -1 },
      { t: 58, x: 64, faceWorld: -1 },
      { t: 58.45, x: 64, faceWorld: 1 },
      { t: 72, x: 64, faceWorld: 1 },
    ],
  },
  scarf: {
    natural: -1,
    keys: [
      { t: 0, x: 93, faceWorld: -1 },
      { t: 16, x: 83, faceWorld: -1 },
      { t: 26, x: 83, faceWorld: -1 },
      { t: 26.45, x: 83, faceWorld: 1 },
      { t: 49, x: 93, faceWorld: 1 },
      { t: 59, x: 93, faceWorld: 1 },
      { t: 59.45, x: 93, faceWorld: -1 },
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
      {/* Custom ScholarPal university campus backdrop (ivory, soft grey, sage-olive, golden yellow — no orange) */}
      <div className="chibi-layer-sky" aria-hidden="true">
        <svg
          className="chibi-backdrop-svg"
          viewBox="0 0 1280 340"
          preserveAspectRatio="xMidYMid slice"
        >
          <defs>
            <linearGradient id="spCampusSky" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#FFF8EB" />
              <stop offset="55%" stopColor="#FAF1DC" />
              <stop offset="100%" stopColor="#F2E5C6" />
            </linearGradient>
            <linearGradient id="spCourtyardPath" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#FFFDF8" />
              <stop offset="100%" stopColor="#F5ECD7" />
            </linearGradient>
          </defs>

          {/* Soft ivory sky */}
          <rect width="1280" height="340" fill="url(#spCampusSky)" />

          {/* Subtle cream clouds */}
          <g fill="#FFFDF8" opacity="0.88">
            <path d="M190 66 Q 214 44 252 54 Q 278 36 312 56 Q 336 58 340 72 Z" />
            <path d="M890 74 Q 914 54 948 62 Q 974 44 1004 64 Q 1028 66 1032 78 Z" />
          </g>

          {/* Distant rolling campus lawn hills in soft sage-grey */}
          <path d="M0 196 Q 280 148 560 184 Q 920 210 1280 162 L 1280 232 L 0 232 Z" fill="#E3E6D8" />

          {/* Central University Hall & Clock Tower (soft grey, ivory, stone, golden clock) */}
          <g>
            {/* Left & Right academic wings */}
            <rect x="332" y="126" width="196" height="96" rx="4" fill="#E6E3DC" />
            <polygon points="322,128 430,92 538,128" fill="#C9C3B4" />
            <rect x="752" y="126" width="196" height="96" rx="4" fill="#E6E3DC" />
            <polygon points="742,128 850,92 958,128" fill="#C9C3B4" />

            {/* Central university portico & clock tower */}
            <rect x="520" y="96" width="240" height="126" rx="4" fill="#ECE9E2" />
            <rect x="606" y="42" width="68" height="62" rx="4" fill="#DFDBD2" />
            <polygon points="596,44 640,14 684,44" fill="#9E937D" />
            {/* Pediment */}
            <polygon points="508,98 640,56 772,98" fill="#B5AC98" />
            {/* Golden clock / crest medallion */}
            <circle cx="640" cy="66" r="11" fill="#FFC72C" stroke="#5A4E38" strokeWidth="2" />
            <path d="M640 60 V 66 H 645" stroke="#0C0B08" strokeWidth="1.8" strokeLinecap="round" fill="none" />

            {/* University arched & tall windows */}
            <g fill="#FFFDF8" stroke="#D1CCC0" strokeWidth="1.5">
              <rect x="358" y="146" width="24" height="38" rx="12" />
              <rect x="404" y="146" width="24" height="38" rx="12" />
              <rect x="450" y="146" width="24" height="38" rx="12" />
              <rect x="786" y="146" width="24" height="38" rx="12" />
              <rect x="832" y="146" width="24" height="38" rx="12" />
              <rect x="878" y="146" width="24" height="38" rx="12" />
              <rect x="546" y="124" width="24" height="42" rx="12" />
              <rect x="590" y="124" width="24" height="42" rx="12" />
              <rect x="666" y="124" width="24" height="42" rx="12" />
              <rect x="710" y="124" width="24" height="42" rx="12" />
            </g>
            {/* Entrance archway */}
            <path d="M622 222 V 172 A 18 18 0 0 1 658 172 V 222 Z" fill="#7D725D" />
          </g>

          {/* Left-side campus trees (sage-olive & golden yellow) */}
          <g>
            <rect x="86" y="140" width="12" height="86" rx="4" fill="#6E5D44" />
            <ellipse cx="92" cy="112" rx="54" ry="44" fill="#B6C38E" />
            <ellipse cx="70" cy="126" rx="34" ry="28" fill="#C9D3A6" />

            <rect x="174" y="154" width="10" height="72" rx="4" fill="#6E5D44" />
            <ellipse cx="179" cy="134" rx="40" ry="34" fill="#F2C84B" opacity="0.9" />
            <ellipse cx="194" cy="144" rx="26" ry="22" fill="#FFD65A" opacity="0.85" />
          </g>

          {/* Right-side campus trees (sage-olive & golden yellow) */}
          <g>
            <rect x="1182" y="138" width="12" height="88" rx="4" fill="#6E5D44" />
            <ellipse cx="1188" cy="110" rx="56" ry="46" fill="#B6C38E" />
            <ellipse cx="1210" cy="126" rx="34" ry="28" fill="#9FAD74" />

            <rect x="1096" y="156" width="10" height="70" rx="4" fill="#6E5D44" />
            <ellipse cx="1101" cy="136" rx="42" ry="34" fill="#F2C84B" opacity="0.9" />
            <ellipse cx="1084" cy="146" rx="26" ry="22" fill="#C7D2A2" />
          </g>

          {/* Background courtyard terrace */}
          <rect x="0" y="218" width="1280" height="122" fill="#EFE6D2" />
          <rect x="0" y="218" width="1280" height="5" fill="#DDD0B4" />

          {/* Foreground ivory courtyard promenade */}
          <path d="M0 264 Q 640 250 1280 264 L 1280 340 L 0 340 Z" fill="url(#spCourtyardPath)" />
          <path d="M0 264 Q 640 250 1280 264" stroke="#DDD0B4" strokeWidth="2.5" fill="none" />

          {/* Side framing leaves in ScholarPal sage-olive, warm gold, and stone */}
          <g>
            <ellipse cx="28" cy="318" rx="36" ry="14" transform="rotate(-28 28 318)" fill="#9FAD74" />
            <ellipse cx="74" cy="328" rx="28" ry="12" transform="rotate(16 74 328)" fill="#F2C84B" />
            <ellipse cx="8" cy="296" rx="22" ry="9" transform="rotate(-60 8 296)" fill="#B6C38E" />

            <ellipse cx="1252" cy="318" rx="36" ry="14" transform="rotate(28 1252 318)" fill="#9FAD74" />
            <ellipse cx="1206" cy="328" rx="28" ry="12" transform="rotate(-16 1206 328)" fill="#F2C84B" />
            <ellipse cx="1272" cy="296" rx="22" ry="9" transform="rotate(60 1272 296)" fill="#B6C38E" />
          </g>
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
