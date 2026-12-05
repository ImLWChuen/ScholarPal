import React from "react";
import { Badge } from "./ui";
import type { DocumentReadinessRead } from "../types/api";

interface ReadinessBarProps {
  readiness?: DocumentReadinessRead | null;
  readyCount?: number;
  totalCount?: number;
  showCounts?: boolean;
  compact?: boolean;
}

export const ReadinessBar: React.FC<ReadinessBarProps> = ({
  readiness,
  readyCount = 0,
  totalCount = 0,
  showCounts = true,
  compact = false,
}) => {
  const isNotAvailable = readiness
    ? readiness.status === "not_available" ||
      readiness.readiness_percentage === null ||
      !readiness.total_required
    : totalCount === 0;

  if (isNotAvailable) {
    return (
      <div className="readiness-container">
        {showCounts && <span className="readiness-label">Document Readiness:</span>}
        <Badge variant="neutral" className="not-available-badge">
          N/A (Not Available)
        </Badge>
      </div>
    );
  }

  const effectiveReady = readiness ? readiness.ready_count : readyCount;
  const effectiveTotal = readiness ? (readiness.total_required ?? 0) : totalCount;
  const percentage = readiness
    ? Math.min(100, Math.max(0, Math.round(readiness.readiness_percentage ?? 0)))
    : Math.min(100, Math.round((effectiveReady / effectiveTotal) * 100));

  const fillClass = readiness
    ? readiness.status === "complete"
      ? "complete"
      : readiness.status === "partial"
        ? "in-progress"
        : "low"
    : percentage === 100
      ? "complete"
      : percentage >= 50
        ? "in-progress"
        : "low";

  return (
    <div className={`readiness-container ${compact ? "compact" : ""}`}>
      <div className="readiness-header">
        <span className="readiness-label">
          Document Readiness: <strong>{readiness ? readiness.display : `${percentage}%`}</strong>
        </span>
        {showCounts && (
          <span className="readiness-fraction">
            ({effectiveReady} of {effectiveTotal} required ready)
          </span>
        )}
      </div>
      <div className="readiness-track">
        <div className={`readiness-fill ${fillClass}`} style={{ width: `${percentage}%` }} />
      </div>
    </div>
  );
};
