import React, { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertCircle,
  AlertTriangle,
  ArrowUpRight,
  Bell,
  CalendarDays,
  ChevronRight,
  ClipboardList,
  Clock,
  FileCheck2,
  FolderKanban,
  GraduationCap,
  RotateCcw,
  Sparkles,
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
import { usePublishedScholarships } from "../features/profile/hooks";
import { ApplicationStage } from "../types";
import {
  formatStudyLevels,
  matchesStudyDestination,
  parseScholarshipCoverage,
} from "../utils/scholarshipCoverage";
import "../styles/liquid-glass-dashboard.css";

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

const STUDY_DESTINATIONS = [
  {
    name: "Malaysia",
    destinationKey: "Malaysia",
    tagline: "Local & GLC tracks",
    image: "/images/campus-library-students.jpg",
    to: "/scholarships?destination=Malaysia",
  },
  {
    name: "United Kingdom",
    destinationKey: "United Kingdom",
    tagline: "Top UK universities",
    image: "/images/login-library-books.jpg",
    to: "/scholarships?destination=United%20Kingdom",
  },
  {
    name: "United States",
    destinationKey: "United States",
    tagline: "US universities & global tracks",
    image: "/images/register-library-shelves.jpg",
    to: "/scholarships?destination=United%20States",
  },
  {
    name: "Australia & Overseas",
    destinationKey: "Overseas",
    tagline: "International study tracks",
    image: "/images/register-library-group.jpg",
    to: "/scholarships?destination=Overseas",
  },
];

const PARTNER_THUMBS = [
  "/images/login-students-studying.jpg",
  "/images/register-library-discussion.jpg",
  "/images/campus-library-students.jpg",
  "/images/student-reviewing-papers.jpg",
];

function parseTimestamp(value: string | null | undefined): number | null {
  if (!value) return null;
  const ms = Date.parse(value);
  return Number.isFinite(ms) ? ms : null;
}

export function DashboardPage(): React.ReactElement {
  const { isAuthenticated } = useAuth();
  const [eventIdx, setEventIdx] = useState(0);

  const { data: catalogueScholarships = [] } = usePublishedScholarships();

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

    const recentApplications = [...applications].sort((a, b) => {
      const timeA = parseTimestamp(a.updated_at) ?? parseTimestamp(a.created_at) ?? 0;
      const timeB = parseTimestamp(b.updated_at) ?? parseTimestamp(b.created_at) ?? 0;
      return timeB - timeA;
    });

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

  const destinationCountsByKey = useMemo(() => {
    const counts = new Map<string, number>();
    for (const dest of STUDY_DESTINATIONS) {
      counts.set(
        dest.destinationKey,
        catalogueScholarships.filter((sch) =>
          matchesStudyDestination(sch.study_destinations, dest.destinationKey)
        ).length
      );
    }
    return counts;
  }, [catalogueScholarships]);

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
      <div className="lg-dashboard">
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

  // Build event slides from real upcoming interviews or real upcoming deadlines
  const eventSlides =
    dashboardMetrics.upcomingInterviews.length > 0
      ? dashboardMetrics.upcomingInterviews.map(({ item, scheduledMs }) => ({
          id: item.id,
          title: `${item.scholarship_title || "Scholarship Interview"}${
            item.round_name ? ` (${item.round_name})` : ""
          }`,
          meta: `Malaysia | ${
            scheduledMs ? `${interviewFormat.format(new Date(scheduledMs))} MYT` : "TBA"
          }`,
          to: `/interviews#interview-${item.id}`,
          hasConflict: Boolean(item.has_conflict),
          isRescheduled: (item.status ?? "").toLowerCase() === "rescheduled",
        }))
      : dashboardMetrics.upcomingDeadlines.length > 0
        ? dashboardMetrics.upcomingDeadlines.slice(0, 3).map(({ app, deadlineMs }) => ({
            id: `dead-${app.id}`,
            title: app.scholarship_title || `Scholarship (${app.scholarship_id})`,
            meta:
              deadlineMs !== null
                ? `Deadline | ${deadlineFormat.format(new Date(deadlineMs))} MYT`
                : "Deadline TBA · Track checklist",
            to: `/scholarships/${app.scholarship_id}#checklist`,
            hasConflict: false,
            isRescheduled: false,
          }))
        : [
            {
              id: "empty-1",
              title: "No upcoming interviews scheduled yet",
              meta: "Log interview rounds to track timings & overlap checks",
              to: "/interviews",
              hasConflict: false,
              isRescheduled: false,
            },
            {
              id: "empty-2",
              title: "Organize document checklists & tasks",
              meta: "Track readiness across your saved applications",
              to: "/applications#checklists",
              hasConflict: false,
              isRescheduled: false,
            },
          ];

  const activeEvent = eventSlides[eventIdx % eventSlides.length];

  // Featured 3 scholarships for the "Scholarships" (Courses) row
  const featuredScholarships = catalogueScholarships.slice(0, 3);

  // Build 4 partnership/provider rows (live tracked applications + top providers)
  const partnerRows = [
    ...dashboardMetrics.recentApplications.slice(0, 2).map((app, idx) => ({
      id: `tracked-${app.id}`,
      title: app.scholarship_title || `Scholarship (${app.scholarship_id})`,
      subtitle: app.scholarship_provider || `Stage: ${app.stage ?? "Saved"}`,
      to: `/scholarships/${app.scholarship_id}`,
      thumb: PARTNER_THUMBS[idx % PARTNER_THUMBS.length],
    })),
    ...catalogueScholarships.map((sch, idx) => ({
      id: `cat-${sch.id}`,
      title: sch.provider,
      subtitle: `${formatStudyLevels(sch)} · Malaysia`,
      to: `/scholarships/${sch.id}`,
      thumb: PARTNER_THUMBS[(idx + 1) % PARTNER_THUMBS.length],
    })),
  ].slice(0, 4);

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
    <div className="lg-dashboard">
      {/* Row 1: Golden Explore Banner + Dark Ink Up-coming Events Card */}
      <section className="lg-hero-row" aria-label="Featured highlights">
        <div className="lg-explore-card">
          <div className="lg-explore-content">
            <h1 className="lg-explore-title">Explore new opportunities</h1>
            <p className="lg-explore-desc">
              Scholarship discovery made smarter and simpler. Use our deterministic
              eligibility engine to find awards with high match confidence.
            </p>
            <Link to="/scholarships" className="lg-try-btn">
              Try now
            </Link>
          </div>

          <div className="lg-explore-art" aria-hidden="true">
            <div className="lg-explore-art-shelf" />
            <Sparkles size={18} className="lg-explore-sparkle" />
            <img
              src="/sprites/student-cardigan.svg"
              alt=""
              className="lg-explore-sprite"
            />
          </div>
        </div>

        <div className="lg-events-card">
          <div className="lg-events-info">
            <div className="lg-events-eyebrow-row">
              <span className="lg-events-eyebrow">Up-coming Events</span>
              {activeEvent.hasConflict && (
                <Badge variant="danger">
                  <AlertTriangle size={11} style={{ marginRight: 3 }} /> Conflict
                </Badge>
              )}
              {activeEvent.isRescheduled && (
                <Badge variant="warning">Rescheduled</Badge>
              )}
            </div>

            <h2 className="lg-events-title">{activeEvent.title}</h2>

            <p className="lg-events-meta">
              <Clock size={13} aria-hidden="true" />
              <span>{activeEvent.meta}</span>
            </p>

            <Link to={activeEvent.to} className="lg-events-cta">
              View Details
            </Link>
          </div>

          <div className="lg-events-poster-wrap">
            <div className="lg-events-poster">
              <div className="lg-poster-brand">
                <img src="/logo-square.svg" alt="" aria-hidden="true" />
                <span>ScholarPal</span>
              </div>

              <div className="lg-poster-body">
                <div>
                  <p className="lg-poster-hello">Hello</p>
                  <p className="lg-poster-sub">Prepare with clarity for every round</p>
                </div>
                <img
                  src="/images/login-students-studying.jpg"
                  alt=""
                  aria-hidden="true"
                  className="lg-poster-avatar"
                />
              </div>

              <p className="lg-poster-footer">Track interviews &amp; readiness</p>
            </div>

            {eventSlides.length > 1 && (
              <button
                type="button"
                className="lg-events-next-btn"
                onClick={() => setEventIdx((prev) => (prev + 1) % eventSlides.length)}
                aria-label="Next upcoming event"
              >
                <ChevronRight size={15} aria-hidden="true" />
              </button>
            )}
          </div>
        </div>
      </section>

      {/* Row 2: Featured Scholarships (3-Card Liquid Glass Row) */}
      <section aria-label="Featured scholarships">
        <div className="lg-section-head">
          <h2 className="lg-section-title">Scholarships</h2>
          <Link to="/scholarships" className="lg-see-all">
            See all
          </Link>
        </div>

        <div className="lg-courses-grid">
          {featuredScholarships.map((sch) => {
            const coverage = parseScholarshipCoverage(sch.coverage_details);
            const summaryLabel =
              coverage.monthlyAllowanceLabel ??
              coverage.tuitionLabel ??
              coverage.coverageSummary ??
              sch.description ??
              "Published opportunity";

            return (
              <Link
                key={sch.id}
                to={`/scholarships/${sch.id}`}
                className="lg-course-card"
              >
                <h3 className="lg-course-title">{sch.title}</h3>
                <p className="lg-course-amount">{summaryLabel}</p>
                <div className="lg-course-provider-row">
                  <span className="lg-provider-crest" aria-hidden="true">
                    <GraduationCap size={14} />
                  </span>
                  <span className="lg-provider-name">{sch.provider}</span>
                </div>
              </Link>
            );
          })}
        </div>
      </section>

      {/* Row 3: "Your destinations" (2x2 Photo Grid) + "Partnerships" (4-Row Stack) */}
      <section className="lg-bottom-split" aria-label="Study destinations and partnerships">
        <div className="lg-glass-panel">
          <div className="lg-panel-header">
            <h2 className="lg-section-title">Your destinations</h2>
            <p className="lg-panel-subtitle">
              Providers offering world-class scholarship tracks across top destinations
            </p>
          </div>

          <div className="lg-destinations-grid">
            {STUDY_DESTINATIONS.map((dest) => {
              const matchCount = destinationCountsByKey.get(dest.destinationKey) ?? 0;
              const subtitle =
                matchCount > 0
                  ? `${matchCount} ${matchCount === 1 ? "scholarship" : "scholarships"} · ${dest.tagline}`
                  : dest.tagline;
              return (
                <Link key={dest.name} to={dest.to} className="lg-destination-card">
                  <img
                    src={dest.image}
                    alt={dest.name}
                    className="lg-destination-img"
                  />
                  <div className="lg-destination-shade" aria-hidden="true" />
                  <div className="lg-destination-caption">
                    <p className="lg-destination-name">{dest.name}</p>
                    <p className="lg-destination-sub">{subtitle}</p>
                  </div>
                </Link>
              );
            })}
          </div>
        </div>

        <div className="lg-glass-panel">
          <div className="lg-panel-header">
            <h2 className="lg-section-title">Partnerships</h2>
            <p className="lg-panel-subtitle">
              Leading Malaysian &amp; international scholarship sponsors
            </p>
          </div>

          <div className="lg-partners-list">
            {partnerRows.map((partner, idx) => (
              <Link
                key={partner.id}
                to={partner.to}
                className={`lg-partner-row ${idx === 0 ? "is-featured" : ""}`}
              >
                <div className="lg-partner-left">
                  <img
                    src={partner.thumb}
                    alt=""
                    aria-hidden="true"
                    className="lg-partner-thumb"
                  />
                  <div style={{ minWidth: 0 }}>
                    <p className="lg-partner-title">{partner.title}</p>
                    <p className="lg-partner-sub">{partner.subtitle}</p>
                  </div>
                </div>
                <span className="lg-partner-arrow" aria-hidden="true">
                  <ArrowUpRight size={15} />
                </span>
              </Link>
            ))}
          </div>
        </div>
      </section>

      {/* Row 4: Live Persisted Tracker Summary in Liquid Glass */}
      <section className="lg-live-strip" aria-label="Workspace pipeline summary">
        <dl className="lg-kpi-pills">
          {stats.map(({ label, value, icon: Icon }) => (
            <div key={label} className="lg-kpi-card">
              <dt className="lg-kpi-label">
                <Icon size={16} aria-hidden="true" />
                <span>{label}</span>
              </dt>
              <dd className="lg-kpi-value">{value}</dd>
            </div>
          ))}
        </dl>

        <div className="lg-live-bento">
          {/* Applications by stage & document readiness */}
          <div className="lg-glass-panel">
            <div className="lg-section-head" style={{ marginBottom: 0 }}>
              <h2 className="lg-section-title">Applications by stage</h2>
              <Link to="/applications" className="lg-see-all">
                Lifecycle
              </Link>
            </div>

            <div className="lg-stage-chips">
              {dashboardMetrics.stageCounts.map(({ stage, count }) => (
                <Link
                  key={stage}
                  to={`/applications?stage=${encodeURIComponent(stage)}`}
                  className="lg-stage-chip"
                >
                  <StageBadge stage={stage} />
                  <span>{count}</span>
                </Link>
              ))}
            </div>

            {dashboardMetrics.activeApps.slice(0, 2).map((app) => (
              <div key={`doc-${app.id}`} className="lg-live-item" style={{ display: "block" }}>
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    gap: 8,
                    marginBottom: 6,
                  }}
                >
                  <Link to={`/scholarships/${app.scholarship_id}`}>
                    <strong style={{ fontSize: "0.78rem" }}>
                      <FileCheck2
                        size={13}
                        aria-hidden="true"
                        style={{ verticalAlign: "-2px", marginRight: 4 }}
                      />
                      {app.scholarship_title || `Scholarship (${app.scholarship_id})`}
                    </strong>
                  </Link>
                </div>
                <ReadinessBar readiness={app.readiness ?? null} compact />
              </div>
            ))}
          </div>

          {/* Upcoming deadlines */}
          <div className="lg-glass-panel">
            <div className="lg-section-head" style={{ marginBottom: 0 }}>
              <h2 className="lg-section-title">Upcoming deadlines</h2>
              <Link to="/scholarships" className="lg-see-all">
                Directory
              </Link>
            </div>

            <div className="lg-live-list">
              {dashboardMetrics.upcomingDeadlines.slice(0, 3).map(({ app, deadlineMs }) => (
                <Link
                  key={`deadline-${app.id}`}
                  to={`/scholarships/${app.scholarship_id}`}
                  className="lg-live-item"
                >
                  <div className="lg-live-item-main">
                    <strong>
                      {app.scholarship_title || `Scholarship (${app.scholarship_id})`}
                    </strong>
                    {app.scholarship_provider && <small>{app.scholarship_provider}</small>}
                  </div>
                  <Badge variant="neutral">
                    {deadlineMs !== null
                      ? `Closes ${deadlineFormat.format(new Date(deadlineMs))}`
                      : "Deadline TBA"}
                  </Badge>
                </Link>
              ))}
              {dashboardMetrics.upcomingDeadlines.length === 0 && (
                <p className="lg-live-empty">
                  No active unsubmitted deadlines yet. Browse{" "}
                  <Link to="/scholarships">Scholarships</Link> to start tracking.
                </p>
              )}
            </div>
          </div>

          {/* Recent notifications */}
          <div className="lg-glass-panel">
            <div className="lg-section-head" style={{ marginBottom: 0 }}>
              <h2 className="lg-section-title">Recent notifications</h2>
              <span className="lg-panel-subtitle">
                {dashboardMetrics.unreadNotifications.length} unread
              </span>
            </div>

            <div className="lg-live-list">
              {notifications.slice(0, 3).map((notif) => {
                const targetLink =
                  notif.link && notif.link.startsWith("/") ? notif.link : "/dashboard";
                return (
                  <Link
                    key={notif.id}
                    to={targetLink}
                    className="lg-live-item"
                    onClick={() => handleNotificationClick(notif.id, notif.is_read)}
                  >
                    <div className="lg-live-item-main">
                      <strong>{notif.title}</strong>
                      <small>{notif.content}</small>
                    </div>
                    {!notif.is_read && <Badge variant="warning">New</Badge>}
                  </Link>
                );
              })}
              {notifications.length === 0 && (
                <p className="lg-live-empty">
                  Deadline reminders, interview updates, and reassessments appear here.
                </p>
              )}
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
