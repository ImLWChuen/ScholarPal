import React, { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowUpRight, GraduationCap } from "lucide-react";
import { useAuth } from "../features/auth/AuthContext";
import {
  evaluateEligibility,
  getStoredApplications,
  getStoredInterviews,
  getStoredProfile,
  getStoredScholarships,
  MockApplication,
  MockInterview,
  MockScholarship,
  MockStudentProfile,
} from "../mock/mockData";
import { OverallEligibility } from "../types";

const MY_TIMEZONE = "Asia/Kuala_Lumpur";

function parseTimestampMs(raw: string | null | undefined, defaultMalaysiaOffset = false): number | null {
  if (!raw || !raw.trim()) return null;
  const trimmed = raw.trim();
  const normalized =
    defaultMalaysiaOffset && !trimmed.includes("Z") && !/[+-]\d{2}:?\d{2}$/.test(trimmed)
      ? `${trimmed}+08:00`
      : trimmed;
  const ms = Date.parse(normalized);
  return Number.isNaN(ms) ? null : ms;
}

function formatMalaysiaDayMonth(ms: number): { day: string; month: string } {
  const date = new Date(ms);
  const day = new Intl.DateTimeFormat("en-MY", {
    timeZone: MY_TIMEZONE,
    day: "numeric",
  }).format(date);
  const month = new Intl.DateTimeFormat("en-MY", {
    timeZone: MY_TIMEZONE,
    month: "short",
  }).format(date);
  return { day, month };
}

function formatMalaysiaTime(ms: number): string {
  return new Intl.DateTimeFormat("en-MY", {
    timeZone: MY_TIMEZONE,
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
  }).format(new Date(ms));
}

function getProviderMonogram(provider?: string | null): string {
  const words = (provider || "SP").trim().split(/\s+/).filter(Boolean);
  if (words.length >= 2) {
    return `${words[0][0]}${words[1][0]}`.toUpperCase();
  }
  return (words[0] || "SP").slice(0, 2).toUpperCase();
}

function getCoverageSummary(scholarship: MockScholarship): string {
  if (scholarship.coverage_summary && scholarship.coverage_summary.trim()) {
    return scholarship.coverage_summary.trim();
  }
  if (scholarship.tuition_covered && scholarship.monthly_allowance > 0) {
    return `Full tuition + RM ${scholarship.monthly_allowance.toLocaleString()}/mo`;
  }
  if (scholarship.monthly_allowance > 0) {
    return `RM ${scholarship.monthly_allowance.toLocaleString()}/mo allowance`;
  }
  if (scholarship.tuition_covered) {
    return "Tuition fee covered";
  }
  return "Coverage details not listed";
}

interface InterviewConflict {
  item1: MockInterview;
  item2: MockInterview;
  startMs: number;
}

function detectInterviewConflicts(interviews: MockInterview[]): InterviewConflict[] {
  const conflicts: InterviewConflict[] = [];
  for (let i = 0; i < interviews.length; i += 1) {
    for (let j = i + 1; j < interviews.length; j += 1) {
      const a = interviews[i];
      const b = interviews[j];
      const startA = parseTimestampMs(a.scheduled_at, true);
      const startB = parseTimestampMs(b.scheduled_at, true);
      if (startA === null || startB === null) continue;
      const endA = startA + a.duration_minutes * 60 * 1000;
      const endB = startB + b.duration_minutes * 60 * 1000;
      if (startA < endB && startB < endA) {
        conflicts.push({
          item1: a,
          item2: b,
          startMs: Math.min(startA, startB),
        });
      }
    }
  }
  return conflicts.sort((a, b) => a.startMs - b.startMs);
}

