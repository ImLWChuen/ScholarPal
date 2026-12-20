import React, { useCallback, useEffect, useRef, useState } from "react";
import { Move, RotateCcw, X, ZoomIn, ZoomOut } from "lucide-react";
import { ModalPortal } from "./ui";

interface PhotoCropModalProps {
  src: string;
  onCancel: () => void;
  onApply: (croppedDataUrl: string) => void;
}

const MIN_ZOOM = 1;
const MAX_ZOOM = 3;
const ZOOM_STEP = 0.15;
const OUTPUT_SIZE = 384;
const MASK_INSET_PX = 10;

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

export const PhotoCropModal: React.FC<PhotoCropModalProps> = ({ src, onCancel, onApply }) => {
  const stageRef = useRef<HTMLDivElement | null>(null);
  const imgRef = useRef<HTMLImageElement | null>(null);

  const [stageSize, setStageSize] = useState(260);
  const [naturalSize, setNaturalSize] = useState<{ w: number; h: number } | null>(null);
  const [zoom, setZoom] = useState(1.1);
  // Pan in pixels relative to stage center
  const [pan, setPan] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const [isInteracting, setIsInteracting] = useState(false);
  const [isApplying, setIsApplying] = useState(false);

  // Active pointers for single-finger drag + two-finger pinch zoom
  const pointersRef = useRef<Map<number, { x: number; y: number }>>(new Map());
  const pinchStartRef = useRef<{ dist: number; zoom: number } | null>(null);
  const tapCandidateRef = useRef<{
    pointerId: number;
    startX: number;
    startY: number;
    moved: boolean;
  } | null>(null);
  const lastTapRef = useRef<number>(0);
  const prevStageSizeRef = useRef<number>(260);
  const backdropPointerDownRef = useRef<boolean>(false);

  // Track responsive stage width so math stays pixel-accurate on mobile & desktop
  useEffect(() => {
    const el = stageRef.current;
    if (!el) return;
    const updateSize = () => {
      const rect = el.getBoundingClientRect();
      if (rect.width > 0) setStageSize(rect.width);
    };
    updateSize();
    if (typeof ResizeObserver !== "undefined") {
      const observer = new ResizeObserver(updateSize);
      observer.observe(el);
      return () => observer.disconnect();
    }
    window.addEventListener("resize", updateSize);
    return () => window.removeEventListener("resize", updateSize);
  }, []);

  // Close on Escape
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onCancel();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onCancel]);

  const getBounds = useCallback(
    (z: number) => {
      const cropDiameter = Math.max(stageSize - MASK_INSET_PX * 2, 1);
      if (!naturalSize || stageSize <= 0) {
        return { cropDiameter, drawW: cropDiameter, drawH: cropDiameter, maxX: 0, maxY: 0 };
      }
      const baseScale = Math.max(cropDiameter / naturalSize.w, cropDiameter / naturalSize.h);
      const drawW = naturalSize.w * baseScale * z;
      const drawH = naturalSize.h * baseScale * z;
      return {
        cropDiameter,
        drawW,
        drawH,
        maxX: Math.max(0, (drawW - cropDiameter) / 2),
        maxY: Math.max(0, (drawH - cropDiameter) / 2),
      };
    },
    [naturalSize, stageSize]
  );

  const clampPan = useCallback(
    (nextX: number, nextY: number, z: number) => {
      const { maxX, maxY } = getBounds(z);
      return {
        x: clamp(nextX, -maxX, maxX),
        y: clamp(nextY, -maxY, maxY),
      };
    },
    [getBounds]
  );

  // Rescale and reclamp pan whenever viewport stageSize changes (e.g. mobile rotation/resize)
  useEffect(() => {
    const prevSize = prevStageSizeRef.current;
    const prevDiameter = Math.max(prevSize - MASK_INSET_PX * 2, 1);
    const nextDiameter = Math.max(stageSize - MASK_INSET_PX * 2, 1);
    const scaleRatio = nextDiameter / prevDiameter;
    prevStageSizeRef.current = stageSize;

    setPan((prevPan) => clampPan(prevPan.x * scaleRatio, prevPan.y * scaleRatio, zoom));
  }, [stageSize, naturalSize, zoom, clampPan]);

  const applyZoom = useCallback(
    (nextZoomRaw: number) => {
      const nextZoom = clamp(Number(nextZoomRaw.toFixed(3)), MIN_ZOOM, MAX_ZOOM);
      setZoom((prevZoom) => {
        const ratio = prevZoom > 0 ? nextZoom / prevZoom : 1;
        setPan((prevPan) => clampPan(prevPan.x * ratio, prevPan.y * ratio, nextZoom));
        return nextZoom;
      });
    },
    [clampPan]
  );

  const handleReset = () => {
    setZoom(1.1);
    setPan({ x: 0, y: 0 });
  };

  const handleImageLoad = (e: React.SyntheticEvent<HTMLImageElement>) => {
    const img = e.currentTarget;
    if (img.naturalWidth > 0 && img.naturalHeight > 0) {
      setNaturalSize({ w: img.naturalWidth, h: img.naturalHeight });
      setPan({ x: 0, y: 0 });
    }
  };

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    e.currentTarget.setPointerCapture(e.pointerId);
    pointersRef.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    setIsInteracting(true);

    if (pointersRef.current.size === 2) {
      tapCandidateRef.current = null;
      lastTapRef.current = 0;
      const [p1, p2] = Array.from(pointersRef.current.values());
      const dist = Math.hypot(p2.x - p1.x, p2.y - p1.y);
      pinchStartRef.current = { dist: Math.max(dist, 1), zoom };
    } else if (pointersRef.current.size === 1) {
      tapCandidateRef.current = {
        pointerId: e.pointerId,
        startX: e.clientX,
        startY: e.clientY,
        moved: false,
      };
    }
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const prev = pointersRef.current.get(e.pointerId);
    if (!prev) return;

    const curr = { x: e.clientX, y: e.clientY };
    pointersRef.current.set(e.pointerId, curr);

    if (pointersRef.current.size === 2 && pinchStartRef.current) {
      tapCandidateRef.current = null;
      const [p1, p2] = Array.from(pointersRef.current.values());
      const dist = Math.hypot(p2.x - p1.x, p2.y - p1.y);
      const nextZoom = pinchStartRef.current.zoom * (dist / pinchStartRef.current.dist);
      applyZoom(nextZoom);
      return;
    }

    if (pointersRef.current.size === 1) {
      const cand = tapCandidateRef.current;
      if (cand && cand.pointerId === e.pointerId && !cand.moved) {
        if (Math.hypot(curr.x - cand.startX, curr.y - cand.startY) > 8) {
          cand.moved = true;
          lastTapRef.current = 0;
        }
      }
      const dx = curr.x - prev.x;
      const dy = curr.y - prev.y;
      setPan((p) => clampPan(p.x + dx, p.y + dy, zoom));
    }
  };

  const handlePointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    const cand = tapCandidateRef.current;
    if (cand && cand.pointerId === e.pointerId) {
      if (!cand.moved && pointersRef.current.size === 1) {
        const now = Date.now();
        if (now - lastTapRef.current < 280) {
          applyZoom(zoom > 1.4 ? 1.05 : 1.8);
          lastTapRef.current = 0;
        } else {
          lastTapRef.current = now;
        }
      }
      tapCandidateRef.current = null;
    }
    pointersRef.current.delete(e.pointerId);
    if (pointersRef.current.size < 2) {
      pinchStartRef.current = null;
    }
    if (pointersRef.current.size === 0) {
      setIsInteracting(false);
    }
  };

  const handlePointerCancel = (e: React.PointerEvent<HTMLDivElement>) => {
    if (tapCandidateRef.current?.pointerId === e.pointerId) {
      tapCandidateRef.current = null;
    }
    lastTapRef.current = 0;
    pointersRef.current.delete(e.pointerId);
    if (pointersRef.current.size < 2) {
      pinchStartRef.current = null;
    }
    if (pointersRef.current.size === 0) {
      setIsInteracting(false);
    }
  };

  const handleStageKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    const step = e.shiftKey ? 28 : 10;
    switch (e.key) {
      case "ArrowLeft":
        e.preventDefault();
        setPan((p) => clampPan(p.x - step, p.y, zoom));
        break;
      case "ArrowRight":
        e.preventDefault();
        setPan((p) => clampPan(p.x + step, p.y, zoom));
        break;
      case "ArrowUp":
        e.preventDefault();
        setPan((p) => clampPan(p.x, p.y - step, zoom));
        break;
      case "ArrowDown":
        e.preventDefault();
        setPan((p) => clampPan(p.x, p.y + step, zoom));
        break;
      case "+":
      case "=":
        e.preventDefault();
        applyZoom(zoom + ZOOM_STEP);
        break;
      case "-":
      case "_":
        e.preventDefault();
        applyZoom(zoom - ZOOM_STEP);
        break;
      case "0":
        e.preventDefault();
        handleReset();
        break;
      default:
        break;
    }
  };

  const handleWheel = (e: React.WheelEvent<HTMLDivElement>) => {
    e.preventDefault();
    const delta = e.deltaY < 0 ? 0.1 : -0.1;
    applyZoom(zoom + delta);
  };

  const handleApplyClick = () => {
    const img = imgRef.current;
    if (!img || !naturalSize) {
      onApply(src);
      return;
    }
    setIsApplying(true);
    try {
      const canvas = document.createElement("canvas");
      canvas.width = OUTPUT_SIZE;
      canvas.height = OUTPUT_SIZE;
      const ctx = canvas.getContext("2d");
      if (!ctx) {
        onApply(src);
        return;
      }
      const { cropDiameter, drawW, drawH } = getBounds(zoom);
      const safePan = clampPan(pan.x, pan.y, zoom);
      const ratioToOutput = OUTPUT_SIZE / Math.max(cropDiameter, 1);
      const outW = drawW * ratioToOutput;
      const outH = drawH * ratioToOutput;
      const dx = (OUTPUT_SIZE - outW) / 2 + safePan.x * ratioToOutput;
      const dy = (OUTPUT_SIZE - outH) / 2 + safePan.y * ratioToOutput;

      ctx.fillStyle = "#f7f5f0";
      ctx.fillRect(0, 0, OUTPUT_SIZE, OUTPUT_SIZE);
      ctx.drawImage(img, dx, dy, outW, outH);
      onApply(canvas.toDataURL("image/jpeg", 0.9));
    } finally {
      setIsApplying(false);
    }
  };

  const { drawW, drawH } = getBounds(zoom);
  const clampedPan = clampPan(pan.x, pan.y, zoom);
  const zoomPercent = ((zoom - MIN_ZOOM) / (MAX_ZOOM - MIN_ZOOM)) * 100;

  return (
    <ModalPortal>
      <div
        className="lg-crop-backdrop"
        role="dialog"
        aria-modal="true"
        aria-label="Crop and resize profile picture"
        onPointerDown={(e) => {
          backdropPointerDownRef.current = e.target === e.currentTarget;
        }}
        onClick={(e) => {
          const startedOnBackdrop = backdropPointerDownRef.current;
          backdropPointerDownRef.current = false;
          if (startedOnBackdrop && e.target === e.currentTarget) {
            onCancel();
          }
        }}
      >
        <div className="lg-crop-modal">
          <div className="lg-crop-sheet-handle" aria-hidden="true" />

          <div className="lg-crop-header">
            <div>
              <h2 className="lg-about-card-title" style={{ margin: 0 }}>
                Adjust Profile Photo
              </h2>
              <p className="lg-crop-subtitle">Drag or use arrow keys to reposition, pinch or slide to zoom</p>
            </div>
            <button
              type="button"
              className="lg-crop-close-btn"
              onClick={onCancel}
              aria-label="Close photo cropper"
            >
              <X size={18} aria-hidden="true" />
            </button>
          </div>

          {/* Interactive Touch, Pointer & Keyboard Crop Stage */}
          <div
            ref={stageRef}
            tabIndex={0}
            role="application"
            aria-label="Photo crop area. Use arrow keys to reposition, plus or minus to zoom, 0 to reset."
            className={`lg-crop-viewport ${isInteracting ? "is-dragging" : ""}`}
            onPointerDown={handlePointerDown}
            onPointerMove={handlePointerMove}
            onPointerUp={handlePointerUp}
            onPointerCancel={handlePointerCancel}
            onKeyDown={handleStageKeyDown}
            onWheel={handleWheel}
          >
            <img
              ref={imgRef}
              src={src}
              alt="Crop preview"
              draggable={false}
              onLoad={handleImageLoad}
              className="lg-crop-img-canvas"
              style={{
                width: `${drawW}px`,
                height: `${drawH}px`,
                transform: `translate3d(calc(-50% + ${clampedPan.x}px), calc(-50% + ${clampedPan.y}px), 0)`,
              }}
            />

            {/* Circular cutout mask + rule-of-thirds alignment grid while dragging */}
            <div className="lg-crop-circle-mask" aria-hidden="true">
              <div className={`lg-crop-grid-overlay ${isInteracting ? "is-visible" : ""}`}>
                <span className="lg-crop-grid-v1" />
                <span className="lg-crop-grid-v2" />
                <span className="lg-crop-grid-h1" />
                <span className="lg-crop-grid-h2" />
              </div>
            </div>

            {!isInteracting && (
              <div className="lg-crop-drag-hint" aria-hidden="true">
                <Move size={13} />
                <span>Drag</span>
              </div>
            )}
          </div>

          {/* Touch-Friendly Zoom Control Bar */}
          <div className="lg-crop-controls">
            <div className="lg-crop-controls-top">
              <span className="lg-about-label">Zoom</span>
              <div className="lg-crop-controls-meta">
                <span className="lg-crop-zoom-pill">{Math.round(zoom * 100)}%</span>
                <button
                  type="button"
                  className="lg-crop-reset-btn"
                  onClick={handleReset}
                  title="Reset position and zoom"
                  aria-label="Reset position and zoom"
                >
                  <RotateCcw size={14} aria-hidden="true" />
                  <span>Reset</span>
                </button>
              </div>
            </div>

            <div className="lg-crop-zoom-row">
              <button
                type="button"
                className="lg-crop-step-btn"
                onClick={() => applyZoom(zoom - ZOOM_STEP)}
                disabled={zoom <= MIN_ZOOM}
                aria-label="Zoom out"
                title="Zoom out"
              >
                <ZoomOut size={17} aria-hidden="true" />
              </button>

              <input
                type="range"
                className="lg-crop-range"
                aria-label="Photo zoom"
                min={MIN_ZOOM}
                max={MAX_ZOOM}
                step={0.01}
                value={zoom}
                onChange={(e) => applyZoom(Number(e.target.value))}
                style={
                  {
                    "--zoom-pct": `${zoomPercent}%`,
                  } as React.CSSProperties
                }
              />

              <button
                type="button"
                className="lg-crop-step-btn"
                onClick={() => applyZoom(zoom + ZOOM_STEP)}
                disabled={zoom >= MAX_ZOOM}
                aria-label="Zoom in"
                title="Zoom in"
              >
                <ZoomIn size={17} aria-hidden="true" />
              </button>
            </div>
          </div>

          <div className="lg-crop-footer">
            <button
              type="button"
              className="lg-btn-secondary-glass lg-crop-action-btn"
              onClick={onCancel}
            >
              Cancel
            </button>
            <button
              type="button"
              className="lg-btn-primary-gold lg-crop-action-btn"
              onClick={handleApplyClick}
              disabled={isApplying || !naturalSize}
            >
              {isApplying ? "Saving..." : "Apply Photo"}
            </button>
          </div>
        </div>
      </div>
    </ModalPortal>
  );
};
