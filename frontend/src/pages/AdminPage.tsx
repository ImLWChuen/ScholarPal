import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  FileText,
  HelpCircle,
  History,
  RefreshCw,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import {
  AdminReviewDecision,
  AdminReviewDetailDto,
  AdminReviewQueueItemDto,
  RetrievalHistoryItemDto,
  getAdminReviewDetail,
  listAdminReviews,
  listRetrievalHistory,
  submitAdminReviewDecision,
} from "../api/adminReviews";
import { ApiError } from "../api/client";
import { JevVerdictBadge, VersionStatusBadge } from "../components/StatusBadges";
import { Badge, Button, Card } from "../components/ui";
import { FreshnessStatus, RetrievalStatus, VersionStatus } from "../types";

type QueueFilter = "reviewable" | VersionStatus | "needs_clarification" | "all";

const PAGE_SIZE = 20;

const FILTER_OPTIONS: { value: QueueFilter; label: string }[] = [
  { value: "reviewable", label: "Actionable Queue" },
  { value: VersionStatus.DRAFT, label: "Draft" },
  { value: VersionStatus.PENDING, label: "Pending" },
  { value: VersionStatus.DEFERRED, label: "Deferred" },
  { value: "needs_clarification", label: "Needs Clarification" },
  { value: VersionStatus.APPROVED, label: "Approved" },
  { value: VersionStatus.REJECTED, label: "Rejected" },
  { value: "all", label: "All Versions" },
];

function isVisibleInFilter(filter: QueueFilter, status: string): boolean {
  if (filter === "all") return true;
  if (filter === "reviewable") {
    return (
      status === VersionStatus.DRAFT ||
      status === VersionStatus.PENDING ||
      status === VersionStatus.DEFERRED ||
      status === "needs_clarification"
    );
  }
  return filter === status;
}

