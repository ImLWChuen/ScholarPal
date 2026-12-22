import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  Archive,
  GitCompare,
  History,
  Pencil,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldCheck,
} from "lucide-react";
import {
  AdminReviewDetailDto,
  AdminTriageStatus,
  AdminVersionDiffDto,
  AdminVersionHistoryItemDto,
  ReextractProvider,
  RequirementVerificationInsightDto,
  RetrievalSourceSummaryDto,
  archiveAdminVersion,
  cloneAdminVersionToDraft,
  getAdminVersionDiff,
  listScholarshipVersionHistory,
  overrideEvidenceCheck,
  rollbackAdminVersion,
} from "../api/adminReviews";
import { ApiError } from "../api/client";
import { Badge, Button, Input } from "./ui";
import { EvidenceLabel } from "../types";
import { formatMytDateTime } from "../utils/mytDate";

export const PHASE5_TRIAGE_TABS: { value: AdminTriageStatus; label: string }[] = [
  { value: "needs_clarification", label: "Needs Clarification" },
  { value: "draft", label: "Drafts" },
  { value: "ai_pending", label: "AI Unavailable" },
  { value: "conflicts", label: "Conflicts Flagged" },
  { value: "deferred", label: "Deferred" },
  { value: "published", label: "Published" },
  { value: "rejected", label: "Rejected" },
  { value: "archived", label: "Archived" },
  { value: "freshness_uncertain", label: "Freshness Uncertain" },
  { value: "deadline_passed", label: "Deadline Passed" },
  { value: "all", label: "All Versions" },
];

export const AdminTriageBar: React.FC<{
  activeStatus: string;
  searchQuery: string;
  selectedSourceId: string;
  sources: RetrievalSourceSummaryDto[];
  onStatusChange: (status: AdminTriageStatus) => void;
  onSearchChange: (q: string) => void;
  onSourceChange: (sourceId: string) => void;
}> = ({
  activeStatus,
  searchQuery,
  selectedSourceId,
  sources,
  onStatusChange,
  onSearchChange,
  onSourceChange,
}) => (
  <div style={{ display: "flex", flexDirection: "column", gap: "0.65rem", marginBottom: "0.85rem" }}>
    <div className="review-filter-bar" role="group" aria-label="Review triage filter">
      {PHASE5_TRIAGE_TABS.map((tab) => (
        <button
          key={tab.value}
          type="button"
          aria-pressed={activeStatus === tab.value}
          className={`review-filter-pill ${activeStatus === tab.value ? "active" : ""}`}
          onClick={() => onStatusChange(tab.value)}
        >
          {tab.label}
        </button>
      ))}
    </div>
    <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", alignItems: "center" }}>
      <div style={{ position: "relative", flex: "1 1 240px" }}>
        <Search
          size={14}
          aria-hidden="true"
          style={{ position: "absolute", left: 10, top: "50%", transform: "translateY(-50%)", opacity: 0.55 }}
        />
        <Input
          aria-label="Search review queue"
          value={searchQuery}
          onChange={(e) => onSearchChange(e.target.value)}
          placeholder="Search by scholarship title, provider, cycle, or URL..."
          style={{ paddingLeft: "2rem" }}
        />
      </div>
      <select
        aria-label="Filter by source portal"
        className="form-select"
        style={{ width: "auto", minWidth: 200 }}
        value={selectedSourceId}
        onChange={(e) => onSourceChange(e.target.value)}
      >
        <option value="">All Sources</option>
        {sources.map((src) => (
          <option key={src.source_id} value={src.source_id}>
            {src.source_name}
          </option>
        ))}
      </select>
    </div>
  </div>
);

