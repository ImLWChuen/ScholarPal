import React from "react";
import { AlertTriangle, ArrowRight, CheckCircle2, Clock, RefreshCw, X } from "lucide-react";
import { Badge, Button, Card } from "./ui";
import { OverallEligibilityBadge } from "./StatusBadges";
import type {
  ProfileChangeField,
  ProfileChangeProposalResponse,
} from "../types/api";
import { useProposalCountdown } from "../features/profile/useProposalCountdown";
import {
  extractSpmBreakdownFromAcademicResults,
  formatSpmBreakdownDisplay,
} from "../utils/scholarshipCoverage";

interface ProposalCardProps {
  proposal: ProfileChangeProposalResponse;
  onConfirm: () => void;
  onCancel: () => void;
  onRegenerate?: () => void;
  isConfirming?: boolean;
  isCancelling?: boolean;
  error?: { code?: string; message: string } | null;
}

function formatNestedObject(obj: Record<string, unknown>): string {
  const parts: string[] = [];
  const breakdown = extractSpmBreakdownFromAcademicResults(obj);
  if (breakdown) {
    const fallbackTotal = typeof obj.spm_a_count === "number" ? obj.spm_a_count : null;
    const display = formatSpmBreakdownDisplay(breakdown, fallbackTotal);
    if (display) parts.push(`SPM: ${display}`);
  } else if (typeof obj.spm_a_count === "number") {
    parts.push(`SPM: ${obj.spm_a_count} As`);
  }

  for (const [k, v] of Object.entries(obj)) {
    if (k === "spm_grade_breakdown" || k === "spm_a_count" || k === "spm_a_count_cleared") {
      continue;
    }
    if (v === null || v === undefined || v === "") continue;
    if (Array.isArray(v)) {
      const formattedItems = v
        .map((item) =>
          item && typeof item === "object"
            ? Object.values(item as Record<string, unknown>)
                .filter((x) => x !== null && x !== undefined && x !== "")
                .join(" ")
            : String(item)
        )
        .filter(Boolean);
      if (formattedItems.length > 0) parts.push(`${k}: ${formattedItems.join(", ")}`);
    } else if (typeof v === "object") {
      const nested = formatNestedObject(v as Record<string, unknown>);
      if (nested && nested !== "None") parts.push(`${k}: ${nested}`);
    } else {
      parts.push(`${k}: ${String(v)}`);
    }
  }
  return parts.length > 0 ? parts.join(" · ") : "None";
}

