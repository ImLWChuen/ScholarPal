import React, { useState } from "react";
import { Link } from "react-router-dom";
import { AlertCircle, CheckCircle2, Mail } from "lucide-react";
import { requestPasswordReset } from "../api/auth";
import { ApiError } from "../api/client";
import { ScholarPalCampusPhoto } from "../components/ScholarPalCampusPhoto";

const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export const ForgotPasswordPage: React.FC = () => {
  const [email, setEmail] = useState("");
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);
  const [confirmationMsg, setConfirmationMsg] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (isSubmitting) return;

    setFieldError(null);
    setApiError(null);

    const trimmedEmail = email.trim();
    if (!trimmedEmail) {
      setFieldError("Enter your email address.");
      return;
    }
    if (!EMAIL_REGEX.test(trimmedEmail)) {
      setFieldError("Enter a valid email address.");
      return;
    }

    setIsSubmitting(true);
    try {
      const res = await requestPasswordReset(trimmedEmail);
      setConfirmationMsg(
        res.message || "If an account uses this email, we’ll send a reset link."
      );
    } catch (err) {
      if (err instanceof ApiError) {
        setApiError(err.message);
      } else {
        setApiError("Unable to send reset request right now. Please try again.");
      }
    } finally {
      setIsSubmitting(false);
    }
  };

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
            <h1 className="signin-heading">Reset password</h1>
            <p className="signin-supporting-text">
              Enter the email linked to your ScholarPal account and we’ll send you a reset link.
            </p>

            {confirmationMsg && (
              <div className="signin-success-banner" role="status" aria-live="polite">
                <CheckCircle2 size={17} className="signin-error-icon" aria-hidden="true" />
                <span>{confirmationMsg}</span>
              </div>
            )}

            {apiError && (
              <div className="signin-error-banner" role="alert" aria-live="assertive">
                <AlertCircle size={17} className="signin-error-icon" aria-hidden="true" />
                <span>{apiError}</span>
              </div>
            )}

            <form onSubmit={handleSubmit} noValidate className="signin-form">
              <div className="signin-field">
                <label htmlFor="forgot-email" className="signin-label">
                  Email
                </label>
                <div className="signin-input-wrap">
                  <Mail size={17} className="signin-input-icon" aria-hidden="true" />
                  <input
                    id="forgot-email"
                    name="email"
                    type="email"
                    autoComplete="email"
                    value={email}
                    onChange={(e) => {
                      setEmail(e.target.value);
                      if (fieldError) setFieldError(null);
                    }}
                    placeholder="Enter your email"
                    className={`signin-input signin-input-with-icon ${
                      fieldError ? "has-error" : ""
                    }`}
                    aria-invalid={Boolean(fieldError)}
                    disabled={isSubmitting}
                    required
                  />
                </div>
                {fieldError && (
                  <span className="signin-field-error" role="alert">
                    {fieldError}
                  </span>
                )}
              </div>

              <button type="submit" className="signin-submit-btn" disabled={isSubmitting}>
                {isSubmitting ? "Sending link…" : "Send reset link"}
              </button>
            </form>

            <p className="signin-register-row">
              Remembered your password?{" "}
              <Link to="/login" className="signin-register-link">
                Back to sign in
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
