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
  | "whitePack"
  | "denim"
  | "tote"
  | "cardigan"
  | "plaid"
  | "trench"
  | "skirtBag"
  | "tealTee"
  | "yellowCoat2"
  | "bucket"
  | "vestTote";

interface Keyframe {
  t: number;
  x: number;
  faceWorld: 1 | -1;
}

interface WalkerFrame {
  xPct: number;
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
  stepRate = 0.95,
): WalkerFrame {
  for (let i = 0; i < keys.length - 1; i++) {
    const a = keys[i];
    const b = keys[i + 1];
    if (t >= a.t && t <= b.t) {
      const span = Math.max(0.001, b.t - a.t);
      const p = (t - a.t) / span;
      const dist = b.x - a.x;

      if (Math.abs(dist) < 0.05) {
        const startFlip = a.faceWorld === naturalDir ? 1 : -1;
        const endFlip = b.faceWorld === naturalDir ? 1 : -1;
        const turnProgress = easeInOutSine(p);
        const flipX =
          startFlip === endFlip
            ? startFlip
            : startFlip + (endFlip - startFlip) * turnProgress;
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

/** Helper to generate a clean non-overlapping patrol track within [xMin, xMax] over 54s. */
function makePatrolKeys(
  xMin: number,
  xMax: number,
  startLeft: boolean,
  phaseOffset: number,
): Keyframe[] {
  const a = startLeft ? xMin : xMax;
  const b = startLeft ? xMax : xMin;
  const dir1: 1 | -1 = startLeft ? 1 : -1;
  const dir2: 1 | -1 = startLeft ? -1 : 1;
  const off = phaseOffset * 0.75;
  const t1 = 12 + off;
  const t2 = 18 + off;
  const t3 = 34.5 + off;
  const t4 = 41 + off;
  return [
    { t: 0, x: a, faceWorld: dir1 },
    { t: t1, x: b, faceWorld: dir1 },
    { t: t2, x: b, faceWorld: dir1 },
    { t: t2 + 0.45, x: b, faceWorld: dir2 },
    { t: t3, x: a, faceWorld: dir2 },
    { t: t4, x: a, faceWorld: dir2 },
    { t: t4 + 0.45, x: a, faceWorld: dir1 },
    { t: 54, x: a, faceWorld: dir1 },
  ];
}

const TRACKS: Record<StudentId, { natural: 1 | -1; keys: Keyframe[] }> = {
  // 10 Foreground characters across 5%..95% (9% slots, staggered phases)
  jacket:      { natural: 1,  keys: makePatrolKeys(5, 11, true, 0) },
  denim:       { natural: 1,  keys: makePatrolKeys(14, 21, false, 2) },
  coat:        { natural: 1,  keys: makePatrolKeys(24, 31, true, 1) },
  tote:        { natural: -1, keys: makePatrolKeys(34, 41, false, 3) },
  backpack:    { natural: -1, keys: makePatrolKeys(44, 51, false, 0) },
  cardigan:    { natural: 1,  keys: makePatrolKeys(54, 61, true, 2) },
  navyHoodie:  { natural: 1,  keys: makePatrolKeys(64, 71, false, 1) },
  plaid:       { natural: -1, keys: makePatrolKeys(74, 81, true, 3) },
  bucket:      { natural: 1,  keys: makePatrolKeys(84, 90, false, 1) },
  headphones:  { natural: -1, keys: makePatrolKeys(92, 97, false, 2) },

  // 10 Background characters staggered in-between across 3%..96%
  yellowScarf: { natural: -1, keys: makePatrolKeys(3, 9, true, 2) },
  trench:      { natural: 1,  keys: makePatrolKeys(12, 18, false, 0) },
  walker:      { natural: -1, keys: makePatrolKeys(21, 28, false, 3) },
  skirtBag:    { natural: 1,  keys: makePatrolKeys(31, 38, true, 1) },
  whitePack:   { natural: -1, keys: makePatrolKeys(41, 48, true, 2) },
  tealTee:     { natural: -1, keys: makePatrolKeys(51, 58, false, 0) },
  sweater:     { natural: 1,  keys: makePatrolKeys(61, 68, true, 3) },
  yellowCoat2: { natural: -1, keys: makePatrolKeys(71, 78, false, 1) },
  vestTote:    { natural: -1, keys: makePatrolKeys(81, 88, true, 2) },
  scarf:       { natural: -1, keys: makePatrolKeys(90, 96, false, 0) },
};

interface BubbleWindow {
  start: number;
  end: number;
  speaker: StudentId;
  text: string;
}

const BUBBLE_WINDOWS: BubbleWindow[] = [
  // Stream A (left & center — varied Malaysian scholarship discovery exchanges)
  { start: 0.6, end: 4.4, speaker: HERO_EXCHANGES[0].speakerA, text: HERO_EXCHANGES[0].question },
  { start: 4.8, end: 8.6, speaker: HERO_EXCHANGES[0].speakerB, text: HERO_EXCHANGES[0].reply },
  { start: 9.8, end: 13.6, speaker: "denim", text: "Is this open to first-year students?" },
  { start: 14.0, end: 17.8, speaker: "tote", text: "Yes, check the eligibility tab." },
  { start: 19.2, end: 23.0, speaker: HERO_EXCHANGES[3].speakerA, text: HERO_EXCHANGES[3].question },
  { start: 23.4, end: 27.2, speaker: HERO_EXCHANGES[3].speakerB, text: HERO_EXCHANGES[3].reply },
  { start: 28.6, end: 32.4, speaker: HERO_EXCHANGES[4].speakerA, text: HERO_EXCHANGES[4].question },
  { start: 32.8, end: 36.6, speaker: HERO_EXCHANGES[4].speakerB, text: HERO_EXCHANGES[4].reply },
  { start: 38.0, end: 41.8, speaker: "trench", text: "Can I apply for two awards?" },
  { start: 42.2, end: 46.0, speaker: "cardigan", text: "Check if the bond allows it." },
  { start: 47.4, end: 51.2, speaker: "jacket", text: "Is MUET or IELTS required?" },
  { start: 51.4, end: 53.8, speaker: "coat", text: "Band 4+ is listed here." },

  // Stream B (right side — staggered concurrent scholarship Q&As)
  { start: 2.0, end: 5.8, speaker: HERO_EXCHANGES[1].speakerA, text: HERO_EXCHANGES[1].question },
  { start: 6.2, end: 10.0, speaker: HERO_EXCHANGES[1].speakerB, text: HERO_EXCHANGES[1].reply },
  { start: 11.4, end: 15.2, speaker: "plaid", text: "Do I need a referee letter?" },
  { start: 15.6, end: 19.4, speaker: "vestTote", text: "One academic reference is needed." },
  { start: 20.8, end: 24.6, speaker: HERO_EXCHANGES[2].speakerA, text: HERO_EXCHANGES[2].question },
  { start: 25.0, end: 28.8, speaker: HERO_EXCHANGES[2].speakerB, text: HERO_EXCHANGES[2].reply },
  { start: 30.2, end: 34.0, speaker: "yellowCoat2", text: "When are interviews held?" },
  { start: 34.4, end: 38.2, speaker: "bucket", text: "Usually two weeks after closing." },
  { start: 39.6, end: 43.4, speaker: "tealTee", text: "Does it cover hostel fees?" },
  { start: 43.8, end: 47.6, speaker: "skirtBag", text: "Monthly allowance is included." },
  { start: 49.0, end: 52.8, speaker: "headphones", text: "Are foundation students eligible?" },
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
    poses[id] = evalTrack(t, tr.keys, tr.natural, 0.95);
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
  aspect: string;
  row: "fg" | "bg";
  z: number;
  bottomPct: number;
  heightPct: number;
  bubbleBottomPct: number;
  mobileTrim?: boolean;
}> = [
  // Background 10
  { id: "yellowScarf", src: "/sprites/student-yellow-scarf.svg", aspect: "145 / 363", row: "bg", z: 1,  bottomPct: 19, heightPct: 54, bubbleBottomPct: 75, mobileTrim: true },
  { id: "trench",      src: "/sprites/student-trench.svg",       aspect: "159 / 420", row: "bg", z: 2,  bottomPct: 18, heightPct: 56, bubbleBottomPct: 76 },
  { id: "walker",      src: "/sprites/student-walker.svg",       aspect: "227 / 383", row: "bg", z: 3,  bottomPct: 19, heightPct: 55, bubbleBottomPct: 76 },
  { id: "skirtBag",    src: "/sprites/student-skirt-bag.svg",    aspect: "156 / 394", row: "bg", z: 4,  bottomPct: 18, heightPct: 55, bubbleBottomPct: 75, mobileTrim: true },
  { id: "whitePack",   src: "/sprites/student-white-pack.svg",   aspect: "150 / 359", row: "bg", z: 5,  bottomPct: 19, heightPct: 54, bubbleBottomPct: 75 },
  { id: "tealTee",     src: "/sprites/student-teal-tee.svg",     aspect: "160 / 421", row: "bg", z: 6,  bottomPct: 18, heightPct: 56, bubbleBottomPct: 76, mobileTrim: true },
  { id: "sweater",     src: "/sprites/student-sweater.svg",      aspect: "103 / 334", row: "bg", z: 7,  bottomPct: 19, heightPct: 53, bubbleBottomPct: 74 },
  { id: "yellowCoat2", src: "/sprites/student-yellow-coat2.svg", aspect: "146 / 387", row: "bg", z: 8,  bottomPct: 18, heightPct: 55, bubbleBottomPct: 75, mobileTrim: true },
  { id: "vestTote",    src: "/sprites/student-vest-tote.svg",    aspect: "129 / 412", row: "bg", z: 9,  bottomPct: 19, heightPct: 55, bubbleBottomPct: 76 },
  { id: "scarf",       src: "/sprites/student-scarf.svg",        aspect: "136 / 371", row: "bg", z: 10, bottomPct: 18, heightPct: 55, bubbleBottomPct: 75 },
  // Foreground 10
  { id: "jacket",      src: "/sprites/student-jacket.svg",       aspect: "111 / 376", row: "fg", z: 11, bottomPct: 6,  heightPct: 64, bubbleBottomPct: 72 },
  { id: "denim",       src: "/sprites/student-denim.svg",        aspect: "151 / 422", row: "fg", z: 12, bottomPct: 5,  heightPct: 66, bubbleBottomPct: 73, mobileTrim: true },
  { id: "coat",        src: "/sprites/student-coat.svg",         aspect: "135 / 371", row: "fg", z: 13, bottomPct: 6,  heightPct: 65, bubbleBottomPct: 73 },
  { id: "tote",        src: "/sprites/student-tote.svg",         aspect: "133 / 391", row: "fg", z: 14, bottomPct: 5,  heightPct: 64, bubbleBottomPct: 72 },
  { id: "backpack",    src: "/sprites/student-backpack.svg",     aspect: "157 / 361", row: "fg", z: 15, bottomPct: 6,  heightPct: 64, bubbleBottomPct: 72 },
  { id: "cardigan",    src: "/sprites/student-cardigan.svg",     aspect: "156 / 395", row: "fg", z: 16, bottomPct: 5,  heightPct: 65, bubbleBottomPct: 72, mobileTrim: true },
  { id: "navyHoodie",  src: "/sprites/student-navy-hoodie.svg",  aspect: "157 / 362", row: "fg", z: 17, bottomPct: 6,  heightPct: 64, bubbleBottomPct: 72 },
  { id: "plaid",       src: "/sprites/student-plaid.svg",        aspect: "156 / 422", row: "fg", z: 18, bottomPct: 5,  heightPct: 66, bubbleBottomPct: 73 },
  { id: "bucket",      src: "/sprites/student-bucket.svg",       aspect: "168 / 413", row: "fg", z: 19, bottomPct: 6,  heightPct: 64, bubbleBottomPct: 72, mobileTrim: true },
  { id: "headphones",  src: "/sprites/student-headphones.svg",   aspect: "141 / 361", row: "fg", z: 20, bottomPct: 5,  heightPct: 65, bubbleBottomPct: 72 },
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
      aria-label="Animated campus promenade showing twenty students strolling and discussing scholarship deadlines, eligibility, living costs, and funding"
    >
      {/* Subtle warm ivory-to-gold gradient with faint student/scholarship line-art decals */}
      <div className="chibi-layer-sky" aria-hidden="true">
        <svg className="chibi-backdrop-svg" width="100%" height="100%">
          <defs>
            <linearGradient id="spSubtleGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#FFF8EB" />
              <stop offset="55%" stopColor="#FFF2D6" />
              <stop offset="100%" stopColor="#FCE9BE" />
            </linearGradient>
            <pattern
              id="spDecalsPattern"
              width="240"
              height="180"
              patternUnits="userSpaceOnUse"
            >
              <g
                fill="none"
                stroke="#C99616"
                strokeWidth="1.5"
                strokeLinecap="round"
                strokeLinejoin="round"
                opacity="0.16"
              >
                {/* Backpack with star */}
                <g transform="translate(22 24) rotate(-8)">
                  <rect x="0" y="6" width="28" height="34" rx="10" />
                  <path d="M8 6 V 2 A 6 6 0 0 1 20 2 V 6" />
                  <rect x="6" y="23" width="16" height="12" rx="3" />
                  <polygon points="14,10 15.6,13.4 19.3,13.9 16.6,16.5 17.3,20.2 14,18.4 10.7,20.2 11.4,16.5 8.7,13.9 12.4,13.4" />
                </g>
                {/* Spiral notebook */}
                <g transform="translate(88 18) rotate(14)">
                  <rect x="0" y="0" width="24" height="30" rx="3" />
                  <path d="M5 7 H 19 M5 13 H 19 M5 19 H 14" />
                  <path d="M-2 5 H 2 M-2 11 H 2 M-2 17 H 2 M-2 23 H 2" />
                </g>
                {/* Award ribbon */}
                <g transform="translate(154 22) rotate(-12)">
                  <circle cx="12" cy="12" r="10" />
                  <path d="M12 7 V 17 M10 9 L 12 7" />
                  <path d="M7 20 L 4 32 L 10 28 L 12 33 M17 20 L 20 32 L 14 28 L 12 33" />
                </g>
                {/* Pen */}
                <g transform="translate(204 34) rotate(32)">
                  <rect x="0" y="0" width="7" height="28" rx="2" />
                  <polygon points="0,28 7,28 3.5,35" />
                </g>
                {/* Graduation cap */}
                <g transform="translate(46 98) rotate(10)">
                  <polygon points="18,0 36,9 18,18 0,9" />
                  <path d="M7 13 V 22 Q 18 27 29 22 V 13" />
                  <path d="M33 11 V 22" />
                </g>
                {/* Envelope */}
                <g transform="translate(116 96) rotate(-14)">
                  <rect x="0" y="0" width="30" height="20" rx="3" />
                  <path d="M1 2 L 15 12 L 29 2" />
                </g>
                {/* Open book */}
                <g transform="translate(178 102) rotate(16)">
                  <path d="M0 4 Q 9 0 18 5 Q 27 0 36 4 V 24 Q 27 20 18 25 Q 9 20 0 24 Z" />
                  <path d="M18 5 V 25" />
                </g>
                {/* Paperclips & tiny stars */}
                <path d="M16 142 A 4 4 0 0 1 24 142 V 154 A 3 3 0 0 1 18 154 V 144" />
                <path d="M94 148 L 96 153 L 101 153 L 97 156 L 98 161 L 94 158 L 90 161 L 91 156 L 87 153 L 92 153 Z" />
                <path d="M214 146 A 4 4 0 0 1 222 146 V 158 A 3 3 0 0 1 216 158 V 148" />
              </g>
            </pattern>
          </defs>
          <rect width="100%" height="100%" fill="url(#spSubtleGrad)" />
          <rect width="100%" height="100%" fill="url(#spDecalsPattern)" />
        </svg>
      </div>

      {/* Twenty students across two depth-ordered paths */}
      <div className="chibi-actors-layer">
        {STUDENT_LAYERS.map((s) => {
          const pose = frame.poses[s.id];
          return (
            <div
              key={s.id}
              className={`hero-walker-outer${s.mobileTrim ? " hero-walker-outer--mobile-trim" : ""}`}
              style={{
                left: `${pose.xPct.toFixed(2)}%`,
                bottom: `${s.bottomPct}%`,
                height: `${s.heightPct}%`,
                aspectRatio: s.aspect,
                zIndex: s.z,
              }}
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

      {/* Dedicated top speech-bubble overlay layer */}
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
