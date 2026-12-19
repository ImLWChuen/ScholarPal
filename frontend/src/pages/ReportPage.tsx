import React, { useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Flag,
  HelpCircle,
  LifeBuoy,
  Send,
  Trash2,
} from "lucide-react";
import { Button } from "../components/ui";
import { useAuth } from "../features/auth/AuthContext";
import "../styles/liquid-glass-dashboard.css";

interface SupportTicket {
  id: string;
  category: string;
  subject: string;
  description: string;
  createdAt: string;
}

function getTicketStorageKey(userId?: string | null): string {
  return `sp_support_tickets:${userId || "guest"}`;
}

function loadSavedTickets(userId?: string | null): SupportTicket[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(getTicketStorageKey(userId));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? (parsed as SupportTicket[]) : [];
  } catch {
    return [];
  }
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
    a: "No. ScholarPal helps you discover, prepare checklists, and track stages, while final submissions must always be completed directly on the official provider portal.",
  },
  {
    q: "How do I report an outdated scholarship deadline or broken portal link?",
    a: "Select 'Scholarship Data Correction' in the form on this page and include the scholarship name so our review queue can verify and update it.",
  },
];

function generateTicketId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `REP-${crypto.randomUUID().slice(0, 8).toUpperCase()}`;
  }
  const rand = Math.random().toString(36).slice(2, 6).toUpperCase();
  return `REP-${Date.now().toString(36).toUpperCase()}-${rand}`;
}

export function ReportPage(): React.ReactElement {
  const { user } = useAuth();
  const [category, setCategory] = useState(REPORT_CATEGORIES[0]);
  const [subject, setSubject] = useState("");
  const [description, setDescription] = useState("");
  const [submittedTickets, setSubmittedTickets] = useState<SupportTicket[]>(() =>
    loadSavedTickets(user?.id)
  );
  const [justSubmitted, setJustSubmitted] = useState(false);
  const [storageError, setStorageError] = useState<string | null>(null);

  useEffect(() => {
    setSubmittedTickets(loadSavedTickets(user?.id));
    setStorageError(null);
    const storageKey = getTicketStorageKey(user?.id);
    const onStorage = (event: StorageEvent) => {
      if (event.key === null || event.key === storageKey) {
        setSubmittedTickets(loadSavedTickets(user?.id));
      }
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, [user?.id]);

  const mutateSavedTickets = (
    updater: (current: SupportTicket[]) => SupportTicket[]
  ): boolean => {
    setStorageError(null);
    const current = loadSavedTickets(user?.id);
    const next = updater(current);
    try {
      window.localStorage.setItem(getTicketStorageKey(user?.id), JSON.stringify(next));
      setSubmittedTickets(next);
      return true;
    } catch {
      setStorageError(
        "Unable to save your report log in browser storage (storage may be full or restricted). Your draft has been kept."
      );
      return false;
    }
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!subject.trim() || !description.trim()) return;

    const newTicket: SupportTicket = {
      id: generateTicketId(),
      category,
      subject: subject.trim(),
      description: description.trim(),
      createdAt: new Date().toLocaleString("en-MY", {
        timeZone: "Asia/Kuala_Lumpur",
        dateStyle: "medium",
        timeStyle: "short",
      }),
    };

    const saved = mutateSavedTickets((current) => [newTicket, ...current]);
    if (saved) {
      setSubject("");
      setDescription("");
      setJustSubmitted(true);
    } else {
      setJustSubmitted(false);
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

          {storageError && (
            <div className="alert-banner danger-banner" role="alert">
              <AlertCircle size={16} aria-hidden="true" />
              <span>{storageError}</span>
            </div>
          )}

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
                className="lg-about-select"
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
                className="lg-about-input"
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
                className="lg-rich-textarea"
              />
            </label>

            <div>
              <Button type="submit" variant="primary" size="sm">
                <Send size={15} style={{ marginRight: 6 }} aria-hidden="true" />
                Submit Report
              </Button>
            </div>
          </form>

          {submittedTickets.length > 0 && (
            <div className="lg-live-list" style={{ marginTop: "0.5rem" }}>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                <p className="lg-panel-subtitle" style={{ fontWeight: 700 }}>
                  Saved report log (stored locally in this browser)
                </p>
                <button
                  type="button"
                  className="lg-see-all"
                  style={{ background: "transparent", border: 0, cursor: "pointer" }}
                  onClick={() => mutateSavedTickets(() => [])}
                >
                  Clear all
                </button>
              </div>
              {submittedTickets.map((t, index) => (
                <div key={`${t.id}-${index}`} className="lg-live-item">
                  <div className="lg-live-item-main">
                    <strong>
                      {t.id} · {t.subject}
                    </strong>
                    <small>
                      {t.category} · {t.createdAt} MYT
                    </small>
                  </div>
                  <button
                    type="button"
                    className="lg-collapse-btn"
                    title="Remove report entry"
                    aria-label={`Remove ${t.id}`}
                    onClick={() =>
                      mutateSavedTickets((current) => {
                        const matchIdx = current.findIndex(
                          (entry) =>
                            entry.id === t.id &&
                            entry.subject === t.subject &&
                            entry.createdAt === t.createdAt
                        );
                        if (matchIdx === -1) return current;
                        return current.filter((_, i) => i !== matchIdx);
                      })
                    }
                  >
                    <Trash2 size={13} />
                  </button>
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