function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleString("en-MY", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

function formatRuleValue(value: unknown): string {
  if (Array.isArray(value)) return value.join(", ");
  if (value !== null && typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function omitKey<T>(record: Record<string, T>, key: string): Record<string, T> {
  const next = { ...record };
  delete next[key];
  return next;
}

export const AdminPage: React.FC = () => {
  const [statusFilter, setStatusFilter] = useState<QueueFilter>("reviewable");
  const [page, setPage] = useState<number>(0);
  const [reviews, setReviews] = useState<AdminReviewQueueItemDto[]>([]);
  const [retrievals, setRetrievals] = useState<RetrievalHistoryItemDto[]>([]);
  const [detailsById, setDetailsById] = useState<Record<string, AdminReviewDetailDto>>({});
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [detailLoadingIds, setDetailLoadingIds] = useState<Record<string, boolean>>({});
  const [notesById, setNotesById] = useState<Record<string, string>>({});
  const [submittingIds, setSubmittingIds] = useState<Record<string, boolean>>({});
  const [loadingReviews, setLoadingReviews] = useState<boolean>(true);
  const [loadingRetrievals, setLoadingRetrievals] = useState<boolean>(true);
  const [reviewsError, setReviewsError] = useState<string | null>(null);
  const [retrievalsError, setRetrievalsError] = useState<string | null>(null);
  const [banner, setBanner] = useState<{ kind: "success" | "danger"; message: string } | null>(
    null
  );
  const [refreshWarning, setRefreshWarning] = useState<string | null>(null);

  const statusFilterRef = useRef<QueueFilter>(statusFilter);
  statusFilterRef.current = statusFilter;
  const pageRef = useRef<number>(page);
  pageRef.current = page;

  const queueReqIdRef = useRef(0);
  const retrievalReqIdRef = useRef(0);
  const cacheGenRef = useRef(0);
  const detailReqByIdRef = useRef<Record<string, number>>({});

  const loadQueue = useCallback(async (filter: QueueFilter, targetPage: number) => {
    const reqId = ++queueReqIdRef.current;
    setLoadingReviews(true);
    setReviewsError(null);
    try {
      const apiStatus = filter === "reviewable" ? undefined : filter;
      const queueItems = await listAdminReviews({
        status: apiStatus,
        skip: targetPage * PAGE_SIZE,
        limit: PAGE_SIZE,
      });
      if (queueReqIdRef.current !== reqId) return;
      cacheGenRef.current += 1;
      setReviews(queueItems);
      setDetailsById({});
      setExpandedId(null);
    } catch (err) {
      if (queueReqIdRef.current !== reqId) return;
      const msg = err instanceof ApiError ? err.message : "Failed to load admin review queue.";
      setReviewsError(msg);
      throw err;
    } finally {
      if (queueReqIdRef.current === reqId) {
        setLoadingReviews(false);
      }
    }
  }, []);

  const loadRetrievals = useCallback(async () => {
    const reqId = ++retrievalReqIdRef.current;
    setLoadingRetrievals(true);
    setRetrievalsError(null);
    try {
      const retrievalItems = await listRetrievalHistory({ limit: 15 });
      if (retrievalReqIdRef.current !== reqId) return;
      setRetrievals(retrievalItems);
    } catch (err) {
      if (retrievalReqIdRef.current !== reqId) return;
      const msg = err instanceof ApiError ? err.message : "Failed to load retrieval history.";
      setRetrievalsError(msg);
    } finally {
      if (retrievalReqIdRef.current === reqId) {
        setLoadingRetrievals(false);
      }
    }
  }, []);

  useEffect(() => {
    void loadQueue(statusFilter, page).catch(() => undefined);
  }, [statusFilter, page, loadQueue]);

  useEffect(() => {
    void loadRetrievals();
  }, [loadRetrievals]);

  const handleRefreshAll = () => {
    setRefreshWarning(null);
    void loadQueue(statusFilterRef.current, pageRef.current).catch(() => undefined);
    void loadRetrievals();
  };

  const handleFilterChange = (nextFilter: QueueFilter) => {
    setStatusFilter(nextFilter);
    setPage(0);
    setRefreshWarning(null);
  };

  const handleToggleDetail = async (itemId: string) => {
    if (expandedId === itemId) {
      setExpandedId(null);
      return;
    }
    setExpandedId(itemId);
    if (detailsById[itemId]) {
      return;
    }
    const gen = cacheGenRef.current;
    const reqId = (detailReqByIdRef.current[itemId] ?? 0) + 1;
    detailReqByIdRef.current[itemId] = reqId;
    setDetailLoadingIds((prev) => ({ ...prev, [itemId]: true }));
    try {
      const detail = await getAdminReviewDetail(itemId);
      if (cacheGenRef.current === gen && detailReqByIdRef.current[itemId] === reqId) {
        setDetailsById((prev) => ({ ...prev, [itemId]: detail }));
      }
    } catch (err) {
      if (cacheGenRef.current === gen && detailReqByIdRef.current[itemId] === reqId) {
        const msg = err instanceof ApiError ? err.message : "Failed to load review details.";
        setBanner({ kind: "danger", message: msg });
      }
    } finally {
      if (detailReqByIdRef.current[itemId] === reqId) {
        setDetailLoadingIds((prev) => omitKey(prev, itemId));
      }
    }
  };

  const handleDecision = async (
    item: AdminReviewQueueItemDto,
    decision: AdminReviewDecision
  ) => {
    if (!item.version_id) {
      return;
    }
    const versionId = item.version_id;
    const wasExpanded = expandedId === item.id;
    setSubmittingIds((prev) => ({ ...prev, [versionId]: true }));
    setBanner(null);
    setRefreshWarning(null);

    try {
      const res = await submitAdminReviewDecision(versionId, {
        decision,
        notes: notesById[versionId]?.trim() || null,
        expected_status: item.review_status as VersionStatus,
      });
      setBanner({
        kind: "success",
        message: `Version v${item.version_number ?? "?"} (${item.title}) transitioned to "${res.review_status}" (audit: ${res.audit_log_id}).`,
      });
      setNotesById((prev) => omitKey(prev, versionId));

      const currentFilter = statusFilterRef.current;
      const currentPage = pageRef.current;
      try {
        await loadQueue(currentFilter, currentPage);
        if (wasExpanded && isVisibleInFilter(currentFilter, res.review_status)) {
          const refreshed = await getAdminReviewDetail(versionId);
          setExpandedId(versionId);
          setDetailsById({ [versionId]: refreshed });
        }
      } catch (refreshErr) {
        const warnMsg =
          refreshErr instanceof ApiError
            ? refreshErr.message
            : "Decision saved, but refreshing the queue failed.";
        setRefreshWarning(warnMsg);
      }
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : "Could not apply review decision. Please refresh and try again.";
      setBanner({ kind: "danger", message: msg });
      if (err instanceof ApiError && err.status === 409) {
        void loadQueue(statusFilterRef.current, pageRef.current).catch(() => undefined);
      }
    } finally {
      setSubmittingIds((prev) => omitKey(prev, versionId));
    }
  };

  return (
    <div className="page-admin">
      <div className="page-header-row">
        <div>
          <h2>Administrator Review Console</h2>
          <p className="page-subtitle">
            Inspect live source retrievals, LLM-extracted draft criteria, and Jev evidence before
            publishing versions for student discovery.
          </p>
        </div>
        <div className="admin-header-actions">
          <Button
            variant="secondary"
            size="sm"
            onClick={handleRefreshAll}
            disabled={loadingReviews || loadingRetrievals}
          >
            <RefreshCw size={14} style={{ marginRight: 6 }} />
            Refresh
          </Button>
          <Badge variant="neutral">Admin Role: Authorized</Badge>
        </div>
      </div>

      {banner && (
        <div
          className={`alert-banner ${banner.kind === "danger" ? "danger-banner" : "success-banner"}`}
        >
          {banner.kind === "danger" ? <AlertCircle size={18} /> : <CheckCircle2 size={18} />}
          <span>{banner.message}</span>
        </div>
      )}

      {refreshWarning && (
        <div className="alert-banner warning-banner">
          <AlertCircle size={18} />
          <span>{refreshWarning}</span>
        </div>
      )}

      {/* Rule 3 Human-in-the-Loop Callout */}
      <div className="alert-banner info-banner">
        <ShieldCheck size={24} className="alert-icon" />
        <div className="alert-content">
          <strong>Rule 3 Compliance: Mandatory Human-in-the-Loop Verification</strong>
          <p>
            Automated crawlers and LLM extraction produce draft versions, and Jev verdicts assist
            verification but <strong>NEVER auto-publish</strong>. A human administrator must
            explicitly approve each version before it replaces the published student-facing record.
          </p>
        </div>
      </div>

      {/* Section 1: Recent Ingestion Retrieval History */}
      <Card
        title="Recent Portal Retrieval History"
        subtitle="Latest crawl attempts captured by the backend ingestion service"
      >
        {retrievalsError ? (
          <div className="alert-banner danger-banner">
            <AlertCircle size={18} />
            <span>{retrievalsError}</span>
          </div>
        ) : loadingRetrievals && retrievals.length === 0 ? (
          <p className="text-sm text-muted">Loading retrieval history...</p>
        ) : retrievals.length === 0 ? (
          <p className="text-sm text-muted">No crawl retrievals recorded yet.</p>
        ) : (
          <div className="sources-table-container">
            <table className="sources-table">
              <thead>
                <tr>
                  <th>Source</th>
                  <th>Target URL</th>
                  <th>Outcome</th>
                  <th>HTTP</th>
                  <th>Retrieved At</th>
                  <th>Details</th>
                </tr>
              </thead>
              <tbody>
                {retrievals.map((ret) => (
                  <tr key={ret.id}>
                    <td>
                      <strong>{ret.source_id}</strong>
                    </td>
                    <td>
                      <a
                        href={ret.url}
                        target="_blank"
                        rel="noreferrer"
                        className="text-link text-sm"
                      >
                        {ret.url} <ExternalLink size={12} />
                      </a>
                    </td>
                    <td>
                      {ret.status === RetrievalStatus.SUCCESS ? (
                        <Badge variant="success">Success</Badge>
                      ) : ret.status === RetrievalStatus.FAILED ? (
                        <Badge variant="danger">Failed</Badge>
                      ) : (
                        <Badge variant="warning">{ret.status}</Badge>
                      )}
                    </td>
                    <td>
                      <span className="text-sm font-mono">{ret.http_status_code ?? "—"}</span>
                    </td>
                    <td>
                      <span className="text-sm">{formatDateTime(ret.retrieved_at)}</span>
                    </td>
                    <td>
                      <span className="text-sm font-mono">
                        {ret.error
                          ? ret.error
                          : ret.content_hash
                            ? `sha256:${ret.content_hash.slice(0, 12)}...`
                            : "—"}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {/* Section 2: Version Review Queue */}
      <Card
        title="Scholarship Version Review Queue"
        subtitle="Compare extracted draft fields against captured snapshots and record auditable sign-offs"
      >
        <div className="review-filter-bar" role="group" aria-label="Review status filter">
          {FILTER_OPTIONS.map((opt) => (
            <button
              key={opt.value}
              type="button"
              aria-pressed={statusFilter === opt.value}
              className={`review-filter-pill ${statusFilter === opt.value ? "active" : ""}`}
              onClick={() => handleFilterChange(opt.value)}
            >
              {opt.label}
            </button>
          ))}
        </div>

        {reviewsError ? (
          <div className="alert-banner danger-banner">
            <AlertCircle size={18} />
            <span>{reviewsError}</span>
          </div>
        ) : loadingReviews ? (
          <p className="text-sm text-muted">Loading candidate versions...</p>
        ) : reviews.length === 0 ? (
          <p className="text-sm text-muted">
            No scholarship versions match the "
            {FILTER_OPTIONS.find((o) => o.value === statusFilter)?.label}" filter.
          </p>
        ) : (
          <div className="review-queue-list">
            {reviews.map((rev) => {
              const itemId = rev.id;
              const detail = detailsById[itemId];
              const isExpanded = expandedId === itemId;
              const isClarificationOnly = rev.version_id === null;
              const isTerminal =
                rev.review_status === VersionStatus.APPROVED ||
                rev.review_status === VersionStatus.REJECTED;
              const isSubmitting = rev.version_id ? Boolean(submittingIds[rev.version_id]) : false;

              return (
                <div key={itemId} className="review-card">
                  <div className="review-card-header">
                    <div>
                      <div className="review-meta-line">
                        <span className="provider-name">{rev.provider}</span>
                        <span className="cycle-badge">
                          {rev.application_cycle && rev.version_number !== null
                            ? `Cycle: ${rev.application_cycle} (v${rev.version_number})`
                            : "Cycle: Unspecified (Clarification)"}
                        </span>
                        <VersionStatusBadge status={rev.review_status} />
                        {rev.freshness === FreshnessStatus.UNCERTAIN ? (
                          <Badge variant="warning">Uncertain Freshness</Badge>
                        ) : (
                          <Badge variant="success">Fresh</Badge>
                        )}
                      </div>
                      <h3 className="review-title">{rev.title}</h3>
                      <div className="review-submeta">
                        <a
                          href={rev.official_portal_url}
                          target="_blank"
                          rel="noreferrer"
                          className="source-url-link"
                        >
                          Source URL: {rev.official_portal_url} <ExternalLink size={12} />
                        </a>
                        <span>Deadline: {formatDateTime(rev.deadline)}</span>
                        <span>Retrieved: {formatDateTime(rev.retrieved_at)}</span>
                      </div>
                    </div>

                    <div className="jev-score-box">
                      <span className="jev-box-label">Jev Evidence Summary:</span>
                      {rev.latest_jev_verdict ? (
                        <JevVerdictBadge verdict={rev.latest_jev_verdict} />
                      ) : (
                        <Badge variant="neutral">Awaiting Jev Check</Badge>
                      )}
                      <div className="jev-confidence-score">
                        Linked checks: <strong>{rev.evidence_check_count}</strong>
                      </div>
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => void handleToggleDetail(itemId)}
                      >
                        {isExpanded ? (
                          <>
                            Hide Details <ChevronUp size={14} style={{ marginLeft: 4 }} />
                          </>
                        ) : (
                          <>
                            {isClarificationOnly
                              ? "Inspect Clarification & Snapshot"
                              : "Inspect Draft & Snapshot"}{" "}
                            <ChevronDown size={14} style={{ marginLeft: 4 }} />
                          </>
                        )}
                      </Button>
                    </div>
                  </div>

                  {isExpanded && (
                    <div className="review-detail-panel">
                      {detailLoadingIds[itemId] && !detail ? (
                        <p className="text-sm text-muted">
                          Loading captured snapshot and details...
                        </p>
                      ) : detail ? (
                        <>
                          {detail.description && (
                            <p className="review-detail-description">{detail.description}</p>
                          )}

                          {detail.clarification_notes.length > 0 && (
                            <div className="alert-banner warning-banner">
                              <HelpCircle size={18} />
                              <div>
                                <strong>Clarification Notes:</strong>{" "}
                                {detail.clarification_notes.join(" | ")}
                              </div>
                            </div>
                          )}

                          <div className="review-detail-grid">
                            <div className="extracted-criteria-box">
                              <span className="box-title">
                                Extracted Criteria ({detail.requirements.length})
                              </span>
                              {detail.requirements.length === 0 ? (
                                <p className="text-sm text-muted">
                                  No structured requirements attached.
                                </p>
                              ) : (
                                <div className="extracted-criteria-list">
                                  {detail.requirements.map((req) => (
                                    <div key={req.id} className="extracted-crit-item">
                                      <div className="crit-item-head">
                                        <strong>
                                          {req.type}{" "}
                                          {req.is_mandatory ? "(Mandatory)" : "(Optional)"}
                                          {req.is_subjective ? " • Subjective" : ""}
                                        </strong>
                                        <code>
                                          {req.operator} {formatRuleValue(req.value)}
                                        </code>
                                      </div>
                                      {req.source_excerpt && (
                                        <blockquote className="crit-excerpt">
                                          "{req.source_excerpt}"
                                        </blockquote>
                                      )}
                                    </div>
                                  ))}
                                </div>
                              )}

                              <span className="box-title" style={{ marginTop: "1rem" }}>
                                Required Documents ({detail.required_documents.length})
                              </span>
                              {detail.required_documents.length === 0 ? (
                                <p className="text-sm text-muted">
                                  No required documents attached.
                                </p>
                              ) : (
                                <ul className="review-doc-list">
                                  {detail.required_documents.map((doc) => (
                                    <li key={doc.id}>
                                      <strong>{doc.name}</strong>{" "}
                                      {doc.is_mandatory ? "(Mandatory)" : "(Optional)"}
                                      {doc.format_instructions
                                        ? ` — ${doc.format_instructions}`
                                        : ""}
                                    </li>
                                  ))}
                                </ul>
                              )}
                            </div>

                            <div className="extracted-criteria-box">
                              <span className="box-title">
                                <FileText size={13} style={{ marginRight: 4 }} />
                                Captured Cleaned Source Snapshot
                              </span>
                              {detail.content_hash && (
                                <div className="text-sm font-mono" style={{ marginBottom: "0.4rem" }}>
                                  Hash: {detail.content_hash}
                                </div>
                              )}
                              <pre className="snapshot-preview-box">
                                {detail.cleaned_snapshot || "No cleaned source snapshot linked."}
                              </pre>

                              {detail.evidence_checks.length > 0 && (
                                <>
                                  <span className="box-title" style={{ marginTop: "1rem" }}>
                                    Jev Evidence Checks ({detail.evidence_checks.length})
                                  </span>
                                  <div className="extracted-criteria-list">
                                    {detail.evidence_checks.map((ev) => (
                                      <div key={ev.id} className="extracted-crit-item">
                                        <div className="crit-item-head">
                                          <JevVerdictBadge verdict={ev.jev_label} />
                                          <span className="text-sm">
                                            Confidence: {(ev.confidence * 100).toFixed(0)}%
                                          </span>
                                        </div>
                                        {ev.evidence_excerpt && (
                                          <blockquote className="crit-excerpt">
                                            "{ev.evidence_excerpt}"
                                          </blockquote>
                                        )}
                                      </div>
                                    ))}
                                  </div>
                                </>
                              )}
                            </div>
                          </div>

                          {detail.audit_history.length > 0 && (
                            <div className="review-audit-box">
                              <span className="box-title">
                                <History size={13} style={{ marginRight: 4 }} />
                                Audit Decision Trail
                              </span>
                              <ul className="review-audit-list">
                                {detail.audit_history.map((entry) => (
                                  <li key={entry.id}>
                                    <strong>{entry.action}</strong> by{" "}
                                    <code>{entry.actor_id ?? "system"}</code> at{" "}
                                    {formatDateTime(entry.timestamp)}
                                    {typeof entry.changes?.notes === "string" &&
                                    entry.changes.notes
                                      ? ` — "${entry.changes.notes}"`
                                      : ""}
                                  </li>
                                ))}
                              </ul>
                            </div>
                          )}
                        </>
                      ) : null}
                    </div>
                  )}

                  {/* Administrator Sign-off Actions */}
                  {isClarificationOnly ? (
                    <div className="review-actions-bar">
                      <span className="text-sm text-muted">
                        Missing application cycle — resolve or re-extract this source with an open
                        application cycle before publishing.
                      </span>
                    </div>
                  ) : (
                    <div className="review-actions-bar">
                      <div className="review-notes-input-wrap">
                        <label htmlFor={`notes-${itemId}`} className="action-prompt">
                          Reviewer Notes:
                        </label>
                        <input
                          id={`notes-${itemId}`}
                          type="text"
                          className="review-notes-input"
                          placeholder={
                            isTerminal
                              ? `Finalized (${rev.review_status})`
                              : "Optional sign-off or deferral reason..."
                          }
                          value={notesById[itemId] ?? ""}
                          onChange={(e) =>
                            setNotesById((prev) => ({
                              ...prev,
                              [itemId]: e.target.value,
                            }))
                          }
                          disabled={isTerminal || isSubmitting}
                        />
                      </div>
                      <div className="action-buttons-group">
                        <Button
                          variant="primary"
                          size="sm"
                          onClick={() => void handleDecision(rev, "approve")}
                          disabled={isTerminal || isSubmitting}
                        >
                          <CheckCircle2 size={14} style={{ marginRight: 4 }} /> Approve Version
                        </Button>

                        <Button
                          variant="secondary"
                          size="sm"
                          onClick={() => void handleDecision(rev, "defer")}
                          disabled={
                            isTerminal ||
                            isSubmitting ||
                            rev.review_status === VersionStatus.DEFERRED
                          }
                        >
                          <HelpCircle size={14} style={{ marginRight: 4 }} /> Defer
                        </Button>

                        <Button
                          variant="danger"
                          size="sm"
                          onClick={() => void handleDecision(rev, "reject")}
                          disabled={isTerminal || isSubmitting}
                        >
                          <XCircle size={14} style={{ marginRight: 4 }} /> Reject
                        </Button>
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}

        {(page > 0 || reviews.length === PAGE_SIZE) && (
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              marginTop: "1rem",
            }}
          >
            <span className="text-sm text-muted">Page {page + 1}</span>
            <div style={{ display: "flex", gap: "0.5rem" }}>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => setPage((p) => Math.max(0, p - 1))}
                disabled={loadingReviews || page === 0}
              >
                Previous
              </Button>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => setPage((p) => p + 1)}
                disabled={loadingReviews || reviews.length < PAGE_SIZE}
              >
                Next
              </Button>
            </div>
          </div>
        )}
      </Card>
    </div>
  );
};
