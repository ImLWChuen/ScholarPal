import React, { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { AlertCircle, ArrowLeft } from "lucide-react";
import { ApiError } from "../api/client";
import { ScholarPalCampusPhoto } from "../components/ScholarPalCampusPhoto";
import { TermsAcceptanceBlock } from "../components/TermsAcceptanceBlock";
import { useAuth } from "../features/auth/AuthContext";

const FINISH_DRAFT_KEY = "scholarpal_finish_signup_draft";

export const FinishSignupPage: React.FC = () => {
  const { completeOAuthRegistration, isAuthenticated, user } = useAuth();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();

  const token = searchParams.get("token") || "";
  const provider = searchParams.get("provider") || "";
  const email = searchParams.get("email") || "";
  const initialName = searchParams.get("name") || "";

  const savedDraft = (() => {
    try {
      const raw = sessionStorage.getItem(FINISH_DRAFT_KEY);
      return raw ? (JSON.parse(raw) as { token?: string; fullName?: string; acceptTerms?: boolean }) : null;
    } catch {
      return null;
    }
  })();

  const [fullName, setFullName] = useState(
    savedDraft?.token === token && savedDraft.fullName !== undefined
      ? savedDraft.fullName
      : initialName
  );
  const [acceptTerms, setAcceptTerms] = useState(
    savedDraft?.token === token ? Boolean(savedDraft.acceptTerms) : false
  );
  const [termsError, setTermsError] = useState<string | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  useEffect(() => {
    if (isAuthenticated && user) {
      navigate(user.role === "administrator" ? "/admin" : "/profile", { replace: true });
    }
  }, [isAuthenticated, user, navigate]);

  useEffect(() => {
    if (!token) return;
    try {
      sessionStorage.setItem(
        FINISH_DRAFT_KEY,
        JSON.stringify({ token, fullName, acceptTerms })
      );
    } catch {
      // Ignore storage errors
    }
  }, [token, fullName, acceptTerms]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (isSubmitting) return;

    setTermsError(null);
    setApiError(null);

    if (!token) {
      setApiError("Your registration session has expired. Please sign in again.");
      return;
    }

    if (!acceptTerms) {
      setTermsError("You must agree to the Terms of Service to create your account.");
      return;
    }

    setIsSubmitting(true);
    try {
      const createdUser = await completeOAuthRegistration(
        token,
        fullName.trim() || undefined,
        true
      );
      try {
        sessionStorage.removeItem(FINISH_DRAFT_KEY);
      } catch {
        // Ignore
      }
      navigate(createdUser.role === "administrator" ? "/admin" : "/profile", { replace: true });
    } catch (err) {
      if (err instanceof ApiError) {
        setApiError(err.message);
      } else {
        setApiError("Unable to complete registration right now. Please try again.");
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  const providerLabel =
    provider === "apple" ? "Apple" : provider === "google" ? "Google" : "your provider";

  return (
    <div className="signin-canvas">
      <div className="signin-backdrop" aria-hidden="true">
        <img
          src="/images/campus-library-students.jpg"
          alt=""
          className="signin-backdrop-img"
        />
        <div className="signin-backdrop-overlay" />
      </div>

      <div className="signin-shell signin-shell-login">
        <header className="signin-mobile-header">
          <div className="signin-mobile-photo">
            <ScholarPalCampusPhoto align="left" />
          </div>
          <div className="signin-mobile-brand-bar">
            <img
              src="/images/ScholarPal_Logo-02.svg"
              alt="ScholarPal"
              className="signin-brand-logo"
            />
          </div>
        </header>

        <aside className="signin-art-panel">
          <ScholarPalCampusPhoto align="left" />
        </aside>

        <main className="signin-form-panel">
          <div className="signin-form-container">
            <Link to="/login" className="signin-back-link">
              <ArrowLeft size={14} aria-hidden="true" />
              <span>Back to sign in</span>
            </Link>

            <img
              src="/images/ScholarPal_Logo-02.svg"
              alt="ScholarPal"
              className="signin-brand-logo"
            />
            <h1 className="signin-heading">Finish creating your account</h1>
            <p className="signin-supporting-text">
              Continuing with {providerLabel}
              {email ? (
                <>
                  {" "}
                  as <strong>{email}</strong>
                </>
              ) : null}
              . Confirm your details and accept the Terms to open your student workspace.
            </p>

            {apiError && (
              <div className="signin-error-banner" role="alert" aria-live="assertive">
                <AlertCircle size={17} className="signin-error-icon" aria-hidden="true" />
                <span>{apiError}</span>
              </div>
            )}

            <form onSubmit={handleSubmit} noValidate className="signin-form">
              <div className="signin-field">
                <label htmlFor="finish-full-name" className="signin-label">
                  Full name
                </label>
                <input
                  id="finish-full-name"
                  name="fullName"
                  type="text"
                  autoComplete="name"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Enter your full name"
                  className="signin-input"
                  disabled={isSubmitting}
                />
              </div>

              <TermsAcceptanceBlock
                checkboxId="finish-accept-terms"
                checked={acceptTerms}
                onChange={(checked) => {
                  setAcceptTerms(checked);
                  if (termsError) setTermsError(null);
                }}
                error={termsError}
                disabled={isSubmitting}
              />

              <button type="submit" className="signin-submit-btn" disabled={isSubmitting}>
                {isSubmitting ? "Creating account…" : "Create student account"}
              </button>
            </form>

            <p className="signin-register-row">
              Changed your mind?{" "}
              <Link to="/login" className="signin-register-link">
                Cancel and return to sign in
              </Link>
            </p>

            <footer className="signin-auth-footer">
              <Link to="/terms" className="signin-legal-link">
                Terms of Service
              </Link>
              <span aria-hidden="true">·</span>
              <Link to="/privacy" className="signin-legal-link">
                Privacy Policy
              </Link>
            </footer>
          </div>
        </main>
      </div>
    </div>
  );
};
