import React, { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { AlertCircle, CheckCircle2, Eye, EyeOff, Lock } from "lucide-react";
import { confirmPasswordReset } from "../api/auth";
import { ApiError } from "../api/client";
import { ScholarPalCampusPhoto } from "../components/ScholarPalCampusPhoto";

export const ResetPasswordPage: React.FC = () => {
  const [searchParams] = useSearchParams();
  const token = searchParams.get("token") || "";

  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (isSubmitting) return;

    setFieldError(null);
    setApiError(null);

    if (!token) {
      setApiError("This password reset link is missing a token. Request a new reset link.");
      return;
    }
    if (!newPassword || newPassword.length < 6) {
      setFieldError("Password must be at least 6 characters.");
      return;
    }
    if (confirmPassword !== newPassword) {
      setFieldError("Passwords do not match.");
      return;
    }

    setIsSubmitting(true);
    try {
      const res = await confirmPasswordReset(token, newPassword);
      setSuccessMsg(res.message || "Your password has been updated. You can now sign in.");
    } catch (err) {
      if (err instanceof ApiError) {
        setApiError(err.message);
      } else {
        setApiError("Unable to reset password right now. Please try again.");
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
            <h1 className="signin-heading">Set new password</h1>

            {successMsg && (
              <div className="signin-success-banner" role="status" aria-live="polite">
                <CheckCircle2 size={17} className="signin-error-icon" aria-hidden="true" />
                <span>{successMsg}</span>
              </div>
            )}

            {apiError && (
              <div className="signin-error-banner" role="alert" aria-live="assertive">
                <AlertCircle size={17} className="signin-error-icon" aria-hidden="true" />
                <span>{apiError}</span>
              </div>
            )}

            {!successMsg ? (
              <form onSubmit={handleSubmit} noValidate className="signin-form">
                <div className="signin-field">
                  <label htmlFor="reset-new-password" className="signin-label">
                    New password
                  </label>
                  <div className="signin-password-wrap">
                    <Lock size={17} className="signin-input-icon" aria-hidden="true" />
                    <input
                      id="reset-new-password"
                      name="newPassword"
                      type={showPassword ? "text" : "password"}
                      autoComplete="new-password"
                      value={newPassword}
                      onChange={(e) => {
                        setNewPassword(e.target.value);
                        if (fieldError) setFieldError(null);
                      }}
                      placeholder="At least 6 characters"
                      className="signin-input signin-input-with-icon signin-password-input"
                      disabled={isSubmitting}
                      required
                    />
                    <button
                      type="button"
                      className="signin-password-toggle"
                      onClick={() => setShowPassword((prev) => !prev)}
                      aria-label={showPassword ? "Hide password" : "Show password"}
                      aria-pressed={showPassword}
                      disabled={isSubmitting}
                    >
                      {showPassword ? (
                        <EyeOff size={18} aria-hidden="true" />
                      ) : (
                        <Eye size={18} aria-hidden="true" />
                      )}
                    </button>
                  </div>
                </div>

                <div className="signin-field">
                  <label htmlFor="reset-confirm-password" className="signin-label">
                    Confirm new password
                  </label>
                  <div className="signin-input-wrap">
                    <Lock size={17} className="signin-input-icon" aria-hidden="true" />
                    <input
                      id="reset-confirm-password"
                      name="confirmPassword"
                      type={showPassword ? "text" : "password"}
                      autoComplete="new-password"
                      value={confirmPassword}
                      onChange={(e) => {
                        setConfirmPassword(e.target.value);
                        if (fieldError) setFieldError(null);
                      }}
                      placeholder="Re-enter your new password"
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
                  {isSubmitting ? "Updating password…" : "Update password"}
                </button>
              </form>
            ) : (
              <Link
                to="/login"
                className="signin-submit-btn"
                style={{ display: "inline-flex", alignItems: "center", justifyContent: "center" }}
              >
                Continue to sign in
              </Link>
            )}

            <p className="signin-register-row">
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
