import React, { useEffect, useMemo, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  Calendar,
  ExternalLink,
  Plus,
  RotateCcw,
  Search,
  ShieldAlert,
  Trash2,
  X,
} from "lucide-react";
import { parseProfileApiError } from "../api/profiles";
import { ReadinessBar } from "../components/ReadinessBar";
import { StageBadge } from "../components/StatusBadges";
import { Button, Input } from "../components/ui";
import {
  useApplications,
  useDeleteApplication,
  useUpdateApplication,
} from "../features/applications/hooks";
import { useAuth } from "../features/auth/AuthContext";
import { useMyProfile } from "../features/profile/hooks";
import { ApplicationStage } from "../types";
import type { ApplicationRead } from "../types/api";
import {
  loadSupplementaryProfile,
  subscribeProfileMediaChanges,
} from "../utils/profileMedia";

const STAGES: ApplicationStage[] = [
  ApplicationStage.SAVED,
  ApplicationStage.PREPARING,
  ApplicationStage.SUBMITTED,
  ApplicationStage.INTERVIEW,
  ApplicationStage.OFFERED,
  ApplicationStage.UNSUCCESSFUL,
  ApplicationStage.WITHDRAWN,
];

type SortOption = "updated_desc" | "deadline_asc" | "deadline_desc";

const dateFormatter = new Intl.DateTimeFormat("en-MY", {
  timeZone: "Asia/Kuala_Lumpur",
  day: "numeric",
  month: "short",
  year: "numeric",
});

function formatDate(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return null;
  return dateFormatter.format(new Date(ms));
}

