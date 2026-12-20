import React, { useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertCircle,
  CheckCircle2,
  Flag,
  HelpCircle,
  LifeBuoy,
  RotateCcw,
  Send,
  Trash2,
} from "lucide-react";
import { parseProfileApiError } from "../api/profiles";
import { Badge, Button } from "../components/ui";
import { useAuth } from "../features/auth/AuthContext";
import { usePublishedScholarships } from "../features/profile/hooks";
import {
  useCreateSupportReport,
  useDeleteSupportReport,
  useMyReports,
} from "../features/reports/hooks";
import "../styles/liquid-glass-dashboard.css";

const REPORT_CATEGORIES = [
  "Scholarship Data Correction",
  "Bug or Technical Issue",
  "Eligibility & Profile Help",
  "Document Checklist Help",
  "General Support / Feedback",
];

const QUICK_FAQS = [
  {
    q: "Why does a scholarship say 'Not Disclosed' or 'Needs Clarification'?",
    a: "ScholarPal evaluates eligibility deterministically. If a required field (such as household income or CGPA) is missing or optional, we never guess. Update your Profile or use the Clarification chips on the scholarship page.",
  },
  {
    q: "Can ScholarPal submit my scholarship application automatically?",
    a: "No. ScholarPal organizes requirements, checklists, and deadlines, while final submissions must always be completed directly on the official provider portal.",
  },
  {
    q: "How do I report an outdated scholarship deadline or broken portal link?",
    a: "Select 'Scholarship Data Correction', optionally pick the affected scholarship below, and submit. Administrators review reports directly from the Admin Console and notify you once resolved.",
  },
];

function formatMytTimestamp(iso: string): string {
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return iso;
  return new Date(ms).toLocaleString("en-MY", {
    timeZone: "Asia/Kuala_Lumpur",
    dateStyle: "medium",
    timeStyle: "short",
  });
}

function renderStatusBadge(status: string) {
  if (status === "resolved") return <Badge variant="success">Resolved</Badge>;
  if (status === "in_review") return <Badge variant="warning">In Review</Badge>;
  if (status === "dismissed") return <Badge variant="neutral">Dismissed</Badge>;
  return <Badge variant="info">Open</Badge>;
}

