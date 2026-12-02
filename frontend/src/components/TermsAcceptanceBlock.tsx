import React, { useState } from "react";
import { Link, useNavigate } from "react-router-dom";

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
  const navigate = useNavigate();
  const [hasOpenedTerms, setHasOpenedTerms] = useState(() => readSessionFlag(OPENED_TERMS_KEY));
  const [hasOpenedPrivacy, setHasOpenedPrivacy] = useState(() =>
    readSessionFlag(OPENED_PRIVACY_KEY)
  );
  const [termsOpenHint, setTermsOpenHint] = useState<string | null>(null);
  const [privacyOpenHint, setPrivacyOpenHint] = useState<string | null>(null);

  const hasPrivacyCheckbox = privacyChecked !== undefined && onPrivacyChange !== undefined;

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

  const openDocument = (path: string) => {
    navigate(path);
  };

  const handleTermsChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (!hasOpenedTerms) {
      e.preventDefault();
      markTermsOpened();
      setTermsOpenHint("Please review the Terms of Service first, then check to agree.");
      openDocument("/terms");
      return;
    }
    setTermsOpenHint(null);
    onChange(e.target.checked);
  };

  const handlePrivacyChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (!onPrivacyChange) return;
    if (!hasOpenedPrivacy) {
      e.preventDefault();
      markPrivacyOpened();
      setPrivacyOpenHint("Please review the Privacy Policy first, then check to confirm.");
      openDocument("/privacy");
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
          <Link to="/terms" className="signin-register-link" onClick={markTermsOpened}>
            Terms of Service
          </Link>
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
            <Link to="/privacy" className="signin-register-link" onClick={markPrivacyOpened}>
              Privacy Policy
            </Link>
            .
          </span>
        </label>
      ) : (
        <p className="terms-privacy-sentence">
          Read how we use your information{" "}
          <Link to="/privacy" className="signin-register-link" onClick={markPrivacyOpened}>
            Privacy Policy
          </Link>
          .
        </p>
      )}

      {displayedPrivacyError && (
        <span id={`${checkboxId}-privacy-error`} className="signin-field-error" role="alert">
          {displayedPrivacyError}
        </span>
      )}
    </div>
  );
};
