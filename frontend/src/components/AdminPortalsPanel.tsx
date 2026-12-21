import React, { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Edit3,
  ExternalLink,
  FileUp,
  Globe,
  Pause,
  Play,
  RefreshCw,
  Upload,
  X,
} from "lucide-react";
import {
  AdminCrawlRunStatusDto,
  CrawlModeDto,
  CrawlOutcomeDto,
  ManualImportResponseDto,
  RetrievalHistoryItemDto,
  RetrievalSourceSummaryDto,
  getAdminCrawlRunStatus,
  manualImportPdf,
  manualImportSnapshot,
  manualImportUrl,
  syncAdminSources,
  triggerAdminSourceCrawl,
  updateAdminSource,
} from "../api/adminReviews";
import { ApiError } from "../api/client";
import { Badge, Button, Card, Input, ModalPortal } from "./ui";
import { RetrievalStatus } from "../types";
import { formatMytDateTime } from "../utils/mytDate";
import { sanitizeExternalPortalUrl } from "../utils/scholarshipCoverage";

type ImportTab = "url" | "snapshot" | "pdf";

export interface AdminPortalsPanelProps {
  sources: RetrievalSourceSummaryDto[];
  selectedSourceId: string | null;
  retrievals: RetrievalHistoryItemDto[];
  loadingSources: boolean;
  loadingRetrievals: boolean;
  sourcesError: string | null;
  retrievalsError: string | null;
  onSelectSource: (sourceId: string) => void;
  onRefreshAll: () => Promise<void> | void;
  onRefreshReviews?: () => Promise<void> | void;
}

function getSourceHealthBadge(
  source: RetrievalSourceSummaryDto,
  liveRun?: AdminCrawlRunStatusDto | null
): { label: string; variant: "success" | "warning" | "danger" | "neutral" | "info" } {
  if (source.is_running || liveRun?.status === "running") {
    return { label: "Running", variant: "info" };
  }
  if (source.crawl_mode === "manual_import_only") {
    return { label: "Manual Only", variant: "neutral" };
  }
  if (!source.is_active) {
    return { label: "Paused", variant: "neutral" };
  }
  const outcome = source.last_outcome;
  switch (outcome) {
    case "success_with_items":
      return { label: "Healthy", variant: "success" };
    case "success_no_change":
      return { label: "No Change", variant: "success" };
    case "empty_unexpected":
      return { label: "Empty Unexpected", variant: "warning" };
    case "blocked_403":
      return { label: "Blocked 403", variant: "danger" };
    case "timeout":
      return { label: "Timeout", variant: "warning" };
    case "parse_error":
      return { label: "Parse Error", variant: "danger" };
    case "network_error":
      return { label: "Network Error", variant: "danger" };
    default:
      return { label: "Healthy", variant: "neutral" };
  }
}

function getOutcomeBadge(
  status: string,
  outcome?: CrawlOutcomeDto | string | null
): { label: string; variant: "success" | "warning" | "danger" | "neutral" } {
  switch (outcome) {
    case "success_with_items":
      return { label: "Healthy", variant: "success" };
    case "success_no_change":
      return { label: "No Change", variant: "success" };
    case "empty_unexpected":
      return { label: "Empty Unexpected", variant: "warning" };
    case "blocked_403":
      return { label: "Blocked 403", variant: "danger" };
    case "timeout":
      return { label: "Timeout", variant: "warning" };
    case "parse_error":
      return { label: "Parse Error", variant: "danger" };
    case "network_error":
      return { label: "Network Error", variant: "danger" };
    default:
      if (status === RetrievalStatus.SUCCESS) return { label: "Healthy", variant: "success" };
      if (status === RetrievalStatus.FAILED) return { label: "Failed", variant: "danger" };
      return { label: status, variant: "warning" };
  }
}

