import React from "react";
import { Clock3 } from "lucide-react";
import { Button } from "../../components/ui";
import type { ProposalCardBlock } from "../../types/api";
import { formatMytTime } from "../../utils/mytDate";
import { WhatIfDiffCard } from "./WhatIfDiffCard";

interface ChatProposalCardProps {
  block: ProposalCardBlock;
  busy?: boolean;
  resolvedStatus?: "confirmed" | "cancelled" | null;
  onConfirm: (proposalId: string) => void;
  onCancel: (proposalId: string) => void;
}

export const ProposalCard: React.FC<ChatProposalCardProps> = ({
  block,
  busy = false,
  resolvedStatus = null,
  onConfirm,
  onCancel,
}) => {
  return (
    <div className="proposal-preview" style={{ marginTop: "0.5rem" }}>
      <div className="eligibility-card-heading">
        <div>
          <p className="eligibility-eyebrow">Proposed Profile Update</p>
          <h4 style={{ margin: 0 }}>Confirm before saving</h4>
        </div>
        <span className="eligibility-countdown">
          <Clock3 size={14} aria-hidden="true" />
          Expires {formatMytTime(block.expires_at)}
        </span>
      </div>

      {(block.changes ?? []).map((change, idx) => (
        <p key={`${String(change.field ?? idx)}`} style={{ margin: "0.25rem 0" }}>
          <strong>{String(change.label ?? change.field ?? "Field")}:</strong>{" "}
          {String(change.before ?? "Not provided")} → {String(change.after ?? "Not provided")}
          {change.unit ? ` ${String(change.unit)}` : ""}
        </p>
      ))}

      {block.impact && <WhatIfDiffCard block={block.impact} />}
      {block.notice && <p className="eligibility-muted">{block.notice}</p>}

      {resolvedStatus ? (
        <p className="eligibility-success" style={{ marginTop: "0.5rem" }}>
          {resolvedStatus === "confirmed"
            ? "Profile change confirmed and saved."
            : "Proposal cancelled. Your saved profile was not modified."}
        </p>
      ) : (
        <div className="eligibility-actions">
          <Button
            type="button"
            size="sm"
            variant="primary"
            disabled={busy}
            onClick={() => onConfirm(block.proposal_id)}
          >
            Confirm change
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => onCancel(block.proposal_id)}
          >
            Cancel
          </Button>
        </div>
      )}
    </div>
  );
};
