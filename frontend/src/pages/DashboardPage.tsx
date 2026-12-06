import React, { useMemo } from "react";
import { Link } from "react-router-dom";
import {
  AlertCircle,
  AlertTriangle,
  ArrowUpRight,
  Bell,
  CalendarDays,
  ClipboardList,
  Clock,
  FileCheck2,
  FolderKanban,
  RotateCcw,
} from "lucide-react";
import { parseProfileApiError } from "../api/profiles";
import { ReadinessBar } from "../components/ReadinessBar";
import { StageBadge } from "../components/StatusBadges";
import { Badge, Button } from "../components/ui";
import { useApplications } from "../features/applications/hooks";
import { useInterviews } from "../features/applications/interviewHooks";
import { useAuth } from "../features/auth/AuthContext";
import {
  useMarkNotificationRead,
  useNotifications,
} from "../features/notifications/hooks";
import { ApplicationStage } from "../types";

const MYT_TIMEZONE = "Asia/Kuala_Lumpur";

const dateOptions = {
  timeZone: MYT_TIMEZONE,
  day: "numeric",
  month: "short",
  year: "numeric",
} as const;

const deadlineFormat = new Intl.DateTimeFormat("en-MY", dateOptions);
const interviewFormat = new Intl.DateTimeFormat("en-MY", {
  ...dateOptions,
  hour: "numeric",
  minute: "2-digit",
});

const ORDERED_STAGES: ApplicationStage[] = [
  ApplicationStage.SAVED,
  ApplicationStage.PREPARING,
  ApplicationStage.SUBMITTED,
  ApplicationStage.INTERVIEW,
  ApplicationStage.OFFERED,
  ApplicationStage.UNSUCCESSFUL,
  ApplicationStage.WITHDRAWN,
];

const NON_DEADLINE_STAGES = new Set<string>([
  ApplicationStage.SUBMITTED,
  ApplicationStage.OFFERED,
  ApplicationStage.UNSUCCESSFUL,
  ApplicationStage.WITHDRAWN,
]);

function parseTimestamp(value: string | null | undefined): number | null {
  if (!value) return null;
  const ms = Date.parse(value);
  return Number.isFinite(ms) ? ms : null;
}