export const AdminPortalsPanel: React.FC<AdminPortalsPanelProps> = ({
  sources,
  selectedSourceId,
  retrievals,
  loadingSources,
  loadingRetrievals,
  sourcesError,
  retrievalsError,
  onSelectSource,
  onRefreshAll,
  onRefreshReviews,
}) => {
  const [actionMessage, setActionMessage] = useState<{
    type: "success" | "error";
    text: string;
  } | null>(null);
  const [busySourceId, setBusySourceId] = useState<string | null>(null);
  const [syncingRegistry, setSyncingRegistry] = useState(false);
  const [expandedDiagId, setExpandedDiagId] = useState<string | null>(null);
  const [liveRuns, setLiveRuns] = useState<Record<string, AdminCrawlRunStatusDto>>({});

  // Config editor modal state
  const [editingSource, setEditingSource] = useState<RetrievalSourceSummaryDto | null>(null);
  const [editSchedule, setEditSchedule] = useState("");
  const [editMode, setEditMode] = useState<CrawlModeDto>("automated");
  const [editNotes, setEditNotes] = useState("");
  const [editSeeds, setEditSeeds] = useState("");
  const [savingConfig, setSavingConfig] = useState(false);
  const [configError, setConfigError] = useState<string | null>(null);

  // Manual import modal state
  const [importSource, setImportSource] = useState<RetrievalSourceSummaryDto | null>(null);
  const [importTab, setImportTab] = useState<ImportTab>("url");
  const [importUrl, setImportUrl] = useState("");
  const [importTitle, setImportTitle] = useState("");
  const [importCycle, setImportCycle] = useState("");
  const [importFormat, setImportFormat] = useState<"html" | "text">("html");
  const [importContent, setImportContent] = useState("");
  const [importPdfFile, setImportPdfFile] = useState<File | null>(null);
  const [importing, setImporting] = useState(false);
  const [importError, setImportError] = useState<string | null>(null);

  const pollTimersRef = useRef<Record<string, number>>({});

  useEffect(() => {
    const timers = pollTimersRef.current;
    return () => {
      Object.values(timers).forEach((id) => window.clearInterval(id));
    };
  }, []);

  const selectedSource =
    sources.find((s) => s.source_id === selectedSourceId) ?? sources[0] ?? null;

  const startPollingRun = (sourceId: string, runId: string) => {
    if (pollTimersRef.current[sourceId]) {
      window.clearInterval(pollTimersRef.current[sourceId]);
    }
    const poll = async () => {
      try {
        const statusObj = await getAdminCrawlRunStatus(sourceId, runId);
        setLiveRuns((prev) => ({ ...prev, [sourceId]: statusObj }));
        if (statusObj.status !== "running") {
          window.clearInterval(pollTimersRef.current[sourceId]);
          delete pollTimersRef.current[sourceId];
          setActionMessage({
            type: statusObj.status === "completed" ? "success" : "error",
            text:
              statusObj.status === "completed"
                ? `Crawl run ${runId} finished cleanly.`
                : `Crawl run ${runId} failed: ${statusObj.error || statusObj.outcome || "unknown error"}`,
          });
          await onRefreshAll();
          if (onRefreshReviews) await onRefreshReviews();
        }
      } catch {
        window.clearInterval(pollTimersRef.current[sourceId]);
        delete pollTimersRef.current[sourceId];
      }
    };
    pollTimersRef.current[sourceId] = window.setInterval(() => {
      void poll();
    }, 1500);
  };

  const handleTogglePause = async (source: RetrievalSourceSummaryDto) => {
    setBusySourceId(source.source_id);
    setActionMessage(null);
    try {
      const nextActive = !source.is_active;
      await updateAdminSource(source.source_id, { is_active: nextActive });
      setActionMessage({
        type: "success",
        text: `${source.source_name} ${nextActive ? "resumed for scheduled crawling" : "paused"}.`,
      });
      await onRefreshAll();
    } catch (err) {
      setActionMessage({
        type: "error",
        text: err instanceof ApiError ? err.message : "Could not update source status.",
      });
    } finally {
      setBusySourceId(null);
    }
  };

  const handleTriggerCrawl = async (source: RetrievalSourceSummaryDto) => {
    setBusySourceId(source.source_id);
    setActionMessage(null);
    try {
      const triggered = await triggerAdminSourceCrawl(source.source_id);
      setLiveRuns((prev) => ({
        ...prev,
        [source.source_id]: {
          run_id: triggered.run_id,
          source_id: triggered.source_id,
          portal_key: triggered.portal_key,
          spider_name: triggered.spider_name,
          status: "running",
          started_at: triggered.started_at,
        },
      }));
      setActionMessage({
        type: "success",
        text: `Crawl triggered for ${source.source_name} (run ${triggered.run_id}). Polling progress...`,
      });
      startPollingRun(source.source_id, triggered.run_id);
      await onRefreshAll();
    } catch (err) {
      setActionMessage({
        type: "error",
        text: err instanceof ApiError ? err.message : "Could not trigger crawl.",
      });
    } finally {
      setBusySourceId(null);
    }
  };

  const handleSyncRegistry = async () => {
    setSyncingRegistry(true);
    setActionMessage(null);
    try {
      const summary = await syncAdminSources();
      setActionMessage({
        type: "success",
        text: `Portal registry synced (${summary.inserted} added, ${summary.preserved} existing preserved).`,
      });
      await onRefreshAll();
    } catch (err) {
      setActionMessage({
        type: "error",
        text: err instanceof ApiError ? err.message : "Could not sync portal registry.",
      });
    } finally {
      setSyncingRegistry(false);
    }
  };

  useEffect(() => {
    if (!editingSource && !importSource) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        if (!savingConfig) setEditingSource(null);
        if (!importing) setImportSource(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [editingSource, importSource, savingConfig, importing]);

  const openConfigEditor = (source: RetrievalSourceSummaryDto) => {
    setEditingSource(source);
    setEditSchedule(source.schedule || "0 7 * * *");
    setEditMode(source.crawl_mode || "automated");
    setEditNotes(source.admin_notes || "");
    setEditSeeds((source.seed_urls && source.seed_urls.length > 0 ? source.seed_urls : [source.base_url]).join("\n"));
    setConfigError(null);
  };

  const handleSaveConfig = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingSource) return;
    setSavingConfig(true);
    setConfigError(null);
    setActionMessage(null);
    try {
      const parsedSeeds = editSeeds
        .split(/\r?\n/)
        .map((line) => line.trim())
        .filter(Boolean);
      await updateAdminSource(editingSource.source_id, {
        schedule: editSchedule.trim(),
        crawl_mode: editMode,
        admin_notes: editNotes.trim() || null,
        seed_urls: parsedSeeds,
      });
      setActionMessage({
        type: "success",
        text: `Saved settings for ${editingSource.source_name}.`,
      });
      setEditingSource(null);
      await onRefreshAll();
    } catch (err) {
      setConfigError(err instanceof ApiError ? err.message : "Failed to save source settings.");
    } finally {
      setSavingConfig(false);
    }
  };

  const openManualImport = (source: RetrievalSourceSummaryDto) => {
    setImportSource(source);
    setImportTab("url");
    setImportUrl(source.seed_urls?.[0] || source.base_url || "");
    setImportTitle("");
    setImportCycle("");
    setImportFormat("html");
    setImportContent("");
    setImportPdfFile(null);
    setImportError(null);
  };

  const handleManualImportSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!importSource) return;
    setImporting(true);
    setImportError(null);
    try {
      let res: ManualImportResponseDto;
      if (importTab === "url") {
        res = await manualImportUrl(importSource.source_id, {
          url: importUrl.trim(),
          title: importTitle.trim() || undefined,
          application_cycle: importCycle.trim() || undefined,
        });
      } else if (importTab === "snapshot") {
        res = await manualImportSnapshot(importSource.source_id, {
          url: importUrl.trim(),
          content: importContent,
          content_format: importFormat,
          title: importTitle.trim() || undefined,
          application_cycle: importCycle.trim() || undefined,
        });
      } else {
        if (!importPdfFile) {
          setImportError("Please select a .pdf file to upload.");
          setImporting(false);
          return;
        }
        res = await manualImportPdf(importSource.source_id, {
          file: importPdfFile,
          url: importUrl.trim(),
          title: importTitle.trim() || undefined,
          application_cycle: importCycle.trim() || undefined,
        });
      }

      const createdSummary =
        res.created_version_ids.length > 0
          ? `${res.created_version_ids.length} draft version(s) created`
          : res.clarification_ids.length > 0
            ? `${res.clarification_ids.length} item(s) routed to Needs Clarification`
            : `status: ${res.claim_status}`;
      setActionMessage({
        type: "success",
        text: `Manual import queued for review (${res.extracted_chars} chars, ${createdSummary}).`,
      });
      setImportSource(null);
      await onRefreshAll();
      if (onRefreshReviews) await onRefreshReviews();
    } catch (err) {
      setImportError(err instanceof ApiError ? err.message : "Manual import failed.");
    } finally {
      setImporting(false);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
      <Card
        title="Portals & Source Health"
        subtitle="Manage crawl schedules, pause failing portals, trigger targeted runs, or import snapshots manually."
      >
        <div
          style={{
            display: "flex",
            justifyContent: "flex-end",
            gap: "0.5rem",
            marginBottom: "0.75rem",
            flexWrap: "wrap",
          }}
        >
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => void handleSyncRegistry()}
            disabled={syncingRegistry}
          >
            <RefreshCw size={13} style={{ marginRight: 5 }} />
            {syncingRegistry ? "Syncing..." : "Sync Registry"}
          </Button>
        </div>

        {actionMessage && (
          <div
            className={`alert-banner ${
              actionMessage.type === "success" ? "info-banner" : "danger-banner"
            }`}
            style={{ marginBottom: "0.75rem" }}
            role="status"
          >
            {actionMessage.type === "success" ? (
              <CheckCircle2 size={16} />
            ) : (
              <AlertCircle size={16} />
            )}
            <span>{actionMessage.text}</span>
          </div>
        )}

        {sourcesError && (
          <div className="alert-banner warning-banner" style={{ marginBottom: "0.75rem" }}>
            <AlertCircle size={16} />
            <span>{sourcesError}</span>
          </div>
        )}

        {loadingSources && sources.length === 0 ? (
          <p className="text-sm text-muted">Loading configured scholarship portals...</p>
        ) : sources.length === 0 ? (
          <p className="text-sm text-muted">No scholarship portals configured yet.</p>
        ) : (
          <div className="sources-table-container">
            <table className="sources-table">
              <thead>
                <tr>
                  <th>Portal</th>
                  <th>Health</th>
                  <th>Schedule (MYT)</th>
                  <th>Last Attempt / Success</th>
                  <th>Failures / HTTP</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {sources.map((src) => {
                  const liveRun = liveRuns[src.source_id];
                  const health = getSourceHealthBadge(src, liveRun);
                  const safeBaseUrl = sanitizeExternalPortalUrl(src.base_url);
                  const isRunning = Boolean(src.is_running || liveRun?.status === "running");
                  const isManualOnly = src.crawl_mode === "manual_import_only";
                  const isBusy = busySourceId === src.source_id;
                  const diagOpen = expandedDiagId === src.source_id;
                  const isSelected = selectedSource?.source_id === src.source_id;

                  return (
                    <React.Fragment key={src.source_id}>
                      <tr
                        style={
                          isSelected
                            ? { background: "rgba(253, 196, 8, 0.08)" }
                            : undefined
                        }
                      >
                        <td>
                          <div style={{ display: "flex", flexDirection: "column", gap: "0.15rem" }}>
                            <button
                              type="button"
                              className="text-link"
                              style={{
                                textAlign: "left",
                                background: "none",
                                border: 0,
                                padding: 0,
                                fontWeight: 700,
                                cursor: "pointer",
                              }}
                              onClick={() => onSelectSource(src.source_id)}
                            >
                              {src.source_name}
                            </button>
                            <div style={{ display: "flex", alignItems: "center", gap: "0.4rem" }}>
                              {safeBaseUrl ? (
                                <a
                                  href={safeBaseUrl}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="text-sm text-muted"
                                  style={{ display: "inline-flex", alignItems: "center", gap: 3 }}
                                >
                                  {safeBaseUrl.replace(/^https?:\/\/(www\.)?/, "")}
                                  <ExternalLink size={11} aria-hidden="true" />
                                </a>
                              ) : (
                                <span className="text-sm text-muted">{src.base_url}</span>
                              )}
                            </div>
                          </div>
                        </td>
                        <td>
                          <div style={{ display: "flex", flexDirection: "column", gap: "0.25rem" }}>
                            <Badge variant={health.variant}>{health.label}</Badge>
                            {src.last_item_count !== null && src.last_item_count !== undefined && (
                              <span className="text-sm text-muted">
                                Items: {src.last_item_count}
                              </span>
                            )}
                          </div>
                        </td>
                        <td>
                          <code className="text-sm">{src.schedule || "0 7 * * *"}</code>
                        </td>
                        <td>
                          <div style={{ display: "flex", flexDirection: "column", gap: "0.15rem" }}>
                            <span className="text-sm">
                              Attempt: {formatMytDateTime(src.last_attempted_at)}
                            </span>
                            <span className="text-sm text-muted">
                              Success: {formatMytDateTime(src.last_successful_at)}
                            </span>
                          </div>
                        </td>
                        <td>
                          <div style={{ display: "flex", flexDirection: "column", gap: "0.2rem" }}>
                            <span className="text-sm">
                              Streak: <strong>{src.consecutive_failures ?? 0}</strong>
                            </span>
                            <span className="text-sm font-mono text-muted">
                              HTTP {src.last_http_status ?? "-"}
                            </span>
                            {(src.last_error_summary || src.admin_notes) && (
                              <button
                                type="button"
                                className="text-link text-sm"
                                style={{
                                  display: "inline-flex",
                                  alignItems: "center",
                                  gap: 3,
                                  background: "none",
                                  border: 0,
                                  padding: 0,
                                  cursor: "pointer",
                                }}
                                onClick={() =>
                                  setExpandedDiagId(diagOpen ? null : src.source_id)
                                }
                              >
                                {diagOpen ? (
                                  <>
                                    Hide Details <ChevronUp size={12} />
                                  </>
                                ) : (
                                  <>
                                    Diagnostics <ChevronDown size={12} />
                                  </>
                                )}
                              </button>
                            )}
                          </div>
                        </td>
                        <td>
                          <div
                            style={{
                              display: "flex",
                              flexWrap: "wrap",
                              gap: "0.35rem",
                              alignItems: "center",
                            }}
                          >
                            {!isManualOnly && (
                              <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                disabled={isBusy}
                                onClick={() => void handleTogglePause(src)}
                                aria-label={
                                  src.is_active
                                    ? `Pause ${src.source_name}`
                                    : `Resume ${src.source_name}`
                                }
                              >
                                {src.is_active ? (
                                  <>
                                    <Pause size={12} style={{ marginRight: 4 }} /> Pause
                                  </>
                                ) : (
                                  <>
                                    <Play size={12} style={{ marginRight: 4 }} /> Resume
                                  </>
                                )}
                              </Button>
                            )}
                            <Button
                              type="button"
                              size="sm"
                              variant="primary"
                              disabled={isBusy || isRunning || isManualOnly || !src.is_active}
                              onClick={() => void handleTriggerCrawl(src)}
                            >
                              <RefreshCw size={12} style={{ marginRight: 4 }} />
                              {isRunning ? "Running..." : "Run Crawl Now"}
                            </Button>
                            <Button
                              type="button"
                              size="sm"
                              variant="outline"
                              onClick={() => openManualImport(src)}
                            >
                              <Upload size={12} style={{ marginRight: 4 }} /> Manual Import
                            </Button>
                            <Button
                              type="button"
                              size="sm"
                              variant="outline"
                              onClick={() => openConfigEditor(src)}
                              aria-label={`Edit settings for ${src.source_name}`}
                            >
                              <Edit3 size={12} />
                            </Button>
                          </div>
                        </td>
                      </tr>
                      {diagOpen && (
                        <tr>
                          <td colSpan={6} style={{ background: "rgba(12, 11, 8, 0.03)" }}>
                            <div style={{ display: "flex", flexDirection: "column", gap: "0.35rem" }}>
                              {src.last_error_summary && (
                                <p className="text-sm" style={{ margin: 0, color: "#991b1b" }}>
                                  <strong>Last Error:</strong> {src.last_error_summary}
                                </p>
                              )}
                              {src.admin_notes && (
                                <p className="text-sm text-muted" style={{ margin: 0 }}>
                                  <strong>Admin Notes:</strong> {src.admin_notes}
                                </p>
                              )}
                              {src.seed_urls && src.seed_urls.length > 0 && (
                                <p className="text-sm text-muted" style={{ margin: 0 }}>
                                  <strong>Seed URLs:</strong> {src.seed_urls.join(", ")}
                                </p>
                              )}
                            </div>
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card
        title={
          selectedSource
            ? `Recent Run Log: ${selectedSource.source_name}`
            : "Portal Retrieval History"
        }
        subtitle="Inspect individual retrieval outcomes, HTTP codes, and snapshot hashes (MYT)."
      >
        {retrievalsError ? (
          <div className="alert-banner danger-banner">
            <AlertCircle size={16} />
            <span>{retrievalsError}</span>
          </div>
        ) : loadingRetrievals ? (
          <p className="text-sm text-muted">Loading retrieval history...</p>
        ) : retrievals.length === 0 ? (
          <p className="text-sm text-muted">
            No crawl retrievals recorded yet for {selectedSource?.source_name ?? "this portal"}.
          </p>
        ) : (
          <div className="sources-table-container">
            <table className="sources-table">
              <thead>
                <tr>
                  <th>Target URL</th>
                  <th>Outcome</th>
                  <th>Origin</th>
                  <th>HTTP</th>
                  <th>Retrieved At (MYT)</th>
                  <th>Details</th>
                </tr>
              </thead>
              <tbody>
                {retrievals.map((ret) => {
                  const safeRetUrl = sanitizeExternalPortalUrl(ret.url);
                  const badge = getOutcomeBadge(ret.status, ret.outcome);
                  return (
                    <tr key={ret.id}>
                      <td>
                        {safeRetUrl ? (
                          <a
                            href={safeRetUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-link text-sm"
                          >
                            {safeRetUrl} <ExternalLink size={12} />
                          </a>
                        ) : (
                          <span className="text-sm text-muted">{ret.url}</span>
                        )}
                      </td>
                      <td>
                        <Badge variant={badge.variant}>{badge.label}</Badge>
                      </td>
                      <td>
                        <span className="text-sm text-muted">
                          {ret.retrieval_origin || "automated_crawl"}
                        </span>
                      </td>
                      <td>
                        <span className="text-sm font-mono">{ret.http_status_code ?? "-"}</span>
                      </td>
                      <td>
                        <span className="text-sm">{formatMytDateTime(ret.retrieved_at)}</span>
                      </td>
                      <td>
                        <span className="text-sm font-mono">
                          {ret.error
                            ? ret.error
                            : ret.content_hash
                              ? `sha256:${ret.content_hash.slice(0, 12)}...`
                              : "-"}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {/* Source Config Editor Modal */}
      {editingSource && (
        <ModalPortal>
          <div
            className="lg-modal-backdrop"
            role="presentation"
            onClick={() => {
              if (!savingConfig) setEditingSource(null);
            }}
          >
            <div
              className="lg-modal-card"
              role="dialog"
              aria-modal="true"
              aria-label="Edit Portal Settings"
              style={{ maxWidth: 540, width: "100%" }}
              onClick={(e) => e.stopPropagation()}
            >
              <div className="lg-modal-header">
                <h3 style={{ margin: 0 }}>Edit Portal: {editingSource.source_name}</h3>
                <button
                  type="button"
                  className="btn btn-outline btn-sm"
                  aria-label="Close settings modal"
                  onClick={() => setEditingSource(null)}
                  disabled={savingConfig}
                >
                  <X size={16} />
                </button>
              </div>
              {configError && (
                <div className="alert-banner danger-banner" role="alert">
                  <AlertCircle size={16} />
                  <span>{configError}</span>
                </div>
              )}
              <form onSubmit={handleSaveConfig} style={{ display: "flex", flexDirection: "column", gap: "0.85rem" }}>
                <div className="form-group">
                  <label htmlFor="edit-source-mode" className="form-label">
                    Crawl Mode
                  </label>
                  <select
                    id="edit-source-mode"
                    className="input-field form-select"
                    value={editMode}
                    onChange={(e) => setEditMode(e.target.value as CrawlModeDto)}
                  >
                    <option value="automated">Automated Schedule</option>
                    <option value="manual_import_only">Manual Import Only (Blocked / WAF)</option>
                  </select>
                </div>

                <div className="form-group">
                  <label htmlFor="edit-source-schedule" className="form-label">
                    Cron Schedule (MYT, 5-field)
                  </label>
                  <Input
                    id="edit-source-schedule"
                    value={editSchedule}
                    onChange={(e) => setEditSchedule(e.target.value)}
                    placeholder="0 7 * * *"
                  />
                </div>

                <div className="form-group">
                  <label htmlFor="edit-source-seeds" className="form-label">
                    Seed URLs (one public http/https URL per line)
                  </label>
                  <textarea
                    id="edit-source-seeds"
                    className="input-field"
                    rows={3}
                    value={editSeeds}
                    onChange={(e) => setEditSeeds(e.target.value)}
                  />
                </div>

                <div className="form-group">
                  <label htmlFor="edit-source-notes" className="form-label">
                    Admin Notes
                  </label>
                  <textarea
                    id="edit-source-notes"
                    className="input-field"
                    rows={2}
                    value={editNotes}
                    onChange={(e) => setEditNotes(e.target.value)}
                    placeholder="Optional notes for reviewers or WAF instructions"
                  />
                </div>

                <div className="lg-modal-actions">
                  <Button type="button" variant="outline" onClick={() => setEditingSource(null)} disabled={savingConfig}>
                    Cancel
                  </Button>
                  <Button type="submit" variant="primary" disabled={savingConfig}>
                    {savingConfig ? "Saving..." : "Save Settings"}
                  </Button>
                </div>
              </form>
            </div>
          </div>
        </ModalPortal>
      )}

      {/* Manual Snapshot Import Modal (URL / HTML / PDF) */}
      {importSource && (
        <ModalPortal>
          <div
            className="lg-modal-backdrop"
            role="presentation"
            onClick={() => {
              if (!importing) setImportSource(null);
            }}
          >
            <div
              className="lg-modal-card"
              role="dialog"
              aria-modal="true"
              aria-label="Manual Snapshot Import"
              style={{ maxWidth: 620, width: "100%" }}
              onClick={(e) => e.stopPropagation()}
            >
              <div className="lg-modal-header">
                <h3 style={{ margin: 0 }}>Manual Import: {importSource.source_name}</h3>
                <button
                  type="button"
                  className="btn btn-outline btn-sm"
                  aria-label="Close manual import modal"
                  onClick={() => setImportSource(null)}
                  disabled={importing}
                >
                  <X size={16} />
                </button>
              </div>

              <div className="review-filter-bar" role="tablist" style={{ marginBottom: "0.25rem" }}>
                <button
                  type="button"
                  role="tab"
                  aria-selected={importTab === "url"}
                  className={`review-filter-pill ${importTab === "url" ? "active" : ""}`}
                  onClick={() => setImportTab("url")}
                >
                  <Globe size={13} style={{ marginRight: 4 }} /> Fetch URL
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={importTab === "snapshot"}
                  className={`review-filter-pill ${importTab === "snapshot" ? "active" : ""}`}
                  onClick={() => setImportTab("snapshot")}
                >
                  <Edit3 size={13} style={{ marginRight: 4 }} /> Paste HTML / Text
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={importTab === "pdf"}
                  className={`review-filter-pill ${importTab === "pdf" ? "active" : ""}`}
                  onClick={() => setImportTab("pdf")}
                >
                  <FileUp size={13} style={{ marginRight: 4 }} /> Upload PDF
                </button>
              </div>

              {importError && (
                <div className="alert-banner danger-banner" role="alert">
                  <AlertCircle size={16} />
                  <span>{importError}</span>
                </div>
              )}

              <form onSubmit={handleManualImportSubmit} style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
                <div className="form-group">
                  <label htmlFor="manual-import-url" className="form-label">
                    Official Source URL
                  </label>
                  <Input
                    id="manual-import-url"
                    required
                    value={importUrl}
                    onChange={(e) => setImportUrl(e.target.value)}
                    placeholder="https://www.bnm.gov.my/careers/scholarships"
                  />
                </div>

                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "0.65rem" }}>
                  <div className="form-group">
                    <label htmlFor="manual-import-title" className="form-label">
                      Programme Title (Optional)
                    </label>
                    <Input
                      id="manual-import-title"
                      value={importTitle}
                      onChange={(e) => setImportTitle(e.target.value)}
                      placeholder="e.g. BNM Kijang Scholarship"
                    />
                  </div>
                  <div className="form-group">
                    <label htmlFor="manual-import-cycle" className="form-label">
                      Application Cycle (Optional)
                    </label>
                    <Input
                      id="manual-import-cycle"
                      value={importCycle}
                      onChange={(e) => setImportCycle(e.target.value)}
                      placeholder="e.g. 2027"
                    />
                  </div>
                </div>

                {importTab === "snapshot" && (
                  <>
                    <div className="form-group">
                      <label htmlFor="manual-import-format" className="form-label">
                        Content Format
                      </label>
                      <select
                        id="manual-import-format"
                        className="input-field form-select"
                        value={importFormat}
                        onChange={(e) => setImportFormat(e.target.value as "html" | "text")}
                      >
                        <option value="html">Raw HTML</option>
                        <option value="text">Plain Text</option>
                      </select>
                    </div>
                    <div className="form-group">
                      <label htmlFor="manual-import-content" className="form-label">
                        Announcement HTML or Text
                      </label>
                      <textarea
                        id="manual-import-content"
                        className="input-field"
                        rows={6}
                        required
                        value={importContent}
                        onChange={(e) => setImportContent(e.target.value)}
                        placeholder="Paste official page HTML or cleaned scholarship text..."
                      />
                    </div>
                  </>
                )}

                {importTab === "pdf" && (
                  <div className="form-group">
                    <label htmlFor="manual-import-pdf" className="form-label">
                      Official PDF Brochure / Circular (max 15 MB)
                    </label>
                    <input
                      id="manual-import-pdf"
                      className="input-field"
                      type="file"
                      accept=".pdf,application/pdf"
                      onChange={(e) => setImportPdfFile(e.target.files?.[0] ?? null)}
                    />
                  </div>
                )}

                <p className="text-sm text-muted" style={{ margin: 0 }}>
                  Imported snapshots always enter the Admin Review Queue as Draft versions and are
                  never auto-published.
                </p>

                <div className="lg-modal-actions">
                  <Button type="button" variant="outline" onClick={() => setImportSource(null)} disabled={importing}>
                    Cancel
                  </Button>
                  <Button type="submit" variant="primary" disabled={importing}>
                    {importing ? "Importing..." : "Import to Review Queue"}
                  </Button>
                </div>
              </form>
            </div>
          </div>
        </ModalPortal>
      )}
    </div>
  );
};