export const EvidenceOverrideControl: React.FC<{
  versionId: string;
  insight: RequirementVerificationInsightDto;
  editable: boolean;
  onUpdated: (detail: AdminReviewDetailDto) => void;
}> = ({ versionId, insight, editable, onUpdated }) => {
  const [open, setOpen] = useState(false);
  const [verdict, setVerdict] = useState<EvidenceLabel>(
    insight.admin_verdict || EvidenceLabel.SUPPORTED
  );
  const [notes, setNotes] = useState(insight.admin_notes || "");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const probs = insight.probabilities;
  const checkId = insight.check_id;

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!checkId) return;
    if (notes.trim().length < 3) {
      setError("Please provide at least 3 characters explaining your override.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const detail = await overrideEvidenceCheck(versionId, checkId, {
        admin_verdict: verdict,
        admin_notes: notes.trim(),
      });
      onUpdated(detail);
      setOpen(false);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save evidence override.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div style={{ marginTop: "0.35rem", display: "flex", flexDirection: "column", gap: "0.3rem" }}>
      <div style={{ display: "flex", gap: "0.45rem", flexWrap: "wrap", alignItems: "center" }}>
        {insight.model_id && (
          <Badge variant="neutral">Model: {insight.model_id}</Badge>
        )}
        {probs && (
          <span className="text-sm text-muted font-mono">
            P(sup={Math.round((probs.supported ?? 0) * 100)}%, con=
            {Math.round((probs.contradicted ?? 0) * 100)}%, unc=
            {Math.round((probs.unclear ?? 0) * 100)}%)
          </span>
        )}
        {insight.admin_verdict && (
          <Badge variant="info">
            Admin Override: {insight.admin_verdict}
          </Badge>
        )}
        {editable && checkId && (
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => setOpen((v) => !v)}
          >
            <ShieldCheck size={12} style={{ marginRight: 4 }} />
            {open ? "Close Override" : "Override Verdict"}
          </Button>
        )}
      </div>

      {insight.explanation && (
        <p className="text-sm text-muted" style={{ margin: 0 }}>
          {insight.explanation}
        </p>
      )}

      {insight.admin_notes && !open && (
        <p className="text-sm" style={{ margin: 0 }}>
          <strong>Override Rationale:</strong> {insight.admin_notes}
        </p>
      )}

      {open && checkId && (
        <form
          onSubmit={handleSave}
          style={{
            display: "flex",
            flexDirection: "column",
            gap: "0.45rem",
            padding: "0.55rem",
            borderRadius: "10px",
            background: "rgba(253, 196, 8, 0.08)",
            border: "1px solid rgba(12, 11, 8, 0.12)",
          }}
        >
          <div style={{ display: "flex", gap: "0.5rem", alignItems: "center", flexWrap: "wrap" }}>
            <label htmlFor={`override-verdict-${checkId}`} className="text-sm">
              <strong>Admin Verdict:</strong>
            </label>
            <select
              id={`override-verdict-${checkId}`}
              className="form-select"
              style={{ width: "auto" }}
              value={verdict}
              onChange={(e) => setVerdict(e.target.value as EvidenceLabel)}
            >
              <option value={EvidenceLabel.SUPPORTED}>Supported</option>
              <option value={EvidenceLabel.CONTRADICTED}>Contradicted</option>
              <option value={EvidenceLabel.UNCLEAR}>Unclear</option>
            </select>
          </div>
          <Input
            aria-label="Override rationale notes"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="Required: cite exact official source text or rationale for override..."
          />
          {error && (
            <p className="text-sm" style={{ margin: 0, color: "#991b1b" }}>
              {error}
            </p>
          )}
          <div style={{ display: "flex", justifyContent: "flex-end", gap: "0.4rem" }}>
            <Button type="button" size="sm" variant="outline" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" size="sm" variant="primary" disabled={submitting}>
              {submitting ? "Saving..." : "Save Override"}
            </Button>
          </div>
        </form>
      )}
    </div>
  );
};

export const PastDeadlinePublishGuard: React.FC<{
  deadlinePassed: boolean;
  isPastCycle: boolean;
  allowOverride: boolean;
  overrideReason: string;
  onAllowOverrideChange: (checked: boolean) => void;
  onOverrideReasonChange: (reason: string) => void;
}> = ({
  deadlinePassed,
  isPastCycle,
  allowOverride,
  overrideReason,
  onAllowOverrideChange,
  onOverrideReasonChange,
}) => {
  if (!deadlinePassed && !isPastCycle) return null;
  return (
    <div
      className="alert-banner danger-banner"
      role="alert"
      style={{
        display: "flex",
        flexDirection: "column",
        alignItems: "stretch",
        gap: "0.5rem",
        marginBottom: "0.75rem",
      }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: "0.45rem" }}>
        <AlertTriangle size={16} aria-hidden="true" />
        <strong>
          {deadlinePassed ? "DEADLINE PASSED" : "PAST CYCLE"}: Publishing requires explicit
          historical override.
        </strong>
      </div>
      <p className="text-sm" style={{ margin: 0 }}>
        This listing will be published as Closed / Historical and hidden from default student
        discovery unless students toggle Show closed / past cycles.
      </p>
      <label style={{ display: "flex", alignItems: "center", gap: "0.45rem", cursor: "pointer" }}>
        <input
          type="checkbox"
          checked={allowOverride}
          onChange={(e) => onAllowOverrideChange(e.target.checked)}
        />
        <span className="text-sm">
          Confirm publish explicitly as Closed / Historical
        </span>
      </label>
      {allowOverride && (
        <Input
          aria-label="Past-deadline publish override reason"
          value={overrideReason}
          onChange={(e) => onOverrideReasonChange(e.target.value)}
          placeholder="Required: explain why this past-deadline listing should be published as closed/historical..."
        />
      )}
    </div>
  );
};

