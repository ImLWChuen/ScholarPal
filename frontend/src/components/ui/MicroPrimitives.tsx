import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

/* 1. ToggleSwitch — Binary Switch with Thumb Squash (#1) */
export interface ToggleSwitchProps {
  checked: boolean;
  onChange: (checked: boolean) => void;
  label: string;
  ariaLabel?: string;
  className?: string;
  disabled?: boolean;
}

export const ToggleSwitch: React.FC<ToggleSwitchProps> = ({
  checked,
  onChange,
  label,
  ariaLabel,
  className = "",
  disabled = false,
}) => {
  const [squashDir, setSquashDir] = useState<"on" | "off" | null>(null);
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    };
  }, []);

  const triggerToggle = (next: boolean) => {
    if (disabled) return;
    setSquashDir(next ? "on" : "off");
    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    timerRef.current = window.setTimeout(() => setSquashDir(null), 230);
    onChange(next);
  };

  return (
    <label
      className={`sp-switch ${squashDir === "on" ? "is-squashing-on" : ""} ${squashDir === "off" ? "is-squashing-off" : ""} ${className}`}
    >
      <input
        type="checkbox"
        role="switch"
        className="sp-switch-input"
        checked={checked}
        disabled={disabled}
        aria-label={ariaLabel ?? label}
        onChange={(e) => triggerToggle(e.target.checked)}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            triggerToggle(!checked);
          }
        }}
      />
      <span className="sp-switch-track" aria-hidden="true">
        <span className="sp-switch-thumb" />
      </span>
      <span>{label}</span>
    </label>
  );
};

/* 2. HoldConfirmButton — 900ms Press-and-Hold Destructive Confirmation (#2) */
export interface HoldConfirmButtonProps
  extends Omit<React.ButtonHTMLAttributes<HTMLButtonElement>, "onClick"> {
  onConfirm: () => void;
  holdDurationMs?: number;
  variant?: "danger" | "primary" | "outline";
  size?: "sm" | "md" | "lg";
  loading?: boolean;
  loadingLabel?: string;
  holdLabel: string;
}

export const HoldConfirmButton: React.FC<HoldConfirmButtonProps> = ({
  onConfirm,
  holdDurationMs = 900,
  variant = "danger",
  size = "sm",
  loading = false,
  loadingLabel = "Removing...",
  holdLabel,
  className = "",
  disabled = false,
  ...props
}) => {
  const [holding, setHolding] = useState(false);
  const timerRef = useRef<number | null>(null);
  const firedRef = useRef(false);

  const cancelHold = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    setHolding(false);
  }, []);

  useEffect(() => cancelHold, [cancelHold]);

  const startHold = useCallback(() => {
    if (disabled || loading || timerRef.current !== null) return;
    firedRef.current = false;
    setHolding(true);
    timerRef.current = window.setTimeout(() => {
      timerRef.current = null;
      setHolding(false);
      if (!firedRef.current) {
        firedRef.current = true;
        onConfirm();
      }
    }, holdDurationMs);
  }, [disabled, loading, holdDurationMs, onConfirm]);

  return (
    <button
      type="button"
      className={`btn btn-${variant} btn-${size} sp-hold-btn ${holding ? "is-holding" : ""} ${className}`}
      style={{ ["--mi-dur-hold" as string]: `${holdDurationMs}ms` }}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      aria-description={`Press and hold for ${(holdDurationMs / 1000).toFixed(1)} seconds to confirm`}
      onPointerDown={(e) => {
        if (e.button !== 0) return;
        startHold();
      }}
      onPointerUp={cancelHold}
      onPointerLeave={cancelHold}
      onPointerCancel={cancelHold}
      onBlur={cancelHold}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          cancelHold();
          return;
        }
        if ((e.key === " " || e.key === "Enter") && !e.repeat) {
          e.preventDefault();
          startHold();
        }
      }}
      onKeyUp={(e) => {
        if (e.key === " " || e.key === "Enter") {
          cancelHold();
        }
      }}
      {...props}
    >
      <span className="sp-hold-fill" aria-hidden="true" />
      <span className="sp-hold-content">
        {loading ? (
          <>
            <span className="sp-btn-spinner" aria-hidden="true" />
            <span>{loadingLabel}</span>
          </>
        ) : (
          <span>{holdLabel}</span>
        )}
      </span>
    </button>
  );
};

/* 3. useTabPillGlide — GPU-only sliding tab pill with resize & no mount fly-in (#3) */
export function useTabPillGlide<T extends string>(activeKey: T) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [pillStyle, setPillStyle] = useState<React.CSSProperties>({});
  const [visible, setVisible] = useState(false);
  const [ready, setReady] = useState(false);

  const measure = useCallback(() => {
    const container = containerRef.current;
    if (!container) return;
    const activeEl = container.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]');
    if (!activeEl) {
      setVisible(false);
      return;
    }
    const left = activeEl.offsetLeft;
    const top = activeEl.offsetTop;
    const width = activeEl.offsetWidth;
    const height = activeEl.offsetHeight;
    if (width <= 0 || height <= 0) return;

    setPillStyle({
      width: `${width}px`,
      height: `${height}px`,
      transform: `translate3d(${left}px, ${top}px, 0)`,
    });
    setVisible(true);
    if (!ready) {
      window.requestAnimationFrame(() => setReady(true));
    }
  }, [ready]);

  useLayoutEffect(() => {
    measure();
  }, [activeKey, measure]);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const onResize = () => measure();
    window.addEventListener("resize", onResize);
    let ro: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(onResize);
      ro.observe(container);
    }
    return () => {
      window.removeEventListener("resize", onResize);
      ro?.disconnect();
    };
  }, [measure]);

  return { containerRef, pillStyle, visible, ready };
}
