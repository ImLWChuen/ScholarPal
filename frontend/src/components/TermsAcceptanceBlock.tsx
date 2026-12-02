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
    if (!hasOpenedTerms) {
      e.preventDefault();
      setTermsOpenHint("Please review the Terms of Service first, then check to agree.");
      openDocumentDialog("terms");
      return;
    }
    setTermsOpenHint(null);
    onChange(e.target.checked);
  };

  const handlePrivacyChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (!onPrivacyChange) return;
    if (!hasOpenedPrivacy) {
      e.preventDefault();
      setPrivacyOpenHint("Please review the Privacy Policy first, then check to confirm.");
      openDocumentDialog("privacy");
      return;
    }
    setPrivacyOpenHint(null);
    onPrivacyChange(e.target.checked);
  };

  const displayedTermsError = error || termsOpenHint;
  const displayedPrivacyError = privacyError || privacyOpenHint;

  return (
    <div className="terms-acceptance-block">
      <label htmlFor={checkboxId} className="terms-checkbox-row">
        <input
          id={checkboxId}
          type="checkbox"
          className="terms-checkbox-input"
          checked={checked}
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
          .
        </span>
      </label>

      {displayedTermsError && (
        <span id={`${checkboxId}-error`} className="signin-field-error" role="alert">
          {displayedTermsError}
        </span>
      )}

      {hasPrivacyCheckbox ? (
        <label htmlFor={`${checkboxId}-privacy`} className="terms-checkbox-row">
          <input
            id={`${checkboxId}-privacy`}
            type="checkbox"
            className="terms-checkbox-input"
            checked={privacyChecked}
            onChange={handlePrivacyChange}
            disabled={disabled}
            aria-invalid={Boolean(displayedPrivacyError)}
            aria-describedby={displayedPrivacyError ? `${checkboxId}-privacy-error` : undefined}
          />
          <span className="terms-checkbox-text">
            Read how we use your information{" "}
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
      ) : (
        <p className="terms-privacy-sentence">
          Read how we use your information{" "}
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
        </p>
      )}

      {displayedPrivacyError && (
        <span id={`${checkboxId}-privacy-error`} className="signin-field-error" role="alert">
          {displayedPrivacyError}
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
                  <p>
                    ScholarPal provides scholarship discovery, deterministic eligibility estimates,
                    document readiness checklists, interview conflict checks, and award comparison
                    tools for students. You are responsible for keeping your account accurate and
                    verifying official scholarship deadlines directly with providers.
                  </p>
                </>
              ) : (
                <>
                  <p className="legal-meta">Effective date: 2 December 2026 · Version 2026-12-02</p>
                  <p>
                    ScholarPal collects your account details, Student Profile information, and
                    session security cookies strictly to authenticate your session, isolate student
                    records, compute eligibility estimates, and track preparation checklists.
                  </p>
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
