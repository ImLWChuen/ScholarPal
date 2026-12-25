import React, { useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, Mail, ShieldCheck } from "lucide-react";
import { ApiError } from "../api/client";
import type { EmailPreferencesDto, EmailPreferencesUpdateDto } from "../api/notifications";
import {
  useEmailPreferences,
  useUpdateEmailPreferences,
} from "../features/notifications/hooks";
import { Badge, Button, Card, ToggleSwitch } from "./ui";

type PreferenceKey = keyof EmailPreferencesUpdateDto;

interface PreferenceOption {
  key: PreferenceKey;
  label: string;
  description: string;
}

const STUDENT_OPTIONS: PreferenceOption[] = [
  {
    key: "new_scholarships_digest",
    label: "New approved scholarships digest",
    description: "At most one daily MYT summary of newly verified scholarships matching your profile.",
  },
  {
    key: "scholarship_updates",
    label: "Tracked scholarship updates",
    description: "Notify me when deadlines, eligibility criteria, or documents change on my saved applications.",
  },
  {
    key: "deadline_reminders",
    label: "Application deadline & scheduled reminders",
    description: "7-day, 3-day, 1-day, and custom reminders with direct official portal links.",
  },
  {
    key: "interview_alerts",
    label: "Interview alerts & conflict warnings",
    description: "Confirmations, reschedules, status updates, and overlap detection.",
  },
  {
    key: "offer_alerts",
    label: "Award offer & response deadline alerts",
    description: "Summaries when offers are recorded and reminders before pending response deadlines.",
  },
  {
    key: "support_report_updates",
    label: "Support report updates",
    description: "Notifications when administrators resolve or respond to your submitted reports.",
  },
];

const ADMIN_OPTIONS: PreferenceOption[] = [
  {
    key: "admin_crawler_digest",
    label: "Crawler & manual import review digests",
    description: "Batched digest of new draft versions, clarifications, and AI evidence conflicts.",
  },
  {
    key: "admin_source_alerts",
    label: "Portal health & recovery alerts",
    description: "Deduplicated alerts when monitored scholarship portals repeatedly fail or recover.",
  },
  {
    key: "admin_support_reports",
    label: "New student support reports",
    description: "Immediate alert when a student submits a data correction or support ticket.",
  },
];

const DEFAULT_PREFS: EmailPreferencesDto = {
  email_enabled: true,
  new_scholarships_digest: true,
  scholarship_updates: true,
  interview_alerts: true,
  deadline_reminders: true,
  offer_alerts: true,
  support_report_updates: true,
  admin_crawler_digest: true,
  admin_source_alerts: true,
  admin_support_reports: true,
  updated_at: null,
};

interface EmailNotificationPreferencesCardProps {
  role: "student" | "administrator";
  compact?: boolean;
}

export const EmailNotificationPreferencesCard: React.FC<
  EmailNotificationPreferencesCardProps