export const ReextractProviderControl: React.FC<{
  retrievalId: string;
  busy: boolean;
  onReextract: (retrievalId: string, provider: ReextractProvider) => void;
}> = ({ retrievalId, busy, onReextract }) => {
  const [provider, setProvider] = useState<ReextractProvider>("auto");
  return (
    <div style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem" }}>
      <select
        aria-label="Re-extract provider"
        className="form-select"
        style={{ width: "auto", padding: "0.25rem 0.5rem", fontSize: "0.8rem" }}
        value={provider}
        onChange={(e) => setProvider(e.target.value as ReextractProvider)}
      >
        <option value="auto">Auto</option>
        <option value="gemini">Gemini</option>
        <option value="ollama">Ollama</option>
        <option value="offline">Offline</option>
      </select>
      <Button
        type="button"
        size="sm"
        variant="outline"
        disabled={busy}
        onClick={() => onReextract(retrievalId, provider)}
      >
        <RefreshCw size={12} style={{ marginRight: 4 }} />
        {busy ? "Re-extracting..." : "Re-extract"}
      </Button>
    </div>
  );
};

export const VersionDiffPanel: React.FC<{ versionId: string }> = ({ versionId }) => {
  const [diff, setDiff] = useState<AdminVersionDiffDto | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    getAdminVersionDiff(versionId)
      .then((data) => {
        if (active) setDiff(data);
      })
      .catch((err) => {
        if (active) setError(err instanceof ApiError ? err.message : "Could not load version diff.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [versionId]);

  if (loading) return <p className="text-sm text-muted">Loading version comparison...</p>;
  if (error) return <p className="text-sm" style={{ color: "#991b1b" }}>{error}</p>;
  if (!diff || !diff.baseline_version_id) {
    return (
      <p className="text-sm text-muted">
        No previously published baseline version exists yet for side-by-side comparison.
      </p>
    );
  }

  const hasChanges =
    diff.field_changes.length > 0 ||
    diff.requirements_added.length > 0 ||
    diff.requirements_removed.length > 0 ||
    diff.requirements_changed.length > 0 ||
    diff.documents_added.length > 0 ||
    diff.documents_removed.length > 0 ||
    diff.documents_changed.length > 0;

  return (
    <div
      style={{
        padding: "0.75rem",
        borderRadius: "12px",
        background: "rgba(255, 255, 255, 0.7)",
        border: "1px solid rgba(12, 11, 8, 0.1)",
        marginBottom: "0.75rem",
      }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: "0.45rem", marginBottom: "0.5rem" }}>
        <GitCompare size={15} aria-hidden="true" />
        <strong>
          Diff vs Live Baseline (Cycle {diff.baseline_cycle} v{diff.baseline_version_number})
        </strong>
      </div>
      {!hasChanges ? (
        <p className="text-sm text-muted" style={{ margin: 0 }}>
          No structured differences detected compared to the published baseline.
        </p>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: "0.4rem" }}>
          {diff.field_changes.map((fc) => (
            <div key={fc.field} className="text-sm">
              <strong>{fc.field}:</strong>{" "}
              <span style={{ color: "#991b1b", textDecoration: "line-through" }}>
                {JSON.stringify(fc.before)}
              </span>{" "}
              {"-> "}
              <span style={{ color: "#166534" }}>{JSON.stringify(fc.after)}</span>
            </div>
          ))}
          {diff.requirements_added.length > 0 && (
            <p className="text-sm" style={{ margin: 0, color: "#166534" }}>
              + {diff.requirements_added.length} requirement(s) added
            </p>
          )}
          {diff.requirements_removed.length > 0 && (
            <p className="text-sm" style={{ margin: 0, color: "#991b1b" }}>
              - {diff.requirements_removed.length} requirement(s) removed
            </p>
          )}
          {diff.requirements_changed.length > 0 && (
            <p className="text-sm" style={{ margin: 0, color: "#92400e" }}>
              ~ {diff.requirements_changed.length} requirement(s) modified
            </p>
          )}
          {diff.documents_added.length > 0 && (
            <p className="text-sm" style={{ margin: 0, color: "#166534" }}>
              + {diff.documents_added.length} document(s) added
            </p>
          )}
          {diff.documents_removed.length > 0 && (
            <p className="text-sm" style={{ margin: 0, color: "#991b1b" }}>
              - {diff.documents_removed.length} document(s) removed
            </p>
          )}
        </div>
      )}
    </div>
  );
};