function formatFieldValue(value: unknown, unit?: string | null): string {
  if (value === null || value === undefined || value === "") {
    return "Not disclosed";
  }
  if (typeof value === "object" && !Array.isArray(value)) {
    return formatNestedObject(value as Record<string, unknown>);
  }
  if (typeof value === "number") {
    if (unit === "MYR") {
      return `RM ${value.toLocaleString("en-MY", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    }
    return unit ? `${value} ${unit}` : String(value);
  }
  return unit ? `${String(value)} ${unit}` : String(value);
}

export const ProposalCard: React.FC<ProposalCardProps> = ({
  proposal,
  onConfirm,
  onCancel,
  onRegenerate,
  isConfirming = false,
  isCancelling = false,
  error = null,
}) => {
  const remainingSeconds = useProposalCountdown(proposal.expires_at, proposal.server_now);
  const timeExpired = remainingSeconds <= 0;
  const remainingLabel = `${Math.floor(remainingSeconds / 60)}:${String(
    remainingSeconds % 60,
  ).padStart(2, "0")}`;
  const serverExpiredOrStale =
    error?.code === "proposal_expired" ||
    error?.code === "profile_changed" ||
    error?.code === "proposal_expired_status";
  const isStaleOrExpired = timeExpired || serverExpiredOrStale;

  const changedItems = proposal.impact.items.filter((item) => item.changed);

  return (
    <Card
      className="proposal-card"
      title="Confirm Profile Changes"
      subtitle="Review the before-and-after values and eligibility impact before saving permanently"
    >
      <div className="proposal-status-bar" style={{ display: "flex", justifyContent: "flex-end", marginBottom: "0.75rem" }}>
        <Badge variant={isStaleOrExpired ? "danger" : "warning"}>
          <Clock size={12} style={{ marginRight: 4 }} />
          {isStaleOrExpired ? "Expired" : `Expires in ${remainingLabel}`}
        </Badge>
      </div>
      {error && (
        <div className="alert-banner danger-banner" role="alert" style={{ marginBottom: "1rem" }}>
          <AlertTriangle size={18} />
          <span>{error.message}</span>
        </div>
      )}

      {isStaleOrExpired && !error && (
        <div className="alert-banner warning-banner" role="alert" style={{ marginBottom: "1rem" }}>
          <AlertTriangle size={18} />
          <span>
            This 15-minute proposal has expired. Generate a fresh proposal to confirm your changes.
          </span>
        </div>
      )}

      {/* Before / After Diff Table */}
      <div className="proposal-diff-section">
        <h4 className="proposal-section-heading">Proposed Profile Updates</h4>
        <div className="proposal-diff-table">
          <div className="proposal-diff-header">
            <span>Field</span>
            <span>Current</span>
            <span></span>
            <span>Proposed</span>
          </div>
          {proposal.changes.map((change: ProfileChangeField) => (
            <div key={change.field} className="proposal-diff-row">
              <span className="proposal-field-label">{change.label}</span>
              <span className="proposal-val-before">
                {formatFieldValue(change.before, change.unit)}
              </span>
              <span className="proposal-arrow" aria-hidden="true">
                <ArrowRight size={14} />
              </span>
              <span className="proposal-val-after">
                {formatFieldValue(change.after, change.unit)}
              </span>
            </div>
          ))}
        </div>
      </div>

      {/* Eligibility Impact Preview */}
      <div className="proposal-impact-section">
        <div className="proposal-impact-header">
          <h4 className="proposal-section-heading">Eligibility Impact Preview</h4>
          <span className="proposal-impact-summary">
            {proposal.impact.evaluated_count} evaluated ·{" "}
            <strong>{proposal.impact.changed_count}</strong> changed
          </span>
        </div>

        {changedItems.length === 0 ? (
          <p className="proposal-impact-empty">
            {proposal.impact.evaluated_count === 0
              ? "No published scholarships are currently available for impact preview."
              : "No scholarship eligibility outcomes change under these updates."}
          </p>
        ) : (
          <div className="proposal-impact-list">
            {changedItems.map((item) => (
              <div key={item.scholarship_id} className="proposal-impact-row">
                <div className="proposal-impact-title">
                  {item.scholarship_title || item.scholarship_id}
                </div>
                <div className="proposal-impact-badges">
                  <OverallEligibilityBadge status={item.before.overall_result} />
                  <ArrowRight size={14} aria-hidden="true" />
                  <OverallEligibilityBadge status={item.after.overall_result} />
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Footer Actions */}
      <div className="proposal-actions-row">
        <Button
          type="button"
          variant="outline"
          onClick={onCancel}
          disabled={isConfirming || isCancelling}
        >
          <X size={14} style={{ marginRight: 6 }} />
          {isCancelling ? "Cancelling..." : "Cancel Proposal"}
        </Button>

        {isStaleOrExpired && onRegenerate ? (
          <Button
            type="button"
            variant="primary"
            onClick={onRegenerate}
            disabled={isConfirming || isCancelling}
          >
            <RefreshCw size={14} style={{ marginRight: 6 }} />
            Generate Fresh Proposal
          </Button>
        ) : (
          <Button
            type="button"
            variant="primary"
            onClick={onConfirm}
            disabled={isConfirming || isCancelling || isStaleOrExpired}
          >
            <CheckCircle2 size={14} style={{ marginRight: 6 }} />
            {isConfirming ? "Confirming..." : "Confirm & Save Changes"}
          </Button>
        )}
      </div>
    </Card>
  );
};