> = ({ role, compact = false }) => {
  const [expanded, setExpanded] = useState(!compact);
  const { data, isLoading, isError, refetch } = useEmailPreferences(expanded);
  const updateMutation = useUpdateEmailPreferences();
  const [savedNotice, setSavedNotice] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const prefs = data ?? DEFAULT_PREFS;
  const options = role === "administrator" ? ADMIN_OPTIONS : STUDENT_OPTIONS;

  useEffect(() => {
    if (!savedNotice) return;
    const id = window.setTimeout(() => setSavedNotice(false), 2500);
    return () => window.clearTimeout(id);
  }, [savedNotice]);

  const handleToggle = async (key: PreferenceKey, nextValue: boolean) => {
    setErrorMessage(null);
    setSavedNotice(false);
    try {
      await updateMutation.mutateAsync({ [key]: nextValue });
      setSavedNotice(true);
    } catch (err) {
      setErrorMessage(
        err instanceof ApiError
          ? err.message
          : "Could not save email preference right now. Please try again."
      );
    }
  };

  return (
    <Card
      className="sp-email-prefs-card"
      style={{ marginTop: "1rem" }}
      aria-label="Email notification preferences"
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
            <Mail size={16} aria-hidden="true" />
            <h3 className="card-title" style={{ margin: 0, fontSize: "1rem" }}>
              Email Notification Preferences
            </h3>
            <Badge variant="neutral">
              <ShieldCheck
                size={12}
                style={{ verticalAlign: "-2px", marginRight: 4 }}
                aria-hidden="true"
              />
              Security alerts always on
            </Badge>
            {savedNotice && (
              <Badge variant="success">
                <CheckCircle2
                  size={12}
                  style={{ verticalAlign: "-2px", marginRight: 4 }}
                  aria-hidden="true"
                />
                Saved
              </Badge>
            )}
          </div>
          <p className="text-muted" style={{ margin: "0.35rem 0 0", fontSize: "0.86rem" }}>
            Choose which ScholarPal updates are sent to your account email. Password resets and
            account security alerts are always delivered.
          </p>
        </div>

        {compact && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => setExpanded((prev) => !prev)}
          >
            {expanded ? "Hide Email Settings" : "Manage Email Alerts"}
          </Button>
        )}
      </div>

      {expanded && (
        <div style={{ marginTop: "1rem", display: "flex", flexDirection: "column", gap: "0.75rem" }}>
          {errorMessage && (
            <div className="alert-banner danger-banner" role="alert" style={{ margin: 0 }}>
              <AlertCircle size={16} aria-hidden="true" />
              <span>{errorMessage}</span>
            </div>
          )}

          {isError && !data ? (
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: "0.75rem",
                flexWrap: "wrap",
                padding: "0.65rem 0.85rem",
                borderRadius: 10,
                background: "rgba(12, 11, 8, 0.03)",
              }}
            >
              <span className="text-sm text-muted">
                Unable to load your saved email preferences right now.
              </span>
              <Button type="button" variant="outline" size="sm" onClick={() => void refetch()}>
                Retry
              </Button>
            </div>
          ) : (
            <>
              <div
                style={{
                  padding: "0.75rem 0.9rem",
                  borderRadius: 10,
                  border: "1px solid rgba(12, 11, 8, 0.08)",
                  background: "rgba(245, 184, 0, 0.07)",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: "0.75rem",
                  flexWrap: "wrap",
                }}
              >
                <div>
                  <strong style={{ fontSize: "0.9rem" }}>Enable non-security email notifications</strong>
                  <p className="text-muted" style={{ margin: "0.2rem 0 0", fontSize: "0.82rem" }}>
                    Master switch for all digests, reminders, and operational alerts below.
                  </p>
                </div>
                <ToggleSwitch
                  checked={prefs.email_enabled}
                  disabled={isLoading || updateMutation.isPending}
                  onChange={(next) => void handleToggle("email_enabled", next)}
                  label={prefs.email_enabled ? "On" : "Off"}
                  ariaLabel="Enable non-security email notifications"
                />
              </div>

              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))",
                  gap: "0.65rem",
                  opacity: prefs.email_enabled ? 1 : 0.55,
                }}
              >
                {options.map((opt) => {
                  const checked = Boolean(prefs[opt.key]);
                  return (
                    <div
                      key={opt.key}
                      style={{
                        padding: "0.75rem 0.85rem",
                        borderRadius: 10,
                        border: "1px solid rgba(12, 11, 8, 0.08)",
                        background: "rgba(255, 255, 255, 0.72)",
                        display: "flex",
                        flexDirection: "column",
                        justifyContent: "space-between",
                        gap: "0.55rem",
                      }}
                    >
                      <div>
                        <div style={{ fontWeight: 600, fontSize: "0.88rem" }}>{opt.label}</div>
                        <p
                          className="text-muted"
                          style={{ margin: "0.2rem 0 0", fontSize: "0.8rem", lineHeight: 1.4 }}
                        >
                          {opt.description}
                        </p>
                      </div>
                      <ToggleSwitch
                        checked={checked}
                        disabled={isLoading || updateMutation.isPending || !prefs.email_enabled}
                        onChange={(next) => void handleToggle(opt.key, next)}
                        label={checked ? "Enabled" : "Muted"}
                        ariaLabel={opt.label}
                      />
                    </div>
                  );
                })}
              </div>
            </>
          )}
        </div>
      )}
    </Card>
  );
};