export const ApplicationsPage: React.FC = () => {
  const { hash } = useLocation();
  const { user, isAuthenticated } = useAuth();
  const { data: studentProfile } = useMyProfile(isAuthenticated);
  const {
    data: applications = [],
    isLoading,
    isError,
    error,
    refetch,
  } = useApplications();

  const [qualifications, setQualifications] = useState(
    () => loadSupplementaryProfile(user?.id).academicQualifications
  );

  useEffect(() => {
    const sync = () =>
      setQualifications(loadSupplementaryProfile(user?.id).academicQualifications);
    sync();
    return subscribeProfileMediaChanges(sync);
  }, [user?.id]);

  const updateApplicationMutation = useUpdateApplication();
  const deleteApplicationMutation = useDeleteApplication();

  // Search, filter & sort state
  const [searchQuery, setSearchQuery] = useState("");
  const [stageFilter, setStageFilter] = useState<string>("ALL");
  const [sortBy, setSortBy] = useState<SortOption>("updated_desc");
  const [actionError, setActionError] = useState<string | null>(null);

  // Rule 7 Official Portal Submission Confirmation Modal state
  const [pendingSubmitApp, setPendingSubmitApp] = useState<ApplicationRead | null>(null);
  const [submissionRefInput, setSubmissionRefInput] = useState("");
  const [submitModalError, setSubmitModalError] = useState<string | null>(null);

  useEffect(() => {
    if (hash && !isLoading) {
      document.getElementById(hash.slice(1))?.scrollIntoView({
        block: "center",
        inline: "nearest",
      });
    }
  }, [hash, isLoading, applications.length]);

  const filteredAndSorted = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const list = applications.filter((app) => {
      const title = (app.scholarship_title || app.scholarship_id).toLowerCase();
      const provider = (app.scholarship_provider || "").toLowerCase();
      const matchesSearch = !q || title.includes(q) || provider.includes(q);
      const matchesStage = stageFilter === "ALL" || app.stage === stageFilter;
      return matchesSearch && matchesStage;
    });

    list.sort((a, b) => {
      if (sortBy === "updated_desc") {
        return Date.parse(b.updated_at) - Date.parse(a.updated_at);
      }
      const aDead = a.scholarship_deadline ? Date.parse(a.scholarship_deadline) : Number.POSITIVE_INFINITY;
      const bDead = b.scholarship_deadline ? Date.parse(b.scholarship_deadline) : Number.POSITIVE_INFINITY;
      if (sortBy === "deadline_asc") {
        return aDead - bDead;
      }
      const aDesc = a.scholarship_deadline ? Date.parse(a.scholarship_deadline) : Number.NEGATIVE_INFINITY;
      const bDesc = b.scholarship_deadline ? Date.parse(b.scholarship_deadline) : Number.NEGATIVE_INFINITY;
      return bDesc - aDesc;
    });

    return list;
  }, [applications, searchQuery, stageFilter, sortBy]);

  const visibleStages =
    stageFilter === "ALL"
      ? STAGES
      : STAGES.filter((s) => s === stageFilter);

  const hasActiveFilters =
    searchQuery.trim() !== "" || stageFilter !== "ALL" || sortBy !== "updated_desc";

  const clearFilters = () => {
    setSearchQuery("");
    setStageFilter("ALL");
    setSortBy("updated_desc");
  };

  const handleStageTransition = async (app: ApplicationRead, newStage: ApplicationStage) => {
    if (app.stage === newStage) return;
    setActionError(null);

    // Rule 7: Explicit confirmation dialog before moving to Submitted
    if (newStage === ApplicationStage.SUBMITTED) {
      setPendingSubmitApp(app);
      setSubmissionRefInput(app.submission_reference ?? "");
      setSubmitModalError(null);
      return;
    }

    try {
      await updateApplicationMutation.mutateAsync({
        id: app.id,
        payload: { stage: newStage },
      });
    } catch (err) {
      setActionError(parseProfileApiError(err).message);
    }
  };

  const handleConfirmPortalSubmission = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!pendingSubmitApp) return;
    setSubmitModalError(null);
    setActionError(null);

    try {
      await updateApplicationMutation.mutateAsync({
        id: pendingSubmitApp.id,
        payload: {
          stage: ApplicationStage.SUBMITTED,
          submitted_at: pendingSubmitApp.submitted_at || new Date().toISOString(),
          submission_reference: submissionRefInput.trim() || null,
        },
      });
      setPendingSubmitApp(null);
      setSubmissionRefInput("");
    } catch (err) {
      setSubmitModalError(parseProfileApiError(err).message);
    }
  };

  const handleDeleteApplication = async (app: ApplicationRead) => {
    const label = app.scholarship_title || app.scholarship_id;
    if (!window.confirm(`Remove "${label}" from your tracked applications?`)) {
      return;
    }
    setActionError(null);
    try {
      await deleteApplicationMutation.mutateAsync(app.id);
    } catch (err) {
      setActionError(parseProfileApiError(err).message);
    }
  };

  if (isLoading) {
    return (
      <div className="auth-loading-state" role="status" aria-live="polite">
        <div className="loading-spinner" />
        <p>Loading your tracked applications...</p>
      </div>
    );
  }

  if (isError) {
    return (
      <div className="page-applications">
        <div className="alert-banner danger-banner" role="alert">
          <AlertCircle size={18} />
          <span>Failed to load applications: {parseProfileApiError(error).message}</span>
          <Button type="button" variant="outline" size="sm" onClick={() => refetch()}>
            <RotateCcw size={14} style={{ marginRight: 6 }} /> Retry
          </Button>
        </div>
      </div>
    );
  }

  return (
    <div className="page-applications">
      <div className="page-header-row">
        <div>
          <h2>Application Lifecycle Board</h2>
          <p className="page-subtitle">
            Manage your scholarship application milestones across the 7 lifecycle stages.
          </p>
        </div>
        <div>
          <Link to="/scholarships">
            <Button size="sm">
              <Plus size={14} style={{ marginRight: 6 }} /> Track Another Scholarship
            </Button>
          </Link>
        </div>
      </div>

      {/* Official Portal Submission Boundary Banner (Rule 7) */}
      <div className="alert-banner info-banner">
        <ShieldAlert size={20} className="alert-icon" />
        <div className="alert-content">
          <strong>Official Portal Submission Boundary (Rule 7 Compliance):</strong>
          <p>
            ScholarPal is an advisory preparation companion. ScholarPal never performs automated
            submissions or stores portal credentials. When you complete an application on the
            sponsor&apos;s official portal, update the card here to <strong>Submitted</strong> with
            explicit confirmation.
          </p>
        </div>
      </div>

      {actionError && (
        <div className="alert-banner danger-banner" role="alert">
          <AlertCircle size={18} />
          <span>{actionError}</span>
        </div>
      )}

      {/* Search, Filter & Sort Controls */}
      <div
        className="applications-toolbar"
        style={{
          display: "flex",
          gap: "0.75rem",
          flexWrap: "wrap",
          alignItems: "center",
          marginBottom: "1.25rem",
        }}
      >
        <div style={{ position: "relative", flex: "1 1 240px", minWidth: 200 }}>
          <Search
            size={15}
            aria-hidden="true"
            style={{
              position: "absolute",
              left: 12,
              top: "50%",
              transform: "translateY(-50%)",
              color: "#5C574E",
            }}
          />
          <Input
            type="search"
            aria-label="Search applications by scholarship name"
            placeholder="Search by scholarship title or provider..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            style={{ paddingLeft: "2.1rem" }}
          />
        </div>

        <select
          aria-label="Filter by stage"
          className="form-select"
          style={{ width: "auto", minWidth: 160 }}
          value={stageFilter}
          onChange={(e) => setStageFilter(e.target.value)}
        >
          <option value="ALL">All Stages ({applications.length})</option>
          {STAGES.map((stage) => (
            <option key={stage} value={stage}>
              {stage}
            </option>
          ))}
        </select>

        <select
          aria-label="Sort applications"
          className="form-select"
          style={{ width: "auto", minWidth: 185 }}
          value={sortBy}
          onChange={(e) => setSortBy(e.target.value as SortOption)}
        >
          <option value="updated_desc">Sort: Recently Updated</option>
          <option value="deadline_asc">Sort: Nearest Deadline</option>
          <option value="deadline_desc">Sort: Latest Deadline</option>
        </select>

        {hasActiveFilters && (
          <Button type="button" variant="outline" size="sm" onClick={clearFilters}>
            <X size={14} style={{ marginRight: 4 }} /> Clear Filters
          </Button>
        )}
      </div>

      {/* Empty States */}
      {applications.length === 0 ? (
        <div
          className="alert-banner info-banner"
          style={{ justifyContent: "space-between", alignItems: "center" }}
        >
          <div>
            <strong>No tracked applications yet.</strong>
            <p style={{ margin: "0.25rem 0 0" }}>
              Browse scholarships and click &ldquo;Track Application&rdquo; to start preparing your
              documents and milestones.
            </p>
          </div>
          <Link to="/scholarships">
            <Button size="sm">Explore Scholarships</Button>
          </Link>
        </div>
      ) : filteredAndSorted.length === 0 ? (
        <div
          className="alert-banner info-banner"
          style={{ justifyContent: "space-between", alignItems: "center" }}
        >
          <div>
            <strong>No applications match your current filters.</strong>
          </div>
          <Button type="button" variant="outline" size="sm" onClick={clearFilters}>
            Clear Filters
          </Button>
        </div>
      ) : (
        /* 7-Stage Kanban Board */
        <div className="kanban-board-scroll">
          <div className="kanban-board">
            {visibleStages.map((stage) => {
              const stageApps = filteredAndSorted.filter((a) => a.stage === stage);

              return (
                <div key={stage} className={`kanban-column stage-${stage.toLowerCase()}`}>
                  <div className="kanban-column-header">
                    <div className="col-header-title">
                      <span className="col-name">{stage}</span>
                      <span className="col-count">{stageApps.length}</span>
                    </div>
                  </div>

                  <div className="kanban-cards-list">
                    {stageApps.length === 0 ? (
                      <div className="kanban-empty-slot">No applications</div>
                    ) : (
                      stageApps.map((app) => {
                        const appStage = app.stage ?? ApplicationStage.SAVED;
                        const currentStageIndex = STAGES.indexOf(appStage);
                        const deadlineLabel = formatDate(app.scholarship_deadline);
                        const updatedLabel = formatDate(app.updated_at);

                        return (
                          <div key={app.id} id={`application-${app.id}`} className="kanban-card">
                            <div
                              style={{
                                display: "flex",
                                justifyContent: "space-between",
                                alignItems: "flex-start",
                                gap: "0.5rem",
                              }}
                            >
                              <div className="card-sponsor">
                                {app.scholarship_provider || "Provider unavailable"}
                              </div>
                              <button
                                type="button"
                                className="btn-icon danger"
                                title="Delete application"
                                aria-label={`Delete ${app.scholarship_title || app.scholarship_id}`}
                                onClick={() => handleDeleteApplication(app)}
                                disabled={deleteApplicationMutation.isPending}
                              >
                                <Trash2 size={14} />
                              </button>
                            </div>

                            <h4 className="card-sch-title">
                              <Link to={`/scholarships/${app.scholarship_id}`}>
                                {app.scholarship_title || app.scholarship_id}
                              </Link>
                            </h4>

                            <div
                              style={{
                                display: "flex",
                                alignItems: "center",
                                gap: "0.4rem",
                                flexWrap: "wrap",
                                marginBottom: "0.5rem",
                              }}
                            >
                              <StageBadge stage={appStage} />
                              <span className="card-cycle-badge" style={{ marginBottom: 0 }}>
                                {app.application_cycle
                                  ? `Cycle: ${app.application_cycle}`
                                  : "Cycle unavailable"}
                              </span>
                            </div>

                            <div
                              style={{
                                fontSize: "0.8rem",
                                color: "#4E493F",
                                display: "flex",
                                flexDirection: "column",
                                gap: "0.2rem",
                                marginBottom: "0.6rem",
                              }}
                            >
                              <span>
                                <Calendar
                                  size={12}
                                  style={{ verticalAlign: "-1px", marginRight: 4 }}
                                />
                                Deadline: <strong>{deadlineLabel || "Not recorded"}</strong>
                              </span>
                              {updatedLabel && <span>Updated: {updatedLabel}</span>}
                            </div>

                            {/* Authoritative Backend Document Readiness Bar */}
                            <div className="card-readiness-wrapper">
                              <ReadinessBar readiness={app.readiness ?? null} compact={true} />
                            </div>

                            {/* Applicant Academic Qualifications Summary */}
                            {(qualifications.length > 0 || studentProfile?.study_level) && (
                              <div className="lg-app-qual-strip">
                                <span className="lg-app-qual-heading">
                                  Applicant Qualifications
                                </span>
                                <div className="lg-app-qual-chips">
                                  {qualifications.length > 0 ? (
                                    qualifications.map((q) => (
                                      <span
                                        key={q.id}
                                        className={`lg-app-qual-chip ${
                                          q.status === "Ongoing" ? "is-ongoing" : ""
                                        }`}
                                      >
                                        <span>
                                          {q.status === "Ongoing"
                                            ? `Ongoing: ${q.level}`
                                            : `${q.level} (${q.status})`}
                                        </span>
                                        {q.program && <span>· {q.program}</span>}
                                      </span>
                                    ))
                                  ) : (
                                    <span className="lg-app-qual-chip is-ongoing">
                                      Ongoing: {studentProfile?.study_level}
                                      {studentProfile?.field_of_study
                                        ? ` · ${studentProfile.field_of_study}`
                                        : ""}
                                    </span>
                                  )}
                                </div>
                              </div>
                            )}

                            {/* Portal Submission Reference Tag */}
                            {app.submission_reference && (
                              <div className="card-ref-badge">
                                <span>Ref: </span>
                                <code>{app.submission_reference}</code>
                              </div>
                            )}

                            {/* Interactive Stage Transition Controls */}
                            <div className="card-stage-controls">
                              <div className="stage-select-wrapper">
                                <label
                                  htmlFor={`stage-select-${app.id}`}
                                  className="stage-select-label"
                                >
                                  Move stage:
                                </label>
                                <select
                                  id={`stage-select-${app.id}`}
                                  className="stage-select"
                                  value={appStage}
                                  disabled={updateApplicationMutation.isPending}
                                  onChange={(e) =>
                                    handleStageTransition(app, e.target.value as ApplicationStage)
                                  }
                                >
                                  {STAGES.map((s) => (
                                    <option key={s} value={s}>
                                      {s}
                                    </option>
                                  ))}
                                </select>
                              </div>

                              <div className="card-quick-arrows">
                                {currentStageIndex > 0 && (
                                  <button
                                    type="button"
                                    className="btn-arrow"
                                    disabled={updateApplicationMutation.isPending}
                                    title={`Move back to ${STAGES[currentStageIndex - 1]}`}
                                    onClick={() =>
                                      handleStageTransition(app, STAGES[currentStageIndex - 1])
                                    }
                                  >
                                    <ArrowLeft size={12} />
                                  </button>
                                )}
                                {currentStageIndex < STAGES.length - 1 && (
                                  <button
                                    type="button"
                                    className="btn-arrow"
                                    disabled={updateApplicationMutation.isPending}
                                    title={`Advance to ${STAGES[currentStageIndex + 1]}`}
                                    onClick={() =>
                                      handleStageTransition(app, STAGES[currentStageIndex + 1])
                                    }
                                  >
                                    <ArrowRight size={12} />
                                  </button>
                                )}
                              </div>
                            </div>

                            <div className="card-bottom-links">
                              <Link
                                to={`/scholarships/${app.scholarship_id}`}
                                className="card-detail-link"
                              >
                                Checklist & Details ↗
                              </Link>
                              {app.stage === ApplicationStage.INTERVIEW && (
                                <Link to="/interviews" className="card-interview-link">
                                  Interview Prep
                                </Link>
                              )}
                            </div>
                          </div>
                        );
                      })
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Rule 7 Official Portal Submission Confirmation Modal */}
      {pendingSubmitApp && (
        <div
          className="legal-dialog-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="rule7-submit-title"
        >
          <div className="legal-dialog" style={{ maxWidth: 540 }}>
            <div className="legal-dialog-header">
              <h3 id="rule7-submit-title" className="legal-dialog-title">
                Confirm Official Portal Submission
              </h3>
              <button
                type="button"
                className="legal-dialog-close"
                aria-label="Close confirmation dialog"
                onClick={() => setPendingSubmitApp(null)}
              >
                <X size={18} />
              </button>
            </div>

            <form onSubmit={handleConfirmPortalSubmission}>
              <div className="legal-dialog-body">
                <p style={{ marginTop: 0 }}>
                  You are marking{" "}
                  <strong>
                    {pendingSubmitApp.scholarship_title || pendingSubmitApp.scholarship_id}
                  </strong>{" "}
                  as <strong>Submitted</strong>.
                </p>

                <div className="alert-banner info-banner" style={{ marginBottom: "1rem" }}>
                  <ShieldAlert size={18} className="alert-icon" />
                  <div className="alert-content">
                    <strong>Rule 7 Reminder:</strong> ScholarPal does not submit applications on
                    your behalf. Please confirm only after you have completed your submission on the
                    scholarship provider&apos;s official portal.
                  </div>
                </div>

                {pendingSubmitApp.official_portal_url && (
                  <p style={{ marginBottom: "1rem" }}>
                    <a
                      href={pendingSubmitApp.official_portal_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="signin-register-link"
                    >
                      Open Official Provider Portal{" "}
                      <ExternalLink size={13} style={{ verticalAlign: "-1px" }} />
                    </a>
                  </p>
                )}

                <div className="form-group" style={{ marginBottom: 0 }}>
                  <label htmlFor="portal-submission-ref" className="form-label">
                    Portal Submission Reference (Optional)
                  </label>
                  <Input
                    id="portal-submission-ref"
                    value={submissionRefInput}
                    onChange={(e) => setSubmissionRefInput(e.target.value)}
                    placeholder="e.g. YK-2026-88412"
                  />
                  <span className="form-help">
                    Record the confirmation number from the official portal for your reference.
                  </span>
                </div>

                {submitModalError && (
                  <div
                    className="alert-banner danger-banner"
                    role="alert"
                    style={{ marginTop: "0.75rem" }}
                  >
                    <AlertCircle size={16} />
                    <span>{submitModalError}</span>
                  </div>
                )}
              </div>

              <div className="legal-dialog-footer">
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setPendingSubmitApp(null)}
                  disabled={updateApplicationMutation.isPending}
                >
                  Cancel
                </Button>
                <Button type="submit" disabled={updateApplicationMutation.isPending}>
                  {updateApplicationMutation.isPending
                    ? "Saving..."
                    : "Confirm I Submitted on Official Portal"}
                </Button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
