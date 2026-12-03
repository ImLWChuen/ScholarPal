import React, { useCallback, useEffect, useRef, useState } from "react";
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
  key: string;
  speaker: StudentId;
  text: string;
  opacity: number;
  scale: number;
  risePx: number;
}

interface ActiveBubbleMeta {
  key: string;
  speaker: StudentId;
  text: string;
  bottomPct: number;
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

function makePatrolKeys(
  xMin: number,
  xMax: number,
  startLeft: boolean,
  _phaseOffset: number,
): Keyframe[] {
  const a = startLeft ? xMin : xMax;
  const b = startLeft ? xMax : xMin;
  const dir1: 1 | -1 = startLeft ? 1 : -1;
  const dir2: 1 | -1 = startLeft ? -1 : 1;
  // Continuous round-trip with only a brief 0.45s turnaround at each end (zero long pauses)
  return [
    { t: 0.0, x: a, faceWorld: dir1 },
    { t: 13.05, x: b, faceWorld: dir1 },
    { t: 13.5, x: b, faceWorld: dir2 },
    { t: 26.55, x: a, faceWorld: dir2 },
    { t: 27.0, x: a, faceWorld: dir1 },
    { t: 40.05, x: b, faceWorld: dir1 },
    { t: 40.5, x: b, faceWorld: dir2 },
    { t: 53.55, x: a, faceWorld: dir2 },
    { t: 54.0, x: a, faceWorld: dir1 },
  ];
}

const TRACKS: Record<StudentId, { natural: 1 | -1; keys: Keyframe[] }> = {
  // 10 Foreground characters across 5%..95%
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

  // 10 Background characters across 3%..96%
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
  for (let i = 0; i < BUBBLE_WINDOWS.length; i++) {
    const w = BUBBLE_WINDOWS[i];
    if (t >= w.start && t < w.end) {
      const elapsed = t - w.start;
      const remaining = w.end - t;
      const popIn = 0.28;
      const fadeOut = 0.35;
      const key = `${i}-${w.speaker}`;

      if (elapsed < popIn) {
        const e = easeInOutSine(elapsed / popIn);
        active.push({
          key,
          speaker: w.speaker,
          text: w.text,
          opacity: e,
          scale: 0.92 + 0.08 * e,
          risePx: (1 - e) * 6,
        });
      } else if (remaining < fadeOut) {
        const p = remaining / fadeOut;
        active.push({
          key,
          speaker: w.speaker,
          text: w.text,
          opacity: p,
          scale: 0.96 + 0.04 * p,
          risePx: (1 - p) * -3,
        });
      } else {
        active.push({
          key,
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

const STUDENT_LAYERS: Array<{
  id: StudentId;
  src: string;
  aspect: string;
  z: number;
  bottomPct: number;
  heightPct: number;
  bubbleBottomPct: number;
  mobileTrim?: boolean;
}> = [
  // Level 1: Background 10
  { id: "yellowScarf", src: "/sprites/student-yellow-scarf.svg", aspect: "145 / 363", z: 1,  bottomPct: 29, heightPct: 48, bubbleBottomPct: 79, mobileTrim: true },
  { id: "trench",      src: "/sprites/student-trench.svg",       aspect: "159 / 420", z: 2,  bottomPct: 28, heightPct: 50, bubbleBottomPct: 80 },
  { id: "walker",      src: "/sprites/student-walker.svg",       aspect: "227 / 383", z: 3,  bottomPct: 29, heightPct: 49, bubbleBottomPct: 80 },
  { id: "skirtBag",    src: "/sprites/student-skirt-bag.svg",    aspect: "156 / 394", z: 4,  bottomPct: 28, heightPct: 49, bubbleBottomPct: 79, mobileTrim: true },
  { id: "whitePack",   src: "/sprites/student-white-pack.svg",   aspect: "150 / 359", z: 5,  bottomPct: 29, heightPct: 48, bubbleBottomPct: 79 },
  { id: "tealTee",     src: "/sprites/student-teal-tee.svg",     aspect: "160 / 421", z: 6,  bottomPct: 28, heightPct: 50, bubbleBottomPct: 80, mobileTrim: true },
  { id: "sweater",     src: "/sprites/student-sweater.svg",      aspect: "103 / 334", z: 7,  bottomPct: 29, heightPct: 47, bubbleBottomPct: 78 },
  { id: "yellowCoat2", src: "/sprites/student-yellow-coat2.svg", aspect: "146 / 387", z: 8,  bottomPct: 28, heightPct: 49, bubbleBottomPct: 79, mobileTrim: true },
  { id: "vestTote",    src: "/sprites/student-vest-tote.svg",    aspect: "129 / 412", z: 9,  bottomPct: 29, heightPct: 49, bubbleBottomPct: 80 },
  { id: "scarf",       src: "/sprites/student-scarf.svg",        aspect: "136 / 371", z: 10, bottomPct: 28, heightPct: 49, bubbleBottomPct: 79 },
  // Level 2: Foreground 10
  { id: "jacket",      src: "/sprites/student-jacket.svg",       aspect: "111 / 376", z: 11, bottomPct: 3,   heightPct: 58, bubbleBottomPct: 63 },
  { id: "denim",       src: "/sprites/student-denim.svg",        aspect: "151 / 422", z: 12, bottomPct: 2.5, heightPct: 60, bubbleBottomPct: 64, mobileTrim: true },
  { id: "coat",        src: "/sprites/student-coat.svg",         aspect: "135 / 371", z: 13, bottomPct: 3,   heightPct: 59, bubbleBottomPct: 64 },
  { id: "tote",        src: "/sprites/student-tote.svg",         aspect: "133 / 391", z: 14, bottomPct: 2.5, heightPct: 58, bubbleBottomPct: 63 },
  { id: "backpack",    src: "/sprites/student-backpack.svg",     aspect: "157 / 361", z: 15, bottomPct: 3,   heightPct: 58, bubbleBottomPct: 63 },
  { id: "cardigan",    src: "/sprites/student-cardigan.svg",     aspect: "156 / 395", z: 16, bottomPct: 2.5, heightPct: 59, bubbleBottomPct: 63, mobileTrim: true },
  { id: "navyHoodie",  src: "/sprites/student-navy-hoodie.svg",  aspect: "157 / 362", z: 17, bottomPct: 3,   heightPct: 58, bubbleBottomPct: 63 },
  { id: "plaid",       src: "/sprites/student-plaid.svg",        aspect: "156 / 422", z: 18, bottomPct: 2.5, heightPct: 60, bubbleBottomPct: 64 },
  { id: "bucket",      src: "/sprites/student-bucket.svg",       aspect: "168 / 413", z: 19, bottomPct: 3,   heightPct: 58, bubbleBottomPct: 63, mobileTrim: true },
  { id: "headphones",  src: "/sprites/student-headphones.svg",   aspect: "141 / 361", z: 20, bottomPct: 2.5, heightPct: 59, bubbleBottomPct: 63 },
];

const LAYER_META_MAP = Object.fromEntries(
  STUDENT_LAYERS.map((s) => [s.id, s]),
) as Record<StudentId, (typeof STUDENT_LAYERS)[number]>;

export const HeroChibiScene: React.FC = () => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const stageWidthRef = useRef<number>(1280);
  const outerRefs = useRef<Partial<Record<StudentId, HTMLDivElement | null>>>({});
  const innerRefs = useRef<Partial<Record<StudentId, HTMLDivElement | null>>>({});
  const bubbleRefs = useRef<Record<string, HTMLDivElement | null>>({});

  const [isPaused, setIsPaused] = useState(false);
  const [isInView, setIsInView] = useState(true);
  const [activeBubbles, setActiveBubbles] = useState<ActiveBubbleMeta[]>([]);

  const loopTimeRef = useRef(0);
  const lastTsRef = useRef<number | null>(null);
  const lastBubbleSigRef = useRef("");

  /** Applies GPU-composited transforms directly to DOM nodes with zero React re-renders. */
  const applyTransformsAtTime = useCallback((t: number) => {
    const stageWidth = stageWidthRef.current;
    const xByStudent = {} as Record<StudentId, number>;

    for (const s of STUDENT_LAYERS) {
      const tr = TRACKS[s.id];
      const pose = evalTrack(t, tr.keys, tr.natural, 0.95);
      xByStudent[s.id] = pose.xPct;

      const outerEl = outerRefs.current[s.id];
      if (outerEl) {
        const xPx = (pose.xPct / 100) * stageWidth;
        outerEl.style.transform = `translate3d(${xPx.toFixed(1)}px, 0, 0) translateX(-50%)`;
      }

      const innerEl = innerRefs.current[s.id];
      if (innerEl) {
        innerEl.style.transform = `translate3d(0, ${pose.bobPx.toFixed(2)}px, 0) scaleX(${pose.flipX.toFixed(3)})`;
      }
    }

    const bubbles = sampleBubbles(t);
    const sig = bubbles.map((b) => b.key).join("|");
    if (sig !== lastBubbleSigRef.current) {
      lastBubbleSigRef.current = sig;
      setActiveBubbles(
        bubbles.map((b) => ({
          key: b.key,
          speaker: b.speaker,
          text: b.text,
          bottomPct: LAYER_META_MAP[b.speaker].bubbleBottomPct,
        })),
      );
    }

    for (const b of bubbles) {
      const el = bubbleRefs.current[b.key];
      if (!el) continue;
      const speakerX = xByStudent[b.speaker] ?? 50;
      const clampedX = clamp(speakerX, 15, 85);
      const shiftPct = clampedX - speakerX;
      const tailLeftPct = clamp(50 - shiftPct * 2.2, 18, 82);
      const xPx = (clampedX / 100) * stageWidth;

      el.style.opacity = b.opacity.toFixed(3);
      el.style.transform = `translate3d(${xPx.toFixed(1)}px, ${b.risePx.toFixed(1)}px, 0) translateX(-50%) scale(${b.scale.toFixed(3)})`;
      el.style.setProperty("--tail-left", `${tailLeftPct.toFixed(1)}%`);
    }
  }, []);

  // Track stage width via ResizeObserver so translate3d uses pixel offsets without layout thrash
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const updateWidth = () => {
      stageWidthRef.current = el.clientWidth || 1280;
      applyTransformsAtTime(loopTimeRef.current);
    };
    updateWidth();
    if (typeof ResizeObserver !== "undefined") {
      const ro = new ResizeObserver(updateWidth);
      ro.observe(el);
      return () => ro.disconnect();
    }
    window.addEventListener("resize", updateWidth);
    return () => window.removeEventListener("resize", updateWidth);
  }, [applyTransformsAtTime]);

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
    applyTransformsAtTime(loopTimeRef.current);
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
      applyTransformsAtTime(nextT);
      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [isAnimating, applyTransformsAtTime]);

  return (
    <div
      ref={containerRef}
      className={`chibi-scene-card${!isAnimating ? " is-paused" : ""}`}
      role="region"
      aria-label="Animated campus promenade showing twenty students strolling and discussing scholarship deadlines, eligibility, living costs, and funding"
    >
      {/* Twenty students across two depth-ordered levels */}
      <div className="chibi-actors-layer">
        {STUDENT_LAYERS.map((s) => (
          <div
            key={s.id}
            ref={(el) => {
              outerRefs.current[s.id] = el;
            }}
            className={`hero-walker-outer${s.mobileTrim ? " hero-walker-outer--mobile-trim" : ""}`}
            style={{
              bottom: `${s.bottomPct}%`,
              height: `${s.heightPct}%`,
              aspectRatio: s.aspect,
              zIndex: s.z,
            }}
          >
            <span className="hero-walker-shadow" aria-hidden="true" />
            <div
              ref={(el) => {
                innerRefs.current[s.id] = el;
              }}
              className="hero-walker-inner"
            >
              <img
                className="hero-walker-img"
                src={s.src}
                alt=""
                aria-hidden="true"
                decoding="async"
                draggable={false}
              />
            </div>
          </div>
        ))}
      </div>

      {/* Dedicated top speech-bubble overlay layer */}
      <div className="hero-bubbles-layer" aria-live="polite">
        {activeBubbles.map((b) => (
          <div
            key={b.key}
            ref={(el) => {
              bubbleRefs.current[b.key] = el;
            }}
            className="hero-speech-bubble"
            style={{ bottom: `${b.bottomPct}%` }}
          >
            <span>{b.text}</span>
            <span className="hero-bubble-tail" aria-hidden="true" />
          </div>
        ))}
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
