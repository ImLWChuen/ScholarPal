import React, { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { AlertCircle } from "lucide-react";
import { ApiError } from "../api/client";
import { OAuthProviderButtons } from "../components/OAuthProviderButtons";
import { ScholarPalCampusPhoto } from "../components/ScholarPalCampusPhoto";
import { PostRegistrationLoginError, useAuth } from "../features/auth/AuthContext";

const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export const RegisterPage: React.FC = () => {
  const { register, isAuthenticated, user } = useAuth();
  const navigate = useNavigate();

  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [fieldErrors, setFieldErrors] = useState<{
    fullName?: string;
    email?: string;
    password?: string;
    confirmPassword?: string;
  }>({});
  const [apiError, setApiError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  useEffect(() => {
    if (isAuthenticated && user) {
      navigate(user.role === "administrator" ? "/admin" : "/dashboard", { replace: true });
    }
  }, [isAuthenticated, user, navigate]);

  const validate = (): boolean => {
    const errors: typeof fieldErrors = {};
    const trimmedName = fullName.trim();
    const trimmedEmail = email.trim();

    if (!trimmedName) {
      errors.fullName = "Enter your full name.";
    } else if (trimmedName.length > 255) {
      errors.fullName = "Full name must be 255 characters or fewer.";
    }

    if (!trimmedEmail) {
      errors.email = "Enter your email address.";
    } else if (trimmedEmail.length > 255) {
      errors.email = "Email address must be 255 characters or fewer.";
    } else if (!EMAIL_REGEX.test(trimmedEmail)) {
      errors.email = "Enter a valid email address.";
    }

    if (!password) {
      errors.password = "Enter a password.";
    } else if (password.length < 6) {
      errors.password = "Password must be at least 6 characters.";
    }

    if (confirmPassword !== password) {
      errors.confirmPassword = "Passwords do not match.";
    }

    setFieldErrors(errors);
    return Object.keys(errors).length === 0;
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (isSubmitting) return;

    setApiError(null);
    if (!validate()) return;

    setIsSubmitting(true);
    try {
      await register(email.trim(), password, fullName.trim());
      navigate("/profile", { replace: true });
    } catch (err) {
      if (err instanceof PostRegistrationLoginError) {
        setApiError(err.message);
      } else if (err instanceof ApiError) {
        setApiError(err.message);
      } else {
        setApiError("Unable to create account right now. Please try again.");
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div className="signin-canvas">
      <div className="signin-shell">
        <header className="signin-mobile-header">
          <ScholarPalCampusPhoto />
        </header>

        <aside className="signin-art-panel">
          <ScholarPalCampusPhoto />
        </aside>

        <main className="signin-form-panel">
          <div className="signin-form-container">
            <h1 className="signin-heading">Create student account</h1>

            {apiError && (
              <div className="signin-error-banner" role="alert" aria-live="assertive">
                <AlertCircle size={17} className="signin-error-icon" aria-hidden="true" />
                <span>{apiError}</span>
              </div>
            )}

            <OAuthProviderButtons nextPath="/profile" disabled={isSubmitting} />

            <form onSubmit={handleSubmit} noValidate className="signin-form">
              <div className="signin-field">
                <label htmlFor="register-full-name" className="signin-label">
                  Full name
                </label>
                <input
                  id="register-full-name"
                  name="fullName"
                  type="text"
                  autoComplete="name"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Enter your full name"
                  className={`signin-input ${fieldErrors.fullName ? "has-error" : ""}`}
                  aria-invalid={Boolean(fieldErrors.fullName)}
                  disabled={isSubmitting}
                  required
                />
                {fieldErrors.fullName && (
                  <span className="signin-field-error" role="alert">
                    {fieldErrors.fullName}
                  </span>
                )}
              </div>

              <div className="signin-field">
                <label htmlFor="register-email" className="signin-label">
                  Email
                </label>
                <input
                  id="register-email"
                  name="email"
                  type="email"
                  autoComplete="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="Enter your email"
                  className={`signin-input ${fieldErrors.email ? "has-error" : ""}`}
                  aria-invalid={Boolean(fieldErrors.email)}
                  disabled={isSubmitting}
                  required
                />
                {fieldErrors.email && (
                  <span className="signin-field-error" role="alert">
                    {fieldErrors.email}
                  </span>
                )}
              </div>

              <div className="signin-field">
                <label htmlFor="register-password" className="signin-label">
                  Password
                </label>
                <input
                  id="register-password"
                  name="password"
                  type="password"
                  autoComplete="new-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="At least 6 characters"
                  className={`signin-input ${fieldErrors.password ? "has-error" : ""}`}
                  aria-invalid={Boolean(fieldErrors.password)}
                  disabled={isSubmitting}
                  required
                />
                {fieldErrors.password && (
                  <span className="signin-field-error" role="alert">
                    {fieldErrors.password}
                  </span>
                )}
              </div>

              <div className="signin-field">
                <label htmlFor="register-confirm-password" className="signin-label">
                  Confirm password
                </label>
                <input
                  id="register-confirm-password"
                  name="confirmPassword"
                  type="password"
                  autoComplete="new-password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  placeholder="Re-enter your password"
                  className={`signin-input ${fieldErrors.confirmPassword ? "has-error" : ""}`}
                  aria-invalid={Boolean(fieldErrors.confirmPassword)}
                  disabled={isSubmitting}
                  required
                />
                {fieldErrors.confirmPassword && (
                  <span className="signin-field-error" role="alert">
                    {fieldErrors.confirmPassword}
                  </span>
                )}
              </div>

              <button
                type="submit"
                className="signin-submit-btn"
                disabled={isSubmitting}
              >
                {isSubmitting ? "Creating account…" : "Create a student account"}
              </button>
            </form>

            <p className="signin-register-row">
              Already have an account?{" "}
              <Link to="/login" className="signin-register-link">
                Sign in
              </Link>
            </p>
          </div>
        </main>
      </div>
    </div>
  );
};
