import React, { useState } from "react";
import {
  CheckCircle2,
  Flag,
  HelpCircle,
  LifeBuoy,
  Send,
} from "lucide-react";
import { useAuth } from "../features/auth/AuthContext";
import "../styles/liquid-glass-dashboard.css";

interface SupportTicket {
  id: string;
  category: string;
  subject: string;
  description: string;
  createdAt: string;
}

const REPORT_CATEGORIES = [
  "Bug or Technical Issue",
  "Scholarship Data Correction",
  "Eligibility & Profile Help",
  "Document Checklist Help",
  "General Support / Feedback",
];

const QUICK_FAQS = [
  {
    q: "Why does a scholarship say 'Not Disclosed' or 'Needs Clarification'?",
    a: "ScholarPal uses deterministic eligibility evaluation. If a required profile field (such as household income or CGPA) is missing or optional, we never guess—update your Profile or use the Clarification chips on the scholarship page.",
  },
  {
    q: "Can ScholarPal submit my scholarship application automatically?",
    a: "No (Rule 7). ScholarPal helps you discover, prepare checklists, and track stages, while final submissions must always be completed directly on the official provider portal.",
  },
  {
    q: "How do I report an outdated scholarship deadline or broken portal link?",
    a: "Select 'Scholarship Data Correction' in the form on this page and include the scholarship name so our review queue can verify and update it.",
  },
];

export function ReportPage(): React.ReactElement {
  const { user } = useAuth();
  const [category, setCategory] = useState(REPORT_CATEGORIES[0]);
  const [subject, setSubject] = useState("");
  const [description, setDescription] = useState("");
  const [submittedTickets, setSubmittedTickets] = useState<SupportTicket[]>([]);
  const [justSubmitted, setJustSubmitted] = useState(false);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!subject.trim() || !description.trim()) return;

    const newTicket: SupportTicket = {
      id: `REP-${Date.now().toString().slice(-5)}`,
      category,
      subject: subject.trim(),
      description: description.trim(),
      createdAt: new Date().toLocaleString("en-MY", {
        timeZone: "Asia/Kuala_Lumpur",
        dateStyle: "medium",
        timeStyle: "short",
      }),
    };

    setSubmittedTickets((prev) => [newTicket, ...prev]);
    setSubject("");
    setDescription("");
    setJustSubmitted(true);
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
            Report bugs, flag outdated scholarship details, or reach out for help with your
            ScholarPal workspace{user?.full_name ? `, ${user.full_name}` : ""}.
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
              Describe the issue or question below and our support team will review it.
            </p>
          </div>

          {justSubmitted && (
            <div
              className="lg-live-item"
              role="status"
              style={{
                background: "rgba(255, 244, 198, 0.9)",
                borderColor: "rgba(253, 196, 8, 0.7)",
              }}
            >
              <span style={{ display: "inline-flex", alignItems: "center", gap: 8, fontSize: "0.84rem", fontWeight: 600 }}>
                <CheckCircle2 size={17} aria-hidden="true" />
                Report logged! Thank you for helping improve ScholarPal.
              </span>
            </div>
          )}

          <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: "0.9rem" }}>
            <label style={{ display: "flex", flexDirection: "column", gap: 6, fontSize: "0.82rem", fontWeight: 600 }}>
              <span>Category</span>
              <select
                value={category}
                onChange={(e) => setCategory(e.target.value)}
                className="lg-search-input"
                style={{ paddingLeft: "0.95rem", borderRadius: 14 }}
              >
                {REPORT_CATEGORIES.map((cat) => (
                  <option key={cat} value={cat}>
                    {cat}
                  </option>
                ))}
              </select>
            </label>

            <label style={{ display: "flex", flexDirection: "column", gap: 6, fontSize: "0.82rem", fontWeight: 600 }}>
              <span>Subject</span>
              <input
                type="text"
                required
                value={subject}
                onChange={(e) => {
                  setSubject(e.target.value);
                  setJustSubmitted(false);
                }}
                placeholder="Brief summary of the issue or question"
                className="lg-search-input"
                style={{ paddingLeft: "0.95rem", borderRadius: 14 }}
              />
            </label>

            <label style={{ display: "flex", flexDirection: "column", gap: 6, fontSize: "0.82rem", fontWeight: 600 }}>
              <span>Details</span>
              <textarea
                required
                rows={4}
                value={description}
                onChange={(e) => {
                  setDescription(e.target.value);
                  setJustSubmitted(false);
                }}
                placeholder="Include steps to reproduce, scholarship name, or what you need help with..."
                className="lg-search-input"
                style={{
                  height: "auto",
                  padding: "0.75rem 0.95rem",
                  borderRadius: 16,
                  resize: "vertical",
                }}
              />
            </label>

            <div>
              <button
                type="submit"
                className="lg-events-cta"
                style={{ gap: 7, cursor: "pointer", padding: "0.65rem 1.35rem" }}
              >
                <Send size={15} aria-hidden="true" />
                <span>Submit Report</span>
              </button>
            </div>
          </form>

          {submittedTickets.length > 0 && (
            <div className="lg-live-list" style={{ marginTop: "0.5rem" }}>
              <p className="lg-panel-subtitle" style={{ fontWeight: 700 }}>
                Your recent submissions
              </p>
              {submittedTickets.map((t) => (
                <div key={t.id} className="lg-live-item">
                  <div className="lg-live-item-main">
                    <strong>
                      {t.id} · {t.subject}
                    </strong>
                    <small>
                      {t.category} · {t.createdAt} MYT
                    </small>
                  </div>
                </div>
              ))}
            </div>
          )}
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
                style={{ flexDirection: "column", alignItems: "flex-start", gap: 4, padding: "0.85rem 0.95rem" }}
              >
                <strong style={{ fontSize: "0.84rem" }}>{item.q}</strong>
                <p style={{ fontSize: "0.78rem", lineHeight: 1.5, color: "#5c574e" }}>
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