export function DashboardPage(): React.ReactElement {
  const { isAuthenticated } = useAuth();

  const {
    data: applications = [],
    isLoading: appsLoading,
    isError: appsError,
    error: appsErrObj,
    refetch: refetchApps,
  } = useApplications(isAuthenticated);

  const {
    data: interviews = [],
    isLoading: interviewsLoading,
    isError: interviewsError,
    error: interviewsErrObj,
    refetch: refetchInterviews,
  } = useInterviews(isAuthenticated);

  const {
    data: notifications = [],
    isLoading: notificationsLoading,
    isError: notificationsError,
    error: notificationsErrObj,
    refetch: refetchNotifications,
  } = useNotifications(isAuthenticated);

  const markNotificationReadMutation = useMarkNotificationRead();

  const isLoading = appsLoading || interviewsLoading || notificationsLoading;
  const hasError = appsError || interviewsError || notificationsError;
  const firstError = appsErrObj || interviewsErrObj || notificationsErrObj;

  const dashboardMetrics = useMemo(() => {
    const nowMs = Date.now();

    const stageCounts = ORDERED_STAGES.map((stage) => ({
      stage,
      count: applications.filter((app) => (app.stage ?? ApplicationStage.SAVED) === stage).length,
    }));

    const preparingCount = applications.filter(
      (app) =>
        app.stage === ApplicationStage.SAVED || app.stage === ApplicationStage.PREPARING
    ).length;

    // Recent application updates sorted by persisted updated_at descending
    const recentApplications = [...applications].sort((a, b) => {
      const timeA = parseTimestamp(a.updated_at) ?? parseTimestamp(a.created_at) ?? 0;
      const timeB = parseTimestamp(b.updated_at) ?? parseTimestamp(b.created_at) ?? 0;
      return timeB - timeA;
    });

    // Upcoming deadlines derived strictly from persisted tracked applications
    const activeForDeadlines = applications.filter(
      (app) => !NON_DEADLINE_STAGES.has(app.stage ?? ApplicationStage.SAVED)
    );
    const upcomingDeadlines = activeForDeadlines
      .map((app) => ({
        app,
        deadlineMs: parseTimestamp(app.scholarship_deadline),
      }))
      .filter(({ deadlineMs }) => deadlineMs === null || deadlineMs >= nowMs)
      .sort((a, b) => {
        if (a.deadlineMs === null && b.deadlineMs === null) return 0;
        if (a.deadlineMs === null) return 1;
        if (b.deadlineMs === null) return -1;
        return a.deadlineMs - b.deadlineMs;
      });

    // Upcoming interviews derived strictly from persisted interview records
    const upcomingInterviews = interviews
      .map((item) => ({
        item,
        scheduledMs: parseTimestamp(item.scheduled_at),
      }))
      .filter(({ item, scheduledMs }) => {
        const status = (item.status ?? "scheduled").toLowerCase();
        return (
          scheduledMs !== null &&
          scheduledMs >= nowMs &&
          (status === "scheduled" || status === "rescheduled")
        );
      })
      .sort((a, b) => (a.scheduledMs ?? 0) - (b.scheduledMs ?? 0));

    // Document preparation progress across active applications
    const activeApps = applications.filter(
      (app) => app.stage !== ApplicationStage.WITHDRAWN
    );
    let totalRequiredDocs = 0;
    let totalReadyDocs = 0;
    let appsWithKnownDocs = 0;
    for (const app of activeApps) {
      const readiness = app.readiness;
      if (
        readiness &&
        readiness.status !== "not_available" &&
        readiness.total_required &&
        readiness.total_required > 0
      ) {
        appsWithKnownDocs += 1;
        totalRequiredDocs += readiness.total_required;
        totalReadyDocs += readiness.ready_count;
      }
    }

    const unreadNotifications = notifications.filter((n) => !n.is_read);

    return {
      totalApplications: applications.length,
      preparingCount,
      stageCounts,
      recentApplications,
      upcomingDeadlines,
      upcomingInterviews,
      activeApps,
      appsWithKnownDocs,
      totalRequiredDocs,
      totalReadyDocs,
      unreadNotifications,
    };
  }, [applications, interviews, notifications]);

  if (isLoading) {
    return (
      <div className="auth-loading-state" role="status" aria-live="polite">
        <div className="loading-spinner" />
        <p>Loading your workspace dashboard...</p>
      </div>
    );
  }

  if (hasError) {
    return (
      <div className="student-overview">
        <h1>Dashboard</h1>
        <div className="alert-banner danger-banner" role="alert">
          <AlertCircle size={18} />
          <span>
            Unable to load workspace summary: {parseProfileApiError(firstError).message}
          </span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => {
              void refetchApps();
              void refetchInterviews();
              void refetchNotifications();
            }}
          >
            <RotateCcw size={14} style={{ marginRight: 6 }} /> Retry
          </Button>
        </div>
      </div>
    );
  }

  const stats = [
    {
      label: "Total applications",
      value: dashboardMetrics.totalApplications,
      icon: FolderKanban,
    },
    {
      label: "Saved & preparing",
      value: dashboardMetrics.preparingCount,
      icon: ClipboardList,
    },
    {
      label: "Upcoming interviews",
      value: dashboardMetrics.upcomingInterviews.length,
      icon: CalendarDays,
    },
    {
      label: "Unread notifications",
      value: dashboardMetrics.unreadNotifications.length,
      icon: Bell,
    },
  ];

  const handleNotificationClick = (notifId: string, isRead?: boolean) => {
    if (!isRead) {
      markNotificationReadMutation.mutate({ id: notifId, isRead: true });
    }
  };

  return (
    <div className="student-overview">
      <div className="overview-top-bar">
        <div>
          <h1>Dashboard</h1>
          <p className="overview-subtitle">
            Live overview of your persisted scholarship applications, document readiness,
            interviews, and reminders.
          </p>
        </div>
        <Link to="/scholarships" className="overview-explore-cta">
          Explore scholarships <ArrowUpRight size={16} aria-hidden="true" />
        </Link>
      </div>

      {/* Top KPI Cards */}
      <dl className="overview-stats">
        {stats.map(({ label, value, icon: Icon }) => (
          <div key={label}>
            <dt>
              <Icon size={18} aria-hidden="true" />
              {label}
            </dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>

      {/* Applications by Stage Breakdown */}
      <section className="overview-stage-strip" aria-label="Applications by stage">
        <header>
          <h2>Applications by stage</h2>
          <Link to="/applications">Open lifecycle board</Link>
        </header>
        <div className="stage-breakdown-grid">
          {dashboardMetrics.stageCounts.map(({ stage, count }) => (
            <Link
              key={stage}
              to="/applications"
              className={`stage-count-tile ${count > 0 ? "has-items" : ""}`}
            >
              <StageBadge stage={stage} />
              <strong>{count}</strong>
            </Link>
          ))}
        </div>
      </section>

      <div className="overview-grid">
        {/* Recent Application Updates */}
        <section>
          <header>
            <h2>Recent application updates</h2>
            <Link to="/applications">View all</Link>
          </header>
          {dashboardMetrics.recentApplications.slice(0, 4).map((app) => {
            const updatedMs = parseTimestamp(app.updated_at);
            return (
              <Link
                className="overview-row"
                key={app.id}
                to={`/applications#application-${app.id}`}
              >
                <div className="overview-row-main">
                  <strong>
                    {app.scholarship_title || `Scholarship (${app.scholarship_id})`}
                  </strong>
                  <small>
                    {app.scholarship_provider ? `${app.scholarship_provider} · ` : ""}
                    {updatedMs
                      ? `Updated ${deadlineFormat.format(new Date(updatedMs))}`
                      : "Recently tracked"}
                  </small>
                </div>
                <StageBadge stage={(app.stage as ApplicationStage) ?? ApplicationStage.SAVED} />
              </Link>
            );
          })}
          {dashboardMetrics.recentApplications.length === 0 && (
            <p className="overview-empty">
              No tracked applications yet. Browse the{" "}
              <Link to="/scholarships">Scholarship Directory</Link> to save or prepare an
              application.
            </p>
          )}
        </section>

        {/* Upcoming Interviews */}
        <section>
          <header>
            <h2>Upcoming interviews</h2>
            <Link to="/interviews">View all</Link>
          </header>
          {dashboardMetrics.upcomingInterviews.slice(0, 4).map(({ item, scheduledMs }) => (
            <Link
              className="overview-row"
              key={item.id}
              to={`/interviews#interview-${item.id}`}
            >
              <div className="overview-row-main">
                <strong>
                  {item.scholarship_title || "Tracked scholarship interview"}
                </strong>
                <small>
                  {item.round_name ? `${item.round_name} · ` : ""}
                  {scheduledMs ? `${interviewFormat.format(new Date(scheduledMs))} MYT` : "TBA"}
                </small>
              </div>
              <div className="overview-row-badges">
                {item.has_conflict && (
                  <Badge variant="danger">
                    <AlertTriangle size={12} style={{ marginRight: 3 }} /> Conflict
                  </Badge>
                )}
                {(item.status ?? "").toLowerCase() === "rescheduled" && (
                  <Badge variant="warning">Rescheduled</Badge>
                )}
              </div>
            </Link>
          ))}
          {dashboardMetrics.upcomingInterviews.length === 0 && (
            <p className="overview-empty">No upcoming interviews scheduled.</p>
          )}
        </section>

        {/* Document Preparation Progress */}
        <section>
          <header>
            <h2>
              <FileCheck2
                size={18}
                aria-hidden="true"
                style={{ verticalAlign: "-3px", marginRight: 6 }}
              />
              Document preparation progress
            </h2>
            <Link to="/applications">Manage checklists</Link>
          </header>

          {dashboardMetrics.activeApps.length === 0 ? (
            <p className="overview-empty">
              Track a scholarship to generate its required document checklist.
            </p>
          ) : (
            <>
              <p className="overview-doc-summary">
                {dashboardMetrics.appsWithKnownDocs > 0 ? (
                  <>
                    <strong>{dashboardMetrics.totalReadyDocs}</strong> of{" "}
                    <strong>{dashboardMetrics.totalRequiredDocs}</strong> required documents
                    ready across {dashboardMetrics.appsWithKnownDocs} application(s) with
                    published document lists.
                  </>
                ) : (
                  "Tracked applications do not yet have published mandatory document lists (Readiness: N/A)."
                )}
              </p>

              {dashboardMetrics.activeApps.slice(0, 4).map((app) => (
                <div className="overview-doc-row" key={`doc-${app.id}`}>
                  <div className="overview-doc-title-line">
                    <Link to={`/scholarships/${app.scholarship_id}`}>
                      <strong>
                        {app.scholarship_title || `Scholarship (${app.scholarship_id})`}
                      </strong>
                    </Link>
                    <StageBadge
                      stage={(app.stage as ApplicationStage) ?? ApplicationStage.SAVED}
                    />
                  </div>
                  <ReadinessBar readiness={app.readiness ?? null} compact />
                </div>
              ))}
            </>
          )}
        </section>

        {/* Upcoming Deadlines */}
        <section>
          <header>
            <h2>
              <Clock
                size={18}
                aria-hidden="true"
                style={{ verticalAlign: "-3px", marginRight: 6 }}
              />
              Upcoming deadlines
            </h2>
            <Link to="/scholarships">Browse directory</Link>
          </header>

          {dashboardMetrics.upcomingDeadlines.slice(0, 4).map(({ app, deadlineMs }) => (
            <Link
              className="overview-row"
              key={`deadline-${app.id}`}
              to={`/scholarships/${app.scholarship_id}`}
            >
              <div className="overview-row-main">
                <strong>
                  {app.scholarship_title || `Scholarship (${app.scholarship_id})`}
                </strong>
                {app.scholarship_provider && <small>{app.scholarship_provider}</small>}
              </div>
              <span className="overview-deadline-pill">
                {deadlineMs !== null
                  ? `Closes ${deadlineFormat.format(new Date(deadlineMs))}`
                  : "Deadline TBA"}
              </span>
            </Link>
          ))}

          {dashboardMetrics.upcomingDeadlines.length === 0 && (
            <p className="overview-empty">
              No active unsubmitted deadlines. Deadlines appear automatically for tracked
              scholarships once approved metadata is available.
            </p>
          )}
        </section>

        {/* Recent Notifications */}
        <section className="overview-scholarships">
          <header>
            <h2>Recent notifications</h2>
            <span>
              {dashboardMetrics.unreadNotifications.length} unread
            </span>
          </header>
          {notifications.slice(0, 4).map((notif) => {
            const createdMs = parseTimestamp(notif.created_at);
            const targetLink = notif.link && notif.link.startsWith("/") ? notif.link : "/dashboard";
            return (
              <Link
                key={notif.id}
                to={targetLink}
                className={`overview-row ${!notif.is_read ? "is-unread-notif" : ""}`}
                onClick={() => handleNotificationClick(notif.id, notif.is_read)}
              >
                <div className="overview-row-main">
                  <strong>{notif.title}</strong>
                  <small>{notif.content}</small>
                </div>
                <div className="overview-row-badges">
                  {!notif.is_read && <Badge variant="warning">New</Badge>}
                  {createdMs && (
                    <small>{deadlineFormat.format(new Date(createdMs))}</small>
                  )}
                </div>
              </Link>
            );
          })}
          {notifications.length === 0 && (
            <p className="overview-empty">
              No notifications yet. Deadline reminders, interview updates, and eligibility
              reassessments will appear here.
            </p>
          )}
        </section>
      </div>
    </div>
  );
}
