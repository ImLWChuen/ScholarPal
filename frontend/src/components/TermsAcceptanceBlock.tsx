import React, { useEffect, useState } from "react";
import { X } from "lucide-react";

const OPENED_TERMS_KEY = "scholarpal_opened_terms";
const OPENED_PRIVACY_KEY = "scholarpal_opened_privacy";

function readSessionFlag(key: string): boolean {
  try {
    return sessionStorage.getItem(key) === "1";
  } catch {
    return false;
  }
}

function writeSessionFlag(key: string): void {
  try {
    sessionStorage.setItem(key, "1");
  } catch {
    // Ignore storage errors
  }
}

type LegalDocKind = "terms" | "privacy" | null;

interface TermsAcceptanceBlockProps {
  checkboxId: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
  error?: string | null;
  privacyChecked?: boolean;
  onPrivacyChange?: (checked: boolean) => void;
  privacyError?: string | null;
  disabled?: boolean;
}

export const TermsAcceptanceBlock: React.FC<TermsAcceptanceBlockProps> = ({
  checkboxId,
  checked,
  onChange,
  error,
  privacyChecked,
  onPrivacyChange,
  privacyError,
  disabled = false,
}) => {
  const [hasOpenedTerms, setHasOpenedTerms] = useState(() => readSessionFlag(OPENED_TERMS_KEY));
  const [hasOpenedPrivacy, setHasOpenedPrivacy] = useState(() =>
    readSessionFlag(OPENED_PRIVACY_KEY)
  );
  const [termsOpenHint, setTermsOpenHint] = useState<string | null>(null);
  const [privacyOpenHint, setPrivacyOpenHint] = useState<string | null>(null);
  const [activeDialog, setActiveDialog] = useState<LegalDocKind>(null);

  const hasPrivacyCheckbox = privacyChecked !== undefined && onPrivacyChange !== undefined;
  const isCombinedChecked = hasPrivacyCheckbox ? checked && Boolean(privacyChecked) : checked;

  useEffect(() => {
    if (!activeDialog) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setActiveDialog(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [activeDialog]);

  const markTermsOpened = () => {
    writeSessionFlag(OPENED_TERMS_KEY);
    setHasOpenedTerms(true);
    setTermsOpenHint(null);
  };

  const markPrivacyOpened = () => {
    writeSessionFlag(OPENED_PRIVACY_KEY);
    setHasOpenedPrivacy(true);
    setPrivacyOpenHint(null);
  };

  const openDocumentDialog = (doc: "terms" | "privacy") => {
    if (doc === "terms") {
      markTermsOpened();
    } else {
      markPrivacyOpened();
    }
    setActiveDialog(doc);
  };

  const handleTermsChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const next = e.target.checked;
    if (!hasOpenedTerms) {
      e.preventDefault();
      setTermsOpenHint("Please review the Terms of Service first, then check to agree.");
      openDocumentDialog("terms");
      return;
    }
    setTermsOpenHint(null);
    setPrivacyOpenHint(null);
    onChange(next);
    if (onPrivacyChange) {
      onPrivacyChange(next);
    }
  };

  const displayedTermsError = error || privacyError || termsOpenHint || privacyOpenHint;

  return (
    <div className="terms-acceptance-block">
      <label htmlFor={checkboxId} className="terms-checkbox-row">
        <input
          id={checkboxId}
          type="checkbox"
          className="terms-checkbox-input"
          checked={isCombinedChecked}
          onChange={handleTermsChange}
          disabled={disabled}
          aria-invalid={Boolean(displayedTermsError)}
          aria-describedby={displayedTermsError ? `${checkboxId}-error` : undefined}
        />
        <span className="terms-checkbox-text">
          I agree to the{" "}
          <a
            href="/terms"
            className="signin-register-link"
            onClick={(e) => {
              e.preventDefault();
              openDocumentDialog("terms");
            }}
          >
            Terms of Service
          </a>
          . Read how we use your information{" "}
          <a
            href="/privacy"
            className="signin-register-link"
            onClick={(e) => {
              e.preventDefault();
              openDocumentDialog("privacy");
            }}
          >
            Privacy Policy
          </a>
          .
        </span>
      </label>

      {displayedTermsError && (
        <span id={`${checkboxId}-error`} className="signin-field-error" role="alert">
          {displayedTermsError}
        </span>
      )}

      {activeDialog && (
        <div
          className="legal-dialog-backdrop"
          role="presentation"
          onClick={() => setActiveDialog(null)}
        >
          <div
            className="legal-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby={`${checkboxId}-dialog-title`}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="legal-dialog-header">
              <h2 id={`${checkboxId}-dialog-title`} className="legal-dialog-title">
                {activeDialog === "terms" ? "Terms of Service" : "Privacy Policy"}
              </h2>
              <button
                type="button"
                className="legal-dialog-close"
                onClick={() => setActiveDialog(null)}
                aria-label="Close document"
              >
                <X size={18} aria-hidden="true" />
              </button>
            </div>
            <div className="legal-dialog-body">
              {activeDialog === "terms" ? (
                <>
                  <p className="legal-meta">Effective date: 2 December 2026 · Version 2026-12-02</p>

                  <div className="legal-review-flag">
                    <strong>Team review before publication:</strong> Confirm legal operator name,
                    governing jurisdiction, contact email, retention periods, and third-party
                    processing disclosures marked below before public release.
                  </div>

                  <section className="legal-section">
                    <h2>1. What ScholarPal provides</h2>
                    <p>
                      ScholarPal provides a scholarship discovery catalogue, deterministic
                      eligibility estimates, document readiness checklists, interview conflict
                      checks, and award offer comparison tools for students.{" "}
                      <em>[Team review: Confirm legal operator/entity name before publication.]</em>
                    </p>
                  </section>

                  <section className="legal-section">
                    <h2>2. Advisory nature of eligibility estimates</h2>
                    <p>
                      Eligibility results shown on ScholarPal are{" "}
                      <strong>advisory estimates</strong> computed from recorded criteria and the
                      profile information you choose to enter. Scholarship providers verify official
                      documents and make all final shortlisting, interview, and award decisions.
                    </p>
                  </section>

                  <section className="legal-section">
                    <h2>3. Official portal submissions</h2>
                    <p>
                      ScholarPal does not submit applications on your behalf. You are responsible
                      for reviewing official scholarship terms and submitting your application
                      directly on each provider’s official portal before their closing deadline.
                    </p>
                  </section>

                  <section className="legal-section">
                    <h2>4. Accounts, accuracy, and acceptable use</h2>
                    <p>
                      You agree to provide accurate registration information, keep your sign-in
                      credentials secure, and use ScholarPal only for lawful educational and
                      administrative purposes.
                    </p>
                  </section>

                  <section className="legal-section">
                    <h2>5. Contact and data handling</h2>
                    <p>
                      Information about how ScholarPal collects and uses personal data is set out in
                      our{" "}
                      <button
                        type="button"
                        className="signin-register-link legal-inline-trigger"
                        onClick={() => openDocumentDialog("privacy")}
                      >
                        Privacy Policy
                      </button>
                      . Questions about these Terms may be directed to:{" "}
                      <em>
                        [Team review: Insert verified support/legal contact email and retention
                        policy]
                      </em>
                      .
                    </p>
                  </section>
                </>
              ) : (
                <>
                  <p className="legal-meta">Effective date: 2 December 2026 · Version 2026-12-02</p>

                  <div className="legal-review-flag">
                    <strong>Team review before publication:</strong> Confirm the legal operator
                    name, privacy contact email, data retention periods, and third-party processor
                    details marked below before public launch.
                  </div>

                  <section className="legal-section">
                    <h2>1. Who operates ScholarPal</h2>
                    <p>
                      ScholarPal is a student scholarship discovery, eligibility estimation, and
                      application preparation platform.{" "}
                      <em>
                        [Team review: Confirm legal operator/organisation name and official contact
                        email before publication.]
                      </em>
                    </p>
                  </section>

                  <section className="legal-section">
                    <h2>2. Information we collect and where it comes from</h2>
                    <p>
                      <strong>Account data collected at registration:</strong> When you create an
                      account with email, we collect your full name, email address, a salted
                      Argon2id password hash, and the version and timestamp of your Terms of Service
                      acceptance. When you sign in with Google or Apple, we receive your verified
                      provider subject ID, email address (including Apple private relay addresses if
                      chosen), and your name if provided on first authorisation.
                    </p>
                    <p>
                      <strong>Profile data collected later for matching:</strong> After
                      registration, you may optionally add academic and demographic details in your
                      Student Profile—such as study level, citizenship, state of origin, CGPA, field
                      of study, subject grades, and monthly household income. Household income is
                      optional and remains undisclosed (null) unless you enter it; it is used solely
                      for need-based eligibility matching.
                    </p>
                    <p>
                      <strong>Preparation records:</strong> We store your saved scholarship
                      applications, document readiness checklist flags, preparation tasks, interview
                      dates, and award offer comparisons.
                    </p>
                  </section>

                  <section className="legal-section">
                    <h2>3. Required vs. optional fields</h2>
                    <p>
                      Your full name, email address, authentication credential (password or
                      Google/Apple link), and Terms of Service acceptance are required to create and
                      secure your account. Without them, an account cannot be created. Profile
                      fields such as household income or CGPA are optional; omitting them never
                      prevents account creation and simply marks related scholarship criteria as
                      needing clarification.
                    </p>
                  </section>

                  <section className="legal-section">
                    <h2>4. Why we use your information and who receives it</h2>
                    <p>
                      We use your account and profile information strictly to authenticate your
                      session, enforce per-student record isolation, run deterministic eligibility
                      estimates, and track your preparation checklists. ScholarPal does not
                      auto-submit applications to scholarship providers. When you follow a link to
                      apply on an official provider’s external portal, any information you submit
                      there is governed by that provider’s own privacy policy.
                    </p>
                    <p>
                      <em>
                        [Team review: Confirm hosting infrastructure, email delivery provider (SMTP),
                        and retention periods before publication. External LLM/Jev services, when
                        configured, are used for extracting public scholarship criteria rather than
                        student profile decisions.]
                      </em>
                    </p>
                  </section>

                  <section className="legal-section">
                    <h2>5. Your rights, choices, and questions</h2>
                    <p>
                      You can view, update, or delete your reusable Student Profile at any time from
                      your workspace. Any optional data-sharing or communication preferences are
                      separate from account creation and are never required to use ScholarPal. To
                      request access, correction, or ask privacy questions, contact:{" "}
                      <em>
                        [Team review: Insert verified privacy contact email before publication]
                      </em>
                      .
                    </p>
                  </section>
                </>
              )}
            </div>
            <div className="legal-dialog-footer">
              <a
                href={activeDialog === "terms" ? "/terms" : "/privacy"}
                target="_blank"
                rel="noopener noreferrer"
                className="signin-register-link"
              >
                Open full page in new tab
              </a>
              <button
                type="button"
                className="signin-submit-btn legal-dialog-done"
                onClick={() => setActiveDialog(null)}
              >
                Done
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
