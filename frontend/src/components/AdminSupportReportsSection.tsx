import React, { useState } from "react";
import { Link } from "react-router-dom";
import { AlertCircle, CheckCircle2, Clock, Flag, RotateCcw, XCircle } from "lucide-react";
import { parseProfileApiError } from "../api/profiles";
import { useAdminReports, useUpdateAdminReport } from "../features/reports/hooks";
import { Badge, Button, Card } from "./ui";

const REPORT_FILTERS = [
  { value: "open", label: "Open" },
  { value: "in_review", label: "In Review" },
  { value: "resolved", label: "Resolved" },
  { value: "dismissed", label: "Dismissed" },
  { value: "all", label: "All Reports" },
];

export const AdminSupportReportsSection: React.FC = () => {
  const [statusFilter, setStatusFilter] = useState<string>("open");
  const [notesById, setNotesById] = useState<Record<string, string>>({});
  const [feedback, setFeedback] = useState<{ kind: "success" | "danger"; message: string } | null>(
    null
  );

  const {
    data: reports = [],
    isLoading,
    isError,
    error,
    refetch,
  } = useAdminReports(statusFilter, true);
  const updateReportMutation = useUpdateAdminReport();

  const handleUpdate = async (reportId: string, nextStatus: string) => {
    setFeedback(null);
    try {
      await updateReportMutation.mutateAsync({
        reportId,
        payload: {
          status: nextStatus,
          admin_notes: notesById[reportId]?.trim() || undefined,
        },
      });
      setFeedback({
        kind: "success",
        message: `Report updated to "${nextStatus.replace("_", " ")}".`,
      });
    } catch (err) {
      setFeedback({
        kind: "danger",
        message: parseProfileApiError(err).message,
      });
    }
  };

  return (
    <Card
      title="Student Issue & Data-Correction Reports"
      subtitle="Triage user-reported broken links, deadline updates, and workspace issues. Resolving a report notifies the student in-app."
    >
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "0.75rem",
          flexWrap: "wrap",
          marginBottom: "1rem",
        }}
      >
        <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
          {REPORT_FILTERS.map((opt) => (
            <button
              key={opt.value}
              type="button"
              className={`selector-chip ${statusFilter === opt.value ? "selected" : ""}`}
              onClick={() => setStatusFilter(opt.value)}
            >
              {opt.label}
            </button>
          ))}
        </div>
        <Button type="button" size="sm" variant="outline" onClick={() => void refetch()}>
          <RotateCcw size={13} style={{ marginRight: 5 }} /> Refresh Reports
        </Button>
      </div>

      {feedback && (
        <div
          className={`alert-banner ${feedback.kind === "danger" ? "danger-banner" : "info-banner"}`}
          role={feedback.kind === "danger" ? "alert" : "status"}
          style={{ marginBottom: "0.85rem" }}
        >
          {feedback.kind === "danger" ? <AlertCircle size={16} /> : <CheckCircle2 size={16} />}
          <span>{feedback.message}</span>
        </div>
      )}

      {isLoading ? (
        <p className="text-muted text-sm">Loading student reports…</p>
      ) : isError ? (
        <div className="alert-banner danger-banner" role="alert">
          <AlertCircle size={16} />
          <span>{parseProfileApiError(error).message}</span>
        </div>
      ) : reports.length === 0 ? (
        <p className="text-muted text-sm">
          No support reports match the &ldquo;
          {REPORT_FILTERS.find((f) => f.value === statusFilter)?.label}&rdquo; filter.
        </p>
      ) : (
        <div className="lg-item-list">
          {reports.map((report) => {
            const noteVal = notesById[report.id] ?? report.admin_notes ?? "";
            return (
              <div
                key={report.id}
                className="lg-task-row"
                style={{ flexDirection: "column", alignItems: "stretch", gap: "0.65rem" }}
              >
                <div
                  style={{
                    display: "flex",
                    alignItems: "flex-start",
                    justifyContent: "space-between",
                    gap: "0.75rem",
                    flexWrap: "wrap",
                  }}
                >
                  <div>
                    <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                      <Flag size={14} aria-hidden="true" />
                      <strong>{report.subject}</strong>
                      <Badge variant="neutral">{report.category}</Badge>
                    </div>
                    <div className="text-muted text-sm" style={{ marginTop: "0.2rem" }}>
                      Reported by {report.reporter_name || "Student"}
                      {report.reporter_email ? ` (${report.reporter_email})` : ""} ·{" "}
                      {new Date(report.created_at).toLocaleString("en-MY", {
                        timeZone: "Asia/Kuala_Lumpur",
                        dateStyle: "medium",
                        timeStyle: "short",
                      })}{" "}
                      MYT
                    </div>
                    {report.scholarship_id && (
                      <div className="text-sm" style={{ marginTop: "0.2rem" }}>
                        Linked scholarship:{" "}
                        <Link to={`/scholarships/${report.scholarship_id}`} className="portal-link">
                          {report.scholarship_title || report.scholarship_id}
                        </Link>
                      </div>
                    )}
                  </div>
                  <Badge
                    variant={
                      report.status === "resolved"
                        ? "success"
                        : report.status === "in_review"
                          ? "warning"
                          : report.status === "dismissed"
                            ? "neutral"
                            : "info"
                    }
                  >
                    {report.status.replace("_", " ")}
                  </Badge>
                </div>

                <p style={{ margin: 0, fontSize: "0.86rem", lineHeight: 1.5 }}>
                  {report.description}
                </p>

                <div
                  style={{
                    display: "flex",
                    gap: "0.6rem",
                    alignItems: "center",
                    flexWrap: "wrap",
                  }}
                >
                  <input
                    type="text"
                    className="input-field"
                    style={{ flex: "1 1 240px" }}
                    aria-label={`Resolution notes for ${report.subject}`}
                    placeholder="Add reviewer resolution notes (shared with student when resolved)..."
                    value={noteVal}
                    onChange={(e) =>
                      setNotesById((prev) => ({ ...prev, [report.id]: e.target.value }))
                    }
                  />
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={updateReportMutation.isPending || report.status === "in_review"}
                    onClick={() => void handleUpdate(report.id, "in_review")}
                  >
                    <Clock size={13} style={{ marginRight: 4 }} /> In Review
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="primary"
                    disabled={updateReportMutation.isPending}
                    onClick={() => void handleUpdate(report.id, "resolved")}
                  >
                    <CheckCircle2 size={13} style={{ marginRight: 4 }} /> Resolve
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="danger"
                    disabled={updateReportMutation.isPending}
                    onClick={() => void handleUpdate(report.id, "dismissed")}
                  >
                    <XCircle size={13} style={{ marginRight: 4 }} /> Dismiss
                  </Button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </Card>
  );
};
