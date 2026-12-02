import { useState } from "react";
import { Link } from "react-router-dom";
import { CalendarDays, ClipboardList, GraduationCap, Send, ArrowUpRight } from "lucide-react";
import { ApplicationStage, RequirementOutcome, ScholarshipStatus } from "../types";
import {
  evaluateEligibility, getStoredApplications, getStoredInterviews,
  getStoredProfile, getStoredScholarships,
} from "../mock/mockData";
import "./dashboard.css";

const dateOptions = { timeZone: "Asia/Kuala_Lumpur", day: "numeric", month: "short", year: "numeric" } as const;
const deadlineFormat = new Intl.DateTimeFormat("en-MY", dateOptions);
const interviewFormat = new Intl.DateTimeFormat("en-MY", { ...dateOptions, hour: "numeric", minute: "2-digit" });

function timeInMalaysia(value: string) {
  const iso = value.trim().replace(" MYT", "+08:00").replace(" ", "T");
  return Date.parse(/[+-]\d\d:?\d\d$|Z$/i.test(iso) || !iso.includes("T") ? iso : iso + "+08:00");
}

export function DashboardPage() {
  const [data] = useState(() => {
    const applications = getStoredApplications();
    const scholarships = getStoredScholarships();
    const profile = getStoredProfile();
    const now = Date.now();
    const open = scholarships.filter(s => s.status === ScholarshipStatus.OPEN &&
      !(timeInMalaysia(s.deadline || "") < now));
    const tracked = new Set(applications.map(a => a.scholarship_id));
    const available = open.filter(s => !tracked.has(s.id));
    const matches = available.filter(s => {
      const required = evaluateEligibility(s, profile).evaluations.filter(r => r.is_mandatory);
      return required.length > 0 && required.every(r => r.outcome === RequirementOutcome.SATISFIED);
    });
    if (!matches.length) {
      for (let i = available.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [available[i], available[j]] = [available[j], available[i]];
      }
    }
    const preparing = applications.filter(a => [ApplicationStage.SAVED, ApplicationStage.PREPARING].includes(a.stage));
    const ongoing = applications.filter(a => preparing.includes(a) ||
      [ApplicationStage.SUBMITTED, ApplicationStage.INTERVIEW].includes(a.stage));
    const updated = (a: typeof applications[number]) => timeInMalaysia(a.updated_at || a.submitted_at || "") || 0;
    ongoing.sort((a, b) => updated(b) - updated(a));
    const upcoming = getStoredInterviews().map(item => ({ ...item, time: timeInMalaysia(item.scheduled_at) }))
      .filter(item => item.time >= now && /^(confirmed|scheduled|rescheduled)$/i.test(item.status))
      .sort((a, b) => a.time - b.time);
    return {
      open: open.length, preparing: preparing.length,
      submitted: applications.filter(a => a.submitted_at || a.stage === ApplicationStage.SUBMITTED).length,
      applications: ongoing.slice(0, 3), scholarships, upcoming,
      shortlist: (matches.length ? matches : available).slice(0, 3),
    };
  });

  const stats = [
    { label: "Open scholarships", value: data.open, icon: GraduationCap },
    { label: "Preparing", value: data.preparing, icon: ClipboardList },
    { label: "Total applications", value: data.submitted, icon: Send },
    { label: "Interviews", value: data.upcoming.length, icon: CalendarDays },
  ];

  return <div className="student-overview">
    <h1>Dashboard</h1>
    <dl className="overview-stats">
      {stats.map(({ label, value, icon: Icon }) => <div key={label}>
        <dt><Icon size={18} aria-hidden="true" />{label}</dt><dd>{value}</dd>
      </div>)}
    </dl>
    <div className="overview-grid">
      <section>
        <header><h2>My Application</h2><Link to="/applications">View all</Link></header>
        {data.applications.map(app => <Link className="overview-row" key={app.id} to={`/applications#application-${app.id}`}>
          <strong>{data.scholarships.find(s => s.id === app.scholarship_id)?.title || "Scholarship application"}</strong>
          <span>{app.stage}</span>
        </Link>)}
        {!data.applications.length && <p>No ongoing applications.</p>}
      </section>
      <section>
        <header><h2>Upcoming interviews</h2><Link to="/interviews">View all</Link></header>
        {data.upcoming.slice(0, 3).map(item => <Link className="overview-row" key={item.id} to={`/interviews#interview-${item.id}`}>
          <div><strong>{item.scholarship_title}</strong><small>{interviewFormat.format(item.time)} MYT</small></div>
          {((item.previous_scheduled_at && timeInMalaysia(item.previous_scheduled_at) !== item.time) ||
            item.status.toLowerCase() === "rescheduled") && <span>Time changed</span>}
        </Link>)}
        {!data.upcoming.length && <p>No upcoming interviews.</p>}
      </section>
      <section className="overview-scholarships">
        <header><h2>Scholarships</h2><Link to="/scholarships">View all</Link></header>
        {data.shortlist.map(s => <Link className="overview-row" key={s.id} to={`/scholarships/${s.id}`}>
          <strong>{s.title}</strong>
          <small>{Number.isFinite(timeInMalaysia(s.deadline || "")) ? "Closes " + deadlineFormat.format(timeInMalaysia(s.deadline)) : "Deadline unknown"}</small>
          <ArrowUpRight aria-hidden="true" size={16} />
        </Link>)}
        {!data.shortlist.length && <p>No additional open scholarships.</p>}
      </section>
    </div>
  </div>;
}