export function ReportPage(): React.ReactElement {
  const { user, isAuthenticated } = useAuth();
  const [category, setCategory] = useState(REPORT_CATEGORIES[0]);
  const [scholarshipId, setScholarshipId] = useState("");
  const [subject, setSubject] = useState("");
  const [description, setDescription] = useState("");
  const [submitNotice, setSubmitNotice] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const {
    data: reports = [],
    isLoading: reportsLoading,
    isError: reportsError,
    error: reportsLoadError,
    refetch: refetchReports,
  } = useMyReports(isAuthenticated);
  const { data: scholarships = [] } = usePublishedScholarships(true);
  const createReportMutation = useCreateSupportReport();
  const deleteReportMutation = useDeleteSupportReport();

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedSubject = subject.trim();
    const trimmedDesc = description.trim();
    if (trimmedSubject.length < 3 || trimmedDesc.length < 5) {
      setSubmitError("Please provide a subject (min 3 characters) and details (min 5 characters).");
      return;
    }

    setSubmitError(null);
    setSubmitNotice(null);
    try {
      await createReportMutation.mutateAsync({
        category,
        subject: trimmedSubject,
        description: trimmedDesc,
        scholarship_id: scholarshipId || null,
      });
      setSubject("");
      setDescription("");
      setScholarshipId("");
      setSubmitNotice(
        "Report submitted and saved to your account. You will receive an in-app notification once an administrator reviews it."
      );
    } catch (err) {
      setSubmitError(parseProfileApiError(err).message);
    }
  };

  const handleDelete = async (reportId: string) => {
    setSubmitError(null);
    setSubmitNotice(null);
    try {
      await deleteReportMutation.mutateAsync(reportId);
    } catch (err) {
      setSubmitError(parseProfileApiError(err).message);
    }
  };

  return (
    <div className="lg-dashboard">
      <section className="lg-glass-panel">
        <div className="lg-panel-header">
          <h1 className="lg-explore-title" style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <LifeBuoy size={22} aria-hidden="true" />
            <span>Report an Issue &amp; Help Support</span>
          </h1>
          <p className="lg-panel-subtitle">
            Flag outdated scholarship details, report technical issues, or track responses from the
            ScholarPal review team{user?.full_name ? `, ${user.full_name}` : ""}.
          </p>
        </div>
      </section>

      <div className="lg-bottom-split">
        <section className="lg-glass-panel" aria-label="Submit a report or support request">
          <div className="lg-panel-header">
            <h2 className="lg-section-title" style={{ display: "flex", alignItems: "center", gap: 7 }}>
              <Flag size={17} aria-hidden="true" />
              <span>Submit a Report</span>
            </h2>
            <p className="lg-panel-subtitle">
              Reports are saved directly to ScholarPal&apos;s review queue for administrator triage.
            </p>
          </div>

          {submitError && (
            <div className="alert-banner danger-banner" role="alert">
              <AlertCircle size={16} aria-hidden="true" />
              <span>{submitError}</span>
            </div>
          )}

          {submitNotice && (
            <div
              className="lg-live-item"
              role="status"
              style={{
                background: "rgba(255, 244, 198, 0.9)",
                borderColor: "rgba(253, 196, 8, 0.7)",
              }}
            >
              <span
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 8,
                  fontSize: "0.84rem",
                  fontWeight: 600,
                }}
              >
                <CheckCircle2 size={17} aria-hidden="true" />
                {submitNotice}
              </span>
            </div>
          )}

          <form
            onSubmit={handleSubmit}
            style={{ display: "flex", flexDirection: "column", gap: "0.9rem" }}
          >
            <label
              style={{ display: "flex", flexDirection: "column", gap: 6, fontSize: "0.82rem", fontWeight: 600 }}
            >
              <span>Category</span>
              <select
                value={category}
                onChange={(e) => setCategory(e.target.value)}
                className="lg-about-select"
              >
                {REPORT_CATEGORIES.map((cat) => (
                  <option key={cat} value={cat}>
                    {cat}
                  </option>
                ))}
              </select>
            </label>

            <label
              style={{ display: "flex", flexDirection: "column", gap: 6, fontSize: "0.82rem", fontWeight: 600 }}
            >
              <span>Related Scholarship (Optional)</span>
              <select
                value={scholarshipId}
                onChange={(e) => setScholarshipId(e.target.value)}
                className="lg-about-select"
              >
                <option value="">Not tied to a specific scholarship</option>
                {scholarships.map((sch) => (
                  <option key={sch.id} value={sch.id}>
                    {sch.title} ({sch.provider})
                  </option>
                ))}
              </select>
            </label>

            <label
              style={{ display: "flex", flexDirection: "column", gap: 6, fontSize: "0.82rem", fontWeight: 600 }}
            >
              <span>Subject</span>
              <input
                type="text"
                required
                minLength={3}
                maxLength={255}
                value={subject}
                onChange={(e) => {
                  setSubject(e.target.value);
                  setSubmitNotice(null);
                }}
                placeholder="Brief summary of the issue or scholarship update"
                className="lg-about-input"
              />
            </label>

            <label
              style={{ display: "flex", flexDirection: "column", gap: 6, fontSize: "0.82rem", fontWeight: 600 }}
            >
              <span>Details</span>
              <textarea
                required
                minLength={5}
                maxLength={4000}
                rows={4}
                value={description}
                onChange={(e) => {
                  setDescription(e.target.value);
                  setSubmitNotice(null);
                }}
                placeholder="Include official portal links, steps to reproduce, or what needs correction..."
                className="lg-rich-textarea"
              />
            </label>

            <div>
              <Button
                type="submit"
                variant="primary"
                size="sm"
                disabled={createReportMutation.isPending}
              >
                <Send size={15} style={{ marginRight: 6 }} aria-hidden="true" />
                {createReportMutation.isPending ? "Submitting..." : "Submit Report"}
              </Button>
            </div>
          </form>

          <div className="lg-live-list" style={{ marginTop: "0.75rem" }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
              <p className="lg-panel-subtitle" style={{ fontWeight: 700 }}>
                Your Submitted Reports ({reports.length})
              </p>
            </div>

            {reportsLoading ? (
              <p className="lg-panel-subtitle">Loading your submitted reports…</p>
            ) : reportsError ? (
              <div className="alert-banner danger-banner" role="alert">
                <AlertCircle size={15} />
                <span>{parseProfileApiError(reportsLoadError).message}</span>
                <Button type="button" size="sm" variant="outline" onClick={() => void refetchReports()}>
                  <RotateCcw size={13} style={{ marginRight: 4 }} /> Retry
                </Button>
              </div>
            ) : reports.length === 0 ? (
              <p className="lg-panel-subtitle">
                No reports submitted yet. Any data corrections or bug reports you submit will be
                tracked here with live administrator status updates.
              </p>
            ) : (
              reports.map((report) => (
                <div
                  key={report.id}
                  className="lg-live-item"
                  style={{ flexDirection: "column", alignItems: "stretch", gap: "0.45rem" }}
                >
                  <div
                    style={{
                      display: "flex",
                      alignItems: "flex-start",
                      justifyContent: "space-between",
                      gap: "0.6rem",
                    }}
                  >
                    <div className="lg-live-item-main">
                      <strong>{report.subject}</strong>
                      <small>
                        {report.category} · {formatMytTimestamp(report.created_at)} MYT
                      </small>
                      {report.scholarship_id && (
                        <small>
                          Linked scholarship:{" "}
                          <Link to={`/scholarships/${report.scholarship_id}`} className="portal-link">
                            {report.scholarship_title || report.scholarship_id}
                          </Link>
                        </small>
                      )}
                    </div>
                    <div style={{ display: "flex", alignItems: "center", gap: "0.45rem", flexShrink: 0 }}>
                      {renderStatusBadge(report.status)}
                      <button
                        type="button"
                        className="lg-collapse-btn"
                        title="Delete report"
                        aria-label={`Delete report ${report.subject}`}
                        disabled={deleteReportMutation.isPending}
                        onClick={() => void handleDelete(report.id)}
                      >
                        <Trash2 size={13} />
                      </button>
                    </div>
                  </div>
                  <p style={{ margin: 0, fontSize: "0.8rem", color: "#4e493f", lineHeight: 1.45 }}>
                    {report.description}
                  </p>
                  {report.admin_notes && (
                    <div
                      style={{
                        padding: "0.5rem 0.65rem",
                        borderRadius: 10,
                        background: "rgba(253, 196, 8, 0.14)",
                        border: "1px solid rgba(253, 196, 8, 0.35)",
                        fontSize: "0.78rem",
                        color: "#0c0b08",
                      }}
                    >
                      <strong>Reviewer response:</strong> {report.admin_notes}
                    </div>
                  )}
                </div>
              ))
            )}
          </div>
        </section>

        <section className="lg-glass-panel" aria-label="Help and support FAQ">
          <div className="lg-panel-header">
            <h2 className="lg-section-title" style={{ display: "flex", alignItems: "center", gap: 7 }}>
              <HelpCircle size={17} aria-hidden="true" />
              <span>Help &amp; Support FAQ</span>
            </h2>
            <p className="lg-panel-subtitle">
              Quick answers to common questions about ScholarPal
            </p>
          </div>

          <div className="lg-live-list">
            {QUICK_FAQS.map((item) => (
              <div
                key={item.q}
                className="lg-live-item"
                style={{
                  flexDirection: "column",
                  alignItems: "flex-start",
                  gap: 4,
                  padding: "0.85rem 0.95rem",
                }}
              >
                <strong style={{ fontSize: "0.84rem" }}>{item.q}</strong>
                <p style={{ fontSize: "0.78rem", lineHeight: 1.5, color: "#5c574e", margin: 0 }}>
                  {item.a}
                </p>
              </div>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}
