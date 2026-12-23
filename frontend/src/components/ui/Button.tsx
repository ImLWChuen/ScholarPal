import React, { useEffect, useRef, useState } from "react";
import { Check } from "lucide-react";

export type ButtonProgressStatus = "idle" | "loading" | "success" | "error";

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "primary" | "secondary" | "outline" | "danger";
  size?: "sm" | "md" | "lg";
  loading?: boolean;
  progressStatus?: ButtonProgressStatus;
  loadingLabel?: string;
}

export const Button: React.FC<ButtonProps> = ({
  variant = "primary",
  size = "md",
  loading = false,
  progressStatus,
  loadingLabel,
  className = "",
  style,
  disabled,
  children,
  ...props
}) => {
  const btnRef = useRef<HTMLButtonElement | null>(null);
  const [lockedWidth, setLockedWidth] = useState<number | undefined>(undefined);
  const [shaking, setShaking] = useState(false);

  const effectiveStatus: ButtonProgressStatus =
    progressStatus ?? (loading ? "loading" : "idle");
  const isBusy = effectiveStatus === "loading";

  useEffect(() => {
    if (isBusy && btnRef.current) {
      const rect = btnRef.current.getBoundingClientRect();
      if (rect.width > 0) setLockedWidth(Math.ceil(rect.width));
    } else if (effectiveStatus === "idle") {
      setLockedWidth(undefined);
    }
  }, [isBusy, effectiveStatus]);

  useEffect(() => {
    if (effectiveStatus !== "error") return;
    setShaking(true);
    const id = window.setTimeout(() => setShaking(false), 340);
    return () => window.clearTimeout(id);
  }, [effectiveStatus]);

  const mergedStyle: React.CSSProperties | undefined = lockedWidth
    ? { minWidth: lockedWidth, ...style }
    : style;

  return (
    <button
      ref={btnRef}
      className={`btn btn-${variant} btn-${size} sp-btn-progress ${shaking ? "is-error-shake" : ""} ${className}`}
      style={mergedStyle}
      disabled={Boolean(disabled) || isBusy}
      aria-busy={isBusy || undefined}
      {...props}
    >
      {isBusy ? (
        <>
          <span className="sp-btn-spinner" aria-hidden="true" />
          <span>{loadingLabel ?? children}</span>
        </>
      ) : effectiveStatus === "success" ? (
        <>
          <span className="sp-btn-check" aria-hidden="true">
            <Check size={14} strokeWidth={2.75} />
          </span>
          <span>{children}</span>
        </>
      ) : (
        children
      )}
    </button>
  );
};