export type VersionLifecycleAction = "edit" | "rollback" | "archive";

export const VersionLifecyclePanel: React.FC<{
  scholarshipId: string;
  currentVersionId: string;
  currentStatus: string;
  onVersionChanged: (detail: AdminReviewDetailDto, action?: VersionLifecycleAction) => void;
}> = ({ scholarshipId, currentVersionId, currentStatus, onVersionChanged }) => {
  const [history, setHistory] = useState<AdminVersionHistoryItemDto[]>([]);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    listScholarshipVersionHistory(scholarshipId)
      .then(setHistory)
      .catch(() => setHistory([]));
  }, [open, scholarshipId]);

  const handleArchive = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const updated = await archiveAdminVersion(currentVersionId, "Archived via Admin Console");
      setMessage("Version archived cleanly.");
      onVersionChanged(updated, "archive");
    } catch (err) {
      setMessage(err instanceof ApiError ? err.message : "Could not archive version.");
    } finally {
      setBusy(false);
    }
  };

  const handleCloneDraft = async (versionId: string, isRollback: boolean) => {
    setBusy(true);
    setMessage(null);
    try {
      const draft = isRollback
        ? await rollbackAdminVersion(versionId, "Safe rollback draft created from version history")
        : await cloneAdminVersionToDraft(versionId, "Edit published version");
      setMessage(
        isRollback
          ? `Created rollback draft v${draft.version_number}.`
          : `Opened working draft v${draft.version_number}. Publishing will replace the live version automatically.`
      );
      onVersionChanged(draft, isRollback ? "rollback" : "edit");
    } catch (err) {
      setMessage(err instanceof ApiError ? err.message : "Could not open editable draft.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "0.45rem", marginTop: "0.5rem" }}>
      <div style={{ display: "flex", gap: "0.45rem", flexWrap: "wrap", alignItems: "center" }}>
        {currentStatus === "approved" && (
          <Button
            type="button"
            size="sm"
            variant="secondary"
            disabled={busy}
            onClick={() => void handleCloneDraft(currentVersionId, false)}
          >
            <Pencil size={12} style={{ marginRight: 4 }} /> Edit Published
          </Button>
        )}
        {currentStatus !== "archived" && (
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => void handleArchive()}
          >
            <Archive size={12} style={{ marginRight: 4 }} /> Archive / Close
          </Button>
        )}
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => setOpen((v) => !v)}
        >
          <History size={12} style={{ marginRight: 4 }} />
          {open ? "Hide Version History" : "Version History & Rollback"}
        </Button>
      </div>

      {message && (
        <p className="text-sm text-muted" style={{ margin: 0 }} role="status">
          {message}
        </p>
      )}

      {open && (
        <div
          style={{
            padding: "0.65rem",
            borderRadius: "10px",
            background: "rgba(12, 11, 8, 0.03)",
            display: "flex",
            flexDirection: "column",
            gap: "0.4rem",
          }}
        >
          {history.length === 0 ? (
            <p className="text-sm text-muted" style={{ margin: 0 }}>
              No version history found.
            </p>
          ) : (
            history.map((item) => (
              <div
                key={item.version_id}
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  gap: "0.5rem",
                  flexWrap: "wrap",
                }}
              >
                <div className="text-sm">
                  <strong>
                    Cycle {item.application_cycle} v{item.version_number}
                  </strong>{" "}
                  <Badge variant={item.status === "approved" ? "success" : "neutral"}>
                    {item.status}
                  </Badge>{" "}
                  <span className="text-muted">{formatMytDateTime(item.created_at)}</span>
                </div>
                {(item.status === "approved" || item.status === "archived") && (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={busy}
                    onClick={() => void handleCloneDraft(item.version_id, true)}
                  >
                    <RotateCcw size={12} style={{ marginRight: 4 }} /> Rollback to Draft
                  </Button>
                )}
              </div>
            ))
          )}
        </div>
      )}
    </div>
  );
};
