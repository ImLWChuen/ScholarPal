import React, { useEffect, useMemo, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import {
  AlertCircle,
  AlertTriangle,
  Bell,
  Calendar,
  CheckCircle2,
  Clock,
  Edit3,
  ExternalLink,
  FileText,
  MapPin,
  Plus,
  RotateCcw,
  Trash2,
  X,
} from "lucide-react";
import { parseProfileApiError } from "../api/profiles";
import { Badge, Button, Card, Input, ModalPortal } from "../components/ui";
import { useApplications } from "../features/applications/hooks";
import {
  useCreateInterview,
  useDeleteInterview,
  useInterviews,
  useUpdateInterview,
} from "../features/applications/interviewHooks";
import { useCreateReminder } from "../features/notifications/hooks";
import type { InterviewRead } from "../types/api";
import { sanitizeExternalPortalUrl } from "../utils/scholarshipCoverage";

type ViewFilter = "all" | "today" | "upcoming" | "completed" | "history";

const MYT_TIMEZONE = "Asia/Kuala_Lumpur";

const dateBadgeMonthFmt = new Intl.DateTimeFormat("en-GB", {
  timeZone: MYT_TIMEZONE,
  month: "short",
});

const dateBadgeDayFmt = new Intl.DateTimeFormat("en-GB", {
  timeZone: MYT_TIMEZONE,
  day: "numeric",
});

const timeMytFmt = new Intl.DateTimeFormat("en-GB", {
  timeZone: MYT_TIMEZONE,
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

const dateKeyMytFmt = new Intl.DateTimeFormat("en-CA", {
  timeZone: MYT_TIMEZONE,
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

function defaultTomorrowMytInput(): string {
  const tomorrow = new Date(Date.now() + 86400000);
  const datePart = dateKeyMytFmt.format(tomorrow);
  return `${datePart}T10:00`;
}

function toUtcIsoFromMytLocal(localValue: string): string | null {
  const trimmed = localValue.trim();
  if (!trimmed) return null;
  // Interpret datetime-local (YYYY-MM-DDTHH:mm) explicitly as Asia/Kuala_Lumpur (+08:00)
  const hasOffset = /([+-]\d{2}:?\d{2}|Z)$/i.test(trimmed);
  const isoCandidate = hasOffset ? trimmed : `${trimmed}:00+08:00`;
  const parsed = Date.parse(isoCandidate);
  if (!Number.isFinite(parsed)) return null;
  return new Date(parsed).toISOString();
}

function toMytLocalInput(utcIso: string): string {
  const ms = Date.parse(utcIso);
  if (!Number.isFinite(ms)) return "";
  const datePart = dateKeyMytFmt.format(new Date(ms));
  const timePart = timeMytFmt.format(new Date(ms));
  return `${datePart}T${timePart}`;
}

function statusBadgeVariant(status: string): "info" | "success" | "warning" | "danger" | "neutral" {
  switch (status.toLowerCase()) {
    case "completed":
      return "success";
    case "rescheduled":
      return "warning";
    case "cancelled":
      return "danger";
    case "scheduled":
      return "info";
    default:
      return "neutral";
  }
}

export const InterviewsPage: React.FC = () => {
  const { hash } = useLocation();
  const {
    data: interviews = [],
    isLoading,
    isError,
    error,
    refetch,
  } = useInterviews();
  const { data: applications = [] } = useApplications();

  const createInterviewMutation = useCreateInterview();
  const updateInterviewMutation = useUpdateInterview();
  const deleteInterviewMutation = useDeleteInterview();
  const createReminderMutation = useCreateReminder();

  const [viewFilter, setViewFilter] = useState<ViewFilter>("all");
  const [showForm, setShowForm] = useState(false);
  const [editingInterview, setEditingInterview] = useState<InterviewRead | null>(null);
  const [pendingDeleteInterview, setPendingDeleteInterview] = useState<InterviewRead | null>(null);

  // Form fields
  const [applicationId, setApplicationId] = useState("");
  const [roundName, setRoundName] = useState("First Round");
  const [scheduledAtLocal, setScheduledAtLocal] = useState(() => defaultTomorrowMytInput());
  const [durationMinutes, setDurationMinutes] = useState(60);
  const [format, setFormat] = useState("online");
  const [locationOrLink, setLocationOrLink] = useState("");
  const [status, setStatus] = useState("scheduled");
  const [feedback, setFeedback] = useState("");

  const [feedbackBanner, setFeedbackBanner] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);

  useEffect(() => {
    if (!applicationId && applications.length > 0 && !editingInterview) {
      setApplicationId(applications[0].id);
    }
  }, [applications, applicationId, editingInterview]);

  useEffect(() => {
    if (hash && !isLoading) {
      document.getElementById(hash.slice(1))?.scrollIntoView({
        block: "center",
        inline: "nearest",
      });
    }
  }, [hash, isLoading, interviews.length]);

  useEffect(() => {
    if (!pendingDeleteInterview) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !deleteInterviewMutation.isPending) {
        setPendingDeleteInterview(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [pendingDeleteInterview, deleteInterviewMutation.isPending]);

  const interviewById = useMemo(() => {
    const map = new Map<string, InterviewRead>();
    for (const item of interviews) {
      map.set(item.id, item);
    }
    return map;
  }, [interviews]);

  // Authoritative conflict pairs derived from backend conflicting_interview_ids
  const conflictPairs = useMemo(() => {
    const seen = new Set<string>();
    const pairs: { a: InterviewRead; b: InterviewRead }[] = [];
    for (const item of interviews) {
      for (const otherId of item.conflicting_interview_ids ?? []) {
        const other = interviewById.get(otherId);
        if (!other) continue;
        const key = [item.id, other.id].sort().join("::");
        if (!seen.has(key)) {
          seen.add(key);
          pairs.push({ a: item, b: other });
        }
      }
    }
    return pairs;
  }, [interviews, interviewById]);

  // Immediate client-side overlap preview while filling create/edit form
  const draftConflictWarning = useMemo(() => {
    if (status === "cancelled" || status === "completed") return null;
    const utcIso = toUtcIsoFromMytLocal(scheduledAtLocal);
    if (!utcIso) return null;
    const newStart = Date.parse(utcIso);
    const newEnd = newStart + durationMinutes * 60 * 1000;

    const overlapping = interviews.filter((other) => {
      if (editingInterview && other.id === editingInterview.id) return false;
      const otherStatus = (other.status ?? "scheduled").toLowerCase();
      if (otherStatus === "cancelled" || otherStatus === "completed") return false;
      const existStart = Date.parse(other.scheduled_at);
      const existEnd = existStart + (other.duration_minutes ?? 60) * 60 * 1000;
      return existStart < newEnd && newStart < existEnd;
    });

    if (overlapping.length === 0) return null;
    return overlapping
      .map((o) => `${o.scholarship_title || o.application_id} (${o.round_name})`)
      .join(", ");
  }, [scheduledAtLocal, durationMinutes, status, interviews, editingInterview]);

  const todayKeyMyt = dateKeyMytFmt.format(new Date());
  const nowMs = Date.now();

  const filteredInterviews = useMemo(() => {
    return interviews.filter((item) => {
      const startMs = Date.parse(item.scheduled_at);
      const itemDateKey = Number.isFinite(startMs) ? dateKeyMytFmt.format(new Date(startMs)) : "";
      const st = (item.status ?? "scheduled").toLowerCase();

      switch (viewFilter) {
        case "today":
          return itemDateKey === todayKeyMyt && st !== "cancelled";
        case "upcoming":
          return startMs >= nowMs && (st === "scheduled" || st === "rescheduled");
        case "completed":
          return st === "completed";
        case "history":
          return startMs < nowMs || st === "completed" || st === "cancelled";
        default:
          return true;
      }
    });
  }, [interviews, viewFilter, todayKeyMyt, nowMs]);

  const openCreateForm = () => {
    setEditingInterview(null);
    setApplicationId(applications[0]?.id ?? "");
    setRoundName("First Round");
    setScheduledAtLocal(defaultTomorrowMytInput());
    setDurationMinutes(60);
    setFormat("online");
    setLocationOrLink("");
    setStatus("scheduled");
    setFeedback("");
    setFormError(null);
    setShowForm(true);
  };

  const openEditForm = (item: InterviewRead) => {
    setEditingInterview(item);
    setApplicationId(item.application_id);
    setRoundName(item.round_name ?? "First Round");
    setScheduledAtLocal(toMytLocalInput(item.scheduled_at));
    setDurationMinutes(item.duration_minutes ?? 60);
    setFormat(item.format || "in-person");
    setLocationOrLink(item.location_or_link ?? "");
    setStatus(item.status ?? "scheduled");
    setFeedback(item.feedback ?? "");
    setFormError(null);
    setShowForm(true);
  };

  const handleSubmitForm = async (e: React.FormEvent) => {
    e.preventDefault();
    setFormError(null);
    setFeedbackBanner(null);

    const utcIso = toUtcIsoFromMytLocal(scheduledAtLocal);
    if (!utcIso) {
      setFormError("Please enter a valid date and time.");
      return;
    }
    if (!Number.isFinite(durationMinutes) || durationMinutes < 15 || durationMinutes > 480) {
      setFormError("Duration must be between 15 and 480 minutes.");
      return;
    }

    try {
      if (editingInterview) {
        const nextStatus =
          editingInterview.scheduled_at !== utcIso && status === "scheduled"
            ? "rescheduled"
            : status;
        await updateInterviewMutation.mutateAsync({
          id: editingInterview.id,
          payload: {
            round_name: roundName.trim(),
            scheduled_at: utcIso,
            duration_minutes: durationMinutes,
            format,
            location_or_link: locationOrLink.trim() || null,
            status: nextStatus,
            feedback: feedback.trim() || null,
          },
        });
        setFeedbackBanner("Interview updated and saved.");
      } else {
        if (!applicationId) {
          setFormError("Please select an existing tracked application.");
          return;
        }
        await createInterviewMutation.mutateAsync({
          application_id: applicationId,
          round_name: roundName.trim(),
          scheduled_at: utcIso,
          duration_minutes: durationMinutes,
          format,
          location_or_link: locationOrLink.trim() || null,
          status,
          feedback: feedback.trim() || null,
        });
        setFeedbackBanner("Interview scheduled and saved.");
      }
      setShowForm(false);
      setEditingInterview(null);
    } catch (err) {
      setFormError(parseProfileApiError(err).message);
    }
  };

  const handleQuickStatus = async (item: InterviewRead, nextStatus: string) => {
    setFormError(null);
    setFeedbackBanner(null);
    try {
      await updateInterviewMutation.mutateAsync({
        id: item.id,
        payload: { status: nextStatus },
      });
      setFeedbackBanner(`Interview marked as ${nextStatus}.`);
    } catch (err) {
      setFormError(parseProfileApiError(err).message);
    }
  };

  const handleDelete = (item: InterviewRead) => {
    setFormError(null);
    setPendingDeleteInterview(item);
  };

  const confirmDeleteInterview = async () => {
    if (!pendingDeleteInterview) return;
    setFormError(null);
    setFeedbackBanner(null);
    try {
      await deleteInterviewMutation.mutateAsync(pendingDeleteInterview.id);
      setPendingDeleteInterview(null);
      setFeedbackBanner("Interview deleted.");
    } catch (err) {
      setFormError(parseProfileApiError(err).message);
      setPendingDeleteInterview(null);
    }
  };

  const handleScheduleInterviewReminder = async (item: InterviewRead) => {
    setFormError(null);
    setFeedbackBanner(null);
    try {
      await createReminderMutation.mutateAsync({
        application_id: item.application_id,
        interview_id: item.id,
        days_before: 1,
      });
      setFeedbackBanner("In-app reminder scheduled for 1 day before this interview.");
    } catch (err) {
      setFormError(parseProfileApiError(err).message);
    }
  };

  if (isLoading) {
    return (
      <div className="auth-loading-state" role="status" aria-live="polite">
        <div className="loading-spinner" />
        <p>Loading your interview schedule...</p>
      </div>
    );
  }

  if (isError) {
    return (
      <div className="page-interviews">
        <div className="alert-banner danger-banner" role="alert">
          <AlertCircle size={18} />
          <span>Failed to load interviews: {parseProfileApiError(error).message}</span>
          <Button type="button" variant="outline" size="sm" onClick={() => refetch()}>
            <RotateCcw size={14} style={{ marginRight: 6 }} /> Retry
          </Button>
        </div>
      </div>
    );
  }

  return (
    <div className="page-interviews">
      <div className="page-header-row">
        <div>
          <h2>Interview Schedule &amp; Preparation Hub</h2>
          <p className="page-subtitle">
            Track interview rounds in Malaysian Time (MYT), manage reschedules, and detect schedule
            overlaps across your tracked applications.
          </p>
        </div>
        <div>
          <Button
            onClick={() => (showForm ? setShowForm(false) : openCreateForm())}
            size="sm"
            disabled={!showForm && applications.length === 0}
          >
            <Plus size={14} style={{ marginRight: 6 }} />
            {showForm ? "Close Form" : "Log Scheduled Interview"}
          </Button>
        </div>
      </div>

      {feedbackBanner && (
        <div className="alert-banner success-banner" role="status">
          <CheckCircle2 size={18} />
          <span>{feedbackBanner}</span>
        </div>
      )}

      {formError && !showForm && (
        <div className="alert-banner danger-banner" role="alert">
          <AlertCircle size={18} />
          <span>{formError}</span>
        </div>
      )}

      {/* Authoritative Conflict Warning Banner */}
      {conflictPairs.length > 0 ? (
        <div className="alert-banner warning-banner conflict-banner" role="alert">
          <AlertTriangle size={28} className="alert-icon" />
          <div className="alert-content">
            <h4>Interview Time Overlap Detected</h4>
            <p>
              ScholarPal detected a scheduling collision between your active interviews. Please
              contact the sponsor coordinator to reschedule.
            </p>
            <div className="conflict-details-box">
              {conflictPairs.map(({ a, b }, idx) => (
                <div key={`${a.id}-${b.id}`} className="conflict-detail-row">
                  <strong>Conflict #{idx + 1}: </strong>
                  <span>
                    &ldquo;{a.scholarship_title || a.application_id}&rdquo; ({a.round_name}) overlaps
                    with &ldquo;{b.scholarship_title || b.application_id}&rdquo; ({b.round_name}) on{" "}
                    {dateBadgeDayFmt.format(new Date(a.scheduled_at))}{" "}
                    {dateBadgeMonthFmt.format(new Date(a.scheduled_at))} (MYT).
                  </span>
                </div>
              ))}
            </div>
          </div>
        </div>
      ) : (
        <div className="alert-banner success-banner">
          <CheckCircle2 size={18} />
          <span>No scheduling overlaps detected. Your interview itinerary is clear.</span>
        </div>
      )}

      {/* Require an existing tracked application before logging interviews */}
      {applications.length === 0 && (
        <div
          className="alert-banner info-banner"
          style={{ justifyContent: "space-between", alignItems: "center" }}
        >
          <div>
            <strong>Track an application first to schedule interviews.</strong>
            <p style={{ margin: "0.25rem 0 0" }}>
              Interviews are linked directly to your tracked scholarship applications.
            </p>
          </div>
          <Link to="/scholarships">
            <Button size="sm">Browse Scholarships</Button>
          </Link>
        </div>
      )}

      {/* Create / Edit Interview Form */}
      {showForm && (
        <Card
          title={editingInterview ? "Edit / Reschedule Interview" : "Log Scheduled Interview"}
          subtitle="All dates and times are interpreted in Malaysian Time (Asia/Kuala_Lumpur)"
          className="add-interview-card"
        >
          <form onSubmit={handleSubmitForm} className="add-interview-form">
            {formError && (
              <div className="alert-banner danger-banner" role="alert">
                <AlertCircle size={18} />
                <span>{formError}</span>
              </div>
            )}

            {draftConflictWarning && (
              <div className="alert-banner warning-banner" role="alert">
                <AlertTriangle size={18} />
                <span>
                  Overlap preview: This time slot overlaps with{" "}
                  <strong>{draftConflictWarning}</strong>.
                </span>
              </div>
            )}

            <div className="form-row-2">
              <div className="form-group">
                <label htmlFor="interview-application" className="form-label">
                  Tracked Application
                </label>
                <select
                  id="interview-application"
                  className="form-select"
                  value={applicationId}
                  onChange={(e) => setApplicationId(e.target.value)}
                  disabled={Boolean(editingInterview)}
                  required
                >
                  {applications.map((app) => (
                    <option key={app.id} value={app.id}>
                      {app.scholarship_title || app.scholarship_id} ({app.stage})
                    </option>
                  ))}
                </select>
              </div>

              <div className="form-group">
                <label htmlFor="interview-round" className="form-label">
                  Interview Round / Stage Name
                </label>
                <Input
                  id="interview-round"
                  value={roundName}
                  onChange={(e) => setRoundName(e.target.value)}
                  placeholder="e.g. Assessment Center Group Case Study"
                  required
                />
              </div>
            </div>

            <div className="form-row-3">
              <div className="form-group">
                <label htmlFor="interview-scheduled-at" className="form-label">
                  Date &amp; Start Time (MYT)
                </label>
                <Input
                  id="interview-scheduled-at"
                  type="datetime-local"
                  value={scheduledAtLocal}
                  onChange={(e) => setScheduledAtLocal(e.target.value)}
                  required
                />
              </div>

              <div className="form-group">
                <label htmlFor="interview-duration" className="form-label">
                  Duration (Minutes)
                </label>
                <Input
                  id="interview-duration"
                  type="number"
                  min={15}
                  max={480}
                  step={5}
                  value={durationMinutes}
                  onChange={(e) => setDurationMinutes(parseInt(e.target.value, 10) || 60)}
                  required
                />
              </div>

              <div className="form-group">
                <label htmlFor="interview-format" className="form-label">
                  Format
                </label>
                <select
                  id="interview-format"
                  className="form-select"
                  value={format}
                  onChange={(e) => setFormat(e.target.value)}
                >
                  <option value="online">Online Video Call</option>
                  <option value="in-person">In-Person</option>
                  <option value="phone">Phone Screening</option>
                </select>
              </div>
            </div>

            <div className="form-row-2">
              <div className="form-group">
                <label htmlFor="interview-location" className="form-label">
                  Venue / Meeting Link
                </label>
                <Input
                  id="interview-location"
                  value={locationOrLink}
                  onChange={(e) => setLocationOrLink(e.target.value)}
                  placeholder="e.g. Microsoft Teams / Menara TM KL"
                />
              </div>

              <div className="form-group">
                <label htmlFor="interview-status" className="form-label">
                  Status
                </label>
                <select
                  id="interview-status"
                  className="form-select"
                  value={status}
                  onChange={(e) => setStatus(e.target.value)}
                >
                  <option value="scheduled">Scheduled</option>
                  <option value="rescheduled">Rescheduled</option>
                  <option value="completed">Completed</option>
                  <option value="cancelled">Cancelled</option>
                </select>
              </div>
            </div>

            <div className="form-group">
              <label htmlFor="interview-notes" className="form-label">
                Notes &amp; Preparation Focus
              </label>
              <Input
                id="interview-notes"
                value={feedback}
                onChange={(e) => setFeedback(e.target.value)}
                placeholder="Key talking points, panel details, or post-interview notes"
              />
            </div>

            <div className="form-actions-right">
              <Button
                variant="secondary"
                type="button"
                onClick={() => {
                  setShowForm(false);
                  setEditingInterview(null);
                }}
              >
                Cancel
              </Button>
              <Button
                type="submit"
                disabled={createInterviewMutation.isPending || updateInterviewMutation.isPending}
              >
                {editingInterview ? "Save Changes" : "Save to Schedule"}
              </Button>
            </div>
          </form>
        </Card>
      )}

      {/* View Filter Tabs */}
      <div className="detail-tabs-bar" style={{ marginBottom: "1rem" }}>
        {(
          [
            ["all", `All (${interviews.length})`],
            ["today", "Today"],
            ["upcoming", "Upcoming"],
            ["completed", "Completed"],
            ["history", "History"],
          ] as [ViewFilter, string][]
        ).map(([key, label]) => (
          <button
            key={key}
            type="button"
            className={`detail-tab ${viewFilter === key ? "active" : ""}`}
            onClick={() => setViewFilter(key)}
          >
            <Calendar size={14} />
            <span>{label}</span>
          </button>
        ))}
      </div>

      {/* Interviews List */}
      {filteredInterviews.length === 0 ? (
        <Card>
          <p className="form-help" style={{ margin: 0 }}>
            {interviews.length === 0
              ? "No interviews scheduled yet. Use 'Log Scheduled Interview' once you are shortlisted."
              : "No interviews match this filter."}
          </p>
        </Card>
      ) : (
        <div className="interviews-list-container">
          {filteredInterviews.map((item) => {
            const startDate = new Date(item.scheduled_at);
            const endDate = item.end_at
              ? new Date(item.end_at)
              : new Date(startDate.getTime() + (item.duration_minutes ?? 60) * 60 * 1000);

            return (
              <div
                key={item.id}
                id={`interview-${item.id}`}
                className={`interview-item-card ${item.has_conflict ? "conflict-highlight" : ""}`}
              >
                <div className="interview-left-col">
                  <div className="interview-date-badge">
                    <span className="month">{dateBadgeMonthFmt.format(startDate)}</span>
                    <span className="day">{dateBadgeDayFmt.format(startDate)}</span>
                  </div>
                </div>

                <div className="interview-center-col">
                  <div className="interview-header-line">
                    <h4 className="interview-scholarship">
                      {item.scholarship_title || item.application_id}
                    </h4>
                    {item.has_conflict && (
                      <Badge variant="danger" className="conflict-tag">
                        <AlertCircle size={12} style={{ marginRight: 4 }} /> Overlap Conflict
                      </Badge>
                    )}
                    <Badge variant={statusBadgeVariant(item.status ?? "scheduled")}>
                      {item.status ?? "scheduled"}
                    </Badge>
                    {item.format && <Badge variant="neutral">{item.format}</Badge>}
                  </div>

                  <div className="interview-round-name">{item.round_name}</div>

                  <div className="interview-meta-details">
                    <div className="meta-item">
                      <Clock size={14} />
                      <span>
                        {timeMytFmt.format(startDate)} – {timeMytFmt.format(endDate)} MYT (
                        {item.duration_minutes} mins)
                      </span>
                    </div>

                    {item.location_or_link && (() => {
                      const safeMeetingUrl = sanitizeExternalPortalUrl(item.location_or_link);
                      return (
                        <div className="meta-item">
                          <MapPin size={14} />
                          {safeMeetingUrl ? (
                            <a
                              href={safeMeetingUrl}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="portal-link"
                              style={{ display: "inline-flex", alignItems: "center", gap: 4 }}
                            >
                              Join Meeting Link <ExternalLink size={12} />
                            </a>
                          ) : (
                            <span>{item.location_or_link}</span>
                          )}
                        </div>
                      );
                    })()}
                  </div>

                  {item.feedback && (
                    <div className="prep-notes-box">
                      <FileText size={14} />
                      <span>
                        <strong>Notes:</strong> {item.feedback}
                      </span>
                    </div>
                  )}
                </div>

                <div
                  className="interview-right-col"
                  style={{ display: "flex", gap: "0.4rem", alignItems: "center", flexWrap: "wrap" }}
                >
                  {(item.status ?? "scheduled").toLowerCase() !== "completed" &&
                    (item.status ?? "scheduled").toLowerCase() !== "cancelled" && (
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={createReminderMutation.isPending}
                        onClick={() => void handleScheduleInterviewReminder(item)}
                        title="Schedule in-app reminder 1 day before interview"
                      >
                        <Bell size={13} style={{ marginRight: 4 }} /> Remind
                      </Button>
                    )}
                  {(item.status ?? "scheduled").toLowerCase() !== "completed" && (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => handleQuickStatus(item, "completed")}
                      disabled={updateInterviewMutation.isPending}
                    >
                      Mark Completed
                    </Button>
                  )}
                  <button
                    type="button"
                    className="btn-icon"
                    onClick={() => openEditForm(item)}
                    title="Edit or reschedule interview"
                    aria-label="Edit interview"
                  >
                    <Edit3 size={16} />
                  </button>
                  <button
                    type="button"
                    className="btn-icon danger"
                    onClick={() => handleDelete(item)}
                    disabled={deleteInterviewMutation.isPending}
                    title="Delete interview entry"
                    aria-label="Delete interview"
                  >
                    <Trash2 size={16} />
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {pendingDeleteInterview && (
        <ModalPortal>
        <div
          className="lg-modal-backdrop"
          role="presentation"
          onClick={() => setPendingDeleteInterview(null)}
        >
          <div
            className="lg-modal-card"
            role="dialog"
            aria-modal="true"
            aria-labelledby="delete-interview-title"
            style={{ maxWidth: 440 }}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="lg-modal-header">
              <h3 id="delete-interview-title" style={{ margin: 0 }}>
                Remove Scheduled Interview?
              </h3>
              <button
                type="button"
                className="lg-collapse-btn"
                onClick={() => setPendingDeleteInterview(null)}
                aria-label="Close delete dialog"
              >
                <X size={16} />
              </button>
            </div>
            <p className="text-muted" style={{ margin: 0 }}>
              Remove{" "}
              <strong>
                {pendingDeleteInterview.scholarship_title || pendingDeleteInterview.application_id} (
                {pendingDeleteInterview.round_name})
              </strong>{" "}
              from your interview schedule?
            </p>
            <div className="lg-modal-actions">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setPendingDeleteInterview(null)}
              >
                Cancel
              </Button>
              <Button
                type="button"
                variant="danger"
                size="sm"
                disabled={deleteInterviewMutation.isPending}
                onClick={() => void confirmDeleteInterview()}
              >
                {deleteInterviewMutation.isPending ? "Deleting..." : "Delete Interview"}
              </Button>
            </div>
          </div>
        </div>
        </ModalPortal>
      )}
    </div>
  );
};