export const DashboardPage: React.FC = () => {
  const { user } = useAuth();
  const [profile, setProfile] = useState<MockStudentProfile>(getStoredProfile);
  const [applications, setApplications] = useState<MockApplication[]>(getStoredApplications);
  const [scholarships, setScholarships] = useState<MockScholarship[]>(getStoredScholarships);
  const [interviews, setInterviews] = useState<MockInterview[]>(getStoredInterviews);

  const syncWorkspaceData = useCallback(() => {
    setProfile(getStoredProfile());
    setApplications(getStoredApplications());
    setScholarships(getStoredScholarships());
    setInterviews(getStoredInterviews());
  }, []);

  useEffect(() => {
    syncWorkspaceData();
    window.addEventListener("focus", syncWorkspaceData);
    window.addEventListener("storage", syncWorkspaceData);
    return () => {
      window.removeEventListener("focus", syncWorkspaceData);
      window.removeEventListener("storage", syncWorkspaceData);
    };
  }, [syncWorkspaceData]);

  const conflicts = useMemo(() => detectInterviewConflicts(interviews), [interviews]);

  const eligibleMatches = useMemo(
    () =>
      scholarships.filter(
        (s) => evaluateEligibility(s, profile).overall === OverallEligibility.MEETS_RECORDED_REQUIREMENTS
      ).length,
    [scholarships, profile]
  );

  const deadlineEntries = useMemo(() => {
    const nowMs = Date.now();
    const knownFuture: { scholarship: MockScholarship; deadlineMs: number }[] = [];
    const unknown: MockScholarship[] = [];

    for (const sch of scholarships) {
      const ms = parseTimestampMs(sch.deadline);
      if (ms === null) {
        unknown.push(sch);
      } else if (ms >= nowMs) {
        knownFuture.push({ scholarship: sch, deadlineMs: ms });
      }
    }

    knownFuture.sort((a, b) => a.deadlineMs - b.deadlineMs);
    return { knownFuture, unknown };
  }, [scholarships]);

  const sortedInterviews = useMemo(() => {
    return interviews
      .map((item) => ({ item, ms: parseTimestampMs(item.scheduled_at, true) }))
      .filter((entry): entry is { item: MockInterview; ms: number } => entry.ms !== null)
      .sort((a, b) => a.ms - b.ms);
  }, [interviews]);

  const spotlightCard = useMemo(() => {
    if (conflicts.length > 0) {
      const conflict = conflicts[0];
      const { day, month } = formatMalaysiaDayMonth(conflict.startMs);
      return {
        eyebrow: "Interview conflict",
        title: `${conflict.item1.scholarship_title} & ${conflict.item2.scholarship_title}`,
        meta: `${formatMalaysiaTime(conflict.startMs)} MYT · Overlapping sessions`,
        tileTop: day,
        tileBottom: month,
        tileSub: formatMalaysiaTime(conflict.startMs),
        actionLabel: "View details",
        actionTo: "/interviews",
      };
    }

    if (sortedInterviews.length > 0) {
      const nextInt = sortedInterviews[0];
      const { day, month } = formatMalaysiaDayMonth(nextInt.ms);
      return {
        eyebrow: "Upcoming interview",
        title: `${nextInt.item.scholarship_title} — ${nextInt.item.round_name}`,
        meta: `${nextInt.item.location_or_link} · ${formatMalaysiaTime(nextInt.ms)} MYT`,
        tileTop: day,
        tileBottom: month,
        tileSub: `${nextInt.item.duration_minutes} min`,
        actionLabel: "View details",
        actionTo: "/interviews",
      };
    }

    if (deadlineEntries.knownFuture.length > 0) {
      const nextDeadline = deadlineEntries.knownFuture[0];
      const { day, month } = formatMalaysiaDayMonth(nextDeadline.deadlineMs);
      return {
        eyebrow: "Nearest deadline",
        title: nextDeadline.scholarship.title,
        meta: `${nextDeadline.scholarship.provider} · ${formatMalaysiaTime(nextDeadline.deadlineMs)} MYT`,
        tileTop: day,
        tileBottom: month,
        tileSub: "MYT",
        actionLabel: "View details",
        actionTo: `/scholarships/${nextDeadline.scholarship.id}`,
      };
    }

    return {
      eyebrow: "Upcoming schedule",
      title: "No interviews or urgent deadlines",
      meta: "Add an interview or save a scholarship deadline to track it here.",
      tileTop: "—",
      tileBottom: "MYT",
      tileSub: "Clear",
      actionLabel: "Open planner",
      actionTo: "/interviews",
    };
  }, [conflicts, sortedInterviews, deadlineEntries]);

  const featuredScholarships = useMemo(() => scholarships.slice(0, 3), [scholarships]);

  const readinessTotals = useMemo(() => {
    let ready = 0;
    let total = 0;
    for (const app of applications) {
      ready += app.checklist.filter((c) => c.is_ready).length;
      total += app.checklist.length;
    }
    return { ready, total };
  }, [applications]);

  const quickDestinations = useMemo(
    () => [
      {
        title: "My profile",
        subtitle: profile.cgpa != null ? `CGPA ${profile.cgpa.toFixed(2)} · ${profile.study_level}` : "Update academic details",
        to: "/profile",
        image: "/images/campus-library-students.jpg",
      },
      {
        title: "My applications",
        subtitle:
          readinessTotals.total > 0
            ? `${readinessTotals.ready} of ${readinessTotals.total} documents ready`
            : `${applications.length} tracked applications`,
        to: "/applications",
        image: "/images/register-library-discussion.jpg",
      },
      {
        title: "Interview planner",
        subtitle:
          conflicts.length > 0
            ? `${conflicts.length} scheduling conflict`
            : `${interviews.length} scheduled session${interviews.length === 1 ? "" : "s"}`,
        to: "/interviews",
        image: "/images/login-library-books.jpg",
      },
      {
        title: "Compare scholarships",
        subtitle: "Compare funding & service bonds",
        to: "/comparison",
        image: "/images/register-library-group.jpg",
      },
    ],
    [profile, readinessTotals, applications.length, conflicts.length, interviews.length]
  );

  const studentName = user?.full_name || profile.full_name || "Student";

  return (
    <div className="sp-dash" aria-label={`Student dashboard for ${studentName}`}>
      {/* First content row — 58:42 feature cards */}
      <section className="sp-hero-row" aria-label="Featured actions">
        <article className="sp-hero-gold">
          <div className="sp-hero-gold-copy">
            <h1 className="sp-hero-title">Explore scholarships</h1>
            <p className="sp-hero-desc">
              {eligibleMatches} of {scholarships.length} monitored Malaysian scholarships match your
              recorded profile.
            </p>
            <Link to="/scholarships" className="sp-hero-light-btn">
              Explore now
            </Link>
          </div>
          <div className="sp-hero-art" aria-hidden="true">
            <div className="sp-hero-art-badge">
              <GraduationCap size={44} strokeWidth={1.6} />
            </div>
          </div>
        </article>

        <article className="sp-hero-dark">
          <div className="sp-hero-dark-copy">
            <span className="sp-hero-eyebrow">{spotlightCard.eyebrow}</span>
            <h2 className="sp-hero-dark-title">{spotlightCard.title}</h2>
            <p className="sp-hero-dark-meta">{spotlightCard.meta}</p>
            <Link to={spotlightCard.actionTo} className="sp-hero-gold-btn">
              {spotlightCard.actionLabel}
            </Link>
          </div>
          <div className="sp-hero-date-tile" aria-hidden="true">
            <span className="sp-date-tile-day">{spotlightCard.tileTop}</span>
            <span className="sp-date-tile-month">{spotlightCard.tileBottom}</span>
            <span className="sp-date-tile-sub">{spotlightCard.tileSub}</span>
          </div>
        </article>
      </section>

      {/* Middle row — three equal scholarship cards */}
      <section className="sp-mid-section" aria-labelledby="dash-scholarships-heading">
        <div className="sp-row-head">
          <h2 id="dash-scholarships-heading" className="sp-row-heading">
            Scholarships
          </h2>
          <Link to="/scholarships" className="sp-view-all-link">
            View all
          </Link>
        </div>

        {featuredScholarships.length === 0 ? (
          <div className="sp-empty-card">
            <p>No scholarships are currently available in the catalogue.</p>
          </div>
        ) : (
          <div className="sp-three-grid">
            {featuredScholarships.map((sch) => (
              <Link
                key={sch.id}
                to={`/scholarships/${sch.id}`}
                className="sp-scholarship-card"
              >
                <div className="sp-scholarship-card-top">
                  <h3 className="sp-scholarship-card-title">{sch.title}</h3>
                  <p className="sp-scholarship-card-funding">{getCoverageSummary(sch)}</p>
                </div>
                <div className="sp-scholarship-card-provider">
                  <span className="sp-provider-dot" aria-hidden="true">
                    {getProviderMonogram(sch.provider)}
                  </span>
                  <span className="sp-provider-name">{sch.provider || "Official provider"}</span>
                </div>
              </Link>
            ))}
          </div>
        )}
      </section>

      {/* Lower row — 60:40 panels */}
      <section className="sp-lower-row" aria-label="Workspace tools and deadlines">
        <div className="sp-panel-card">
          <div className="sp-panel-card-head">
            <h2 className="sp-row-heading">Your workspace</h2>
            <p className="sp-panel-card-sub">
              Continue your profile, checklists, interviews, and side-by-side comparisons
            </p>
          </div>

          <div className="sp-dest-grid">
            {quickDestinations.map((item) => (
              <Link key={item.to} to={item.to} className="sp-dest-tile">
                <img src={item.image} alt="" className="sp-dest-img" />
                <div className="sp-dest-gradient" aria-hidden="true" />
                <div className="sp-dest-label">
                  <span className="sp-dest-title">{item.title}</span>
                  <span className="sp-dest-sub">{item.subtitle}</span>
                </div>
              </Link>
            ))}
          </div>
        </div>

        <div className="sp-panel-card">
          <div className="sp-panel-card-head">
            <h2 className="sp-row-heading">Upcoming deadlines</h2>
            <p className="sp-panel-card-sub">
              Sorted chronologically in Malaysian time (MYT)
            </p>
          </div>

          {deadlineEntries.knownFuture.length === 0 && deadlineEntries.unknown.length === 0 ? (
            <div className="sp-empty-card">
              <p>No upcoming deadlines are scheduled.</p>
            </div>
          ) : (
            <div className="sp-deadlines-stack">
              {deadlineEntries.knownFuture.map(({ scholarship, deadlineMs }) => {
                const { day, month } = formatMalaysiaDayMonth(deadlineMs);
                return (
                  <Link
                    key={scholarship.id}
                    to={`/scholarships/${scholarship.id}`}
                    className="sp-deadline-card"
                  >
                    <div className="sp-deadline-tile" aria-hidden="true">
                      <span className="sp-deadline-tile-day">{day}</span>
                      <span className="sp-deadline-tile-month">{month}</span>
                    </div>
                    <div className="sp-deadline-copy">
                      <span className="sp-deadline-title">{scholarship.title}</span>
                      <span className="sp-deadline-provider">{scholarship.provider}</span>
                    </div>
                    <span className="sp-deadline-arrow" aria-hidden="true">
                      <ArrowUpRight size={15} />
                    </span>
                  </Link>
                );
              })}

              {deadlineEntries.unknown.map((scholarship) => (
                <Link
                  key={scholarship.id}
                  to={`/scholarships/${scholarship.id}`}
                  className="sp-deadline-card"
                >
                  <div className="sp-deadline-tile is-tba" aria-hidden="true">
                    <span className="sp-deadline-tile-day">TBA</span>
                  </div>
                  <div className="sp-deadline-copy">
                    <span className="sp-deadline-title">{scholarship.title}</span>
                    <span className="sp-deadline-provider">{scholarship.provider}</span>
                  </div>
                  <span className="sp-deadline-arrow" aria-hidden="true">
                    <ArrowUpRight size={15} />
                  </span>
                </Link>
              ))}
            </div>
          )}
        </div>
      </section>
    </div>
  );
};
