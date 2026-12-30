import React, { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { AlertCircle, Eye, EyeOff, Lock, Mail, User } from "lucide-react";
import { ApiError } from "../api/client";
import { OAuthProviderButtons } from "../components/OAuthProviderButtons";
import { REGISTER_CAMPUS_PHOTOS } from "../components/campusPhotos";
import { ScholarPalCampusPhoto } from "../components/ScholarPalCampusPhoto";
import { TermsAcceptanceBlock } from "../components/TermsAcceptanceBlock";
import { PostRegistrationLoginError, useAuth } from "../features/auth/AuthContext";

const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const REGISTER_DRAFT_KEY = "scholarpal_register_draft";

export const RegisterPage: React.FC = () => {
  const { register, isAuthenticated, user } = useAuth();
  const navigate = useNavigate();

  const savedDraft = (() => {
    try {
      const raw = sessionStorage.getItem(REGISTER_DRAFT_KEY);
      return raw
        ? (JSON.parse(raw) as {
            fullName?: string;
            email?: string;
            acceptTerms?: boolean;
            acceptPrivacy?: boolean;
          })
        : null;
    } catch {
      return null;
    }
  })();

  const [fullName, setFullName] = useState(savedDraft?.fullName || "");
  const [email, setEmail] = useState(savedDraft?.email || "");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [acceptTerms, setAcceptTerms] = useState(Boolean(savedDraft?.acceptTerms));
  const [acceptPrivacy, setAcceptPrivacy] = useState(Boolean(savedDraft?.acceptPrivacy));
  const [fieldErrors, setFieldErrors] = useState<{
    fullName?: string;
    email?: string;
    password?: string;
    confirmPassword?: string;
    acceptTerms?: string;
    acceptPrivacy?: string;
  }>({});
  const [apiError, setApiError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  useEffect(() => {
    if (isAuthenticated && user) {
      navigate(user.role === "administrator" ? "/admin" : "/dashboard", { replace: true });
    }
  }, [isAuthenticated, user, navigate]);

  useEffect(() => {
    try {
      sessionStorage.setItem(
        REGISTER_DRAFT_KEY,
        JSON.stringify({ fullName, email, acceptTerms, acceptPrivacy })
      );
    } catch {
      // Ignore storage errors
    }
  }, [fullName, email, acceptTerms, acceptPrivacy]);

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

    if (!acceptTerms) {
      errors.acceptTerms = "You must agree to the Terms of Service to create an account.";
    }

    if (!acceptPrivacy) {
      errors.acceptPrivacy = "Please confirm you have read the Privacy Policy.";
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
      await register(email.trim(), password, fullName.trim(), true);
      try {
        sessionStorage.removeItem(REGISTER_DRAFT_KEY);
      } catch {
        // Ignore
      }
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
    <div className="signin-canvas signin-canvas-register">
      <div className="signin-shell signin-shell-register">
        {/* Compact mobile brand header */}
        <header className="signin-mobile-header">
          <div className="signin-mobile-photo">
            <ScholarPalCampusPhoto
              align="right"
              objectPosition="46% 22%"
              slides={REGISTER_CAMPUS_PHOTOS}
              showControls={false}
            />
          </div>
          <div className="signin-mobile-brand-bar">
            <img
              src="/logo-long.svg"
              alt="ScholarPal"
              className="signin-brand-logo"
            />
          </div>
        </header>

        {/* Right inset photograph on desktop (mirrored via grid-template-areas) */}
        <aside className="signin-art-panel">
          <ScholarPalCampusPhoto align="right" slides={REGISTER_CAMPUS_PHOTOS} />
        </aside>

        {/* Left registration form panel on desktop */}
        <main className="signin-form-panel">
          <div className="signin-form-container">
            <h1 className="signin-heading">Create your new account</h1>

            {apiError && (
              <div className="signin-error-banner" role="alert" aria-live="assertive">
                <AlertCircle size={17} className="signin-error-icon" aria-hidden="true" />
                <span>{apiError}</span>
              </div>
            )}

            <form onSubmit={handleSubmit} noValidate className="signin-form">
              <div className="signin-field">
                <label htmlFor="register-full-name" className="signin-label">
                  Full name
                </label>
                <div className="signin-input-wrap">
                  <User size={17} className="signin-input-icon" aria-hidden="true" />
                  <input
                    id="register-full-name"
                    name="fullName"
                    type="text"
                    autoComplete="name"
                    value={fullName}
                    onChange={(e) => {
                      setFullName(e.target.value);
                      if (fieldErrors.fullName) {
                        setFieldErrors((prev) => ({ ...prev, fullName: undefined }));
                      }
                    }}
                    placeholder="Enter your full name"
                    className={`signin-input signin-input-with-icon ${fieldErrors.fullName ? "has-error" : ""
                      }`}
                    aria-invalid={Boolean(fieldErrors.fullName)}
                    aria-describedby={fieldErrors.fullName ? "register-full-name-error" : undefined}
                    disabled={isSubmitting}
                    required
                  />
                </div>
                {fieldErrors.fullName && (
                  <span id="register-full-name-error" className="signin-field-error" role="alert">
                    {fieldErrors.fullName}
                  </span>
                )}
              </div>

              <div className="signin-field">
                <label htmlFor="register-email" className="signin-label">
                  Email
                </label>
                <div className="signin-input-wrap">
                  <Mail size={17} className="signin-input-icon" aria-hidden="true" />
                  <input
                    id="register-email"
                    name="email"
                    type="email"
                    autoComplete="email"
                    value={email}
                    onChange={(e) => {
                      setEmail(e.target.value);
                      if (fieldErrors.email) {
                        setFieldErrors((prev) => ({ ...prev, email: undefined }));
                      }
                    }}
                    placeholder="Enter your email"
                    className={`signin-input signin-input-with-icon ${fieldErrors.email ? "has-error" : ""
                      }`}
                    aria-invalid={Boolean(fieldErrors.email)}
                    aria-describedby={fieldErrors.email ? "register-email-error" : undefined}
                    disabled={isSubmitting}
                    required
                  />
                </div>
                {fieldErrors.email && (
                  <span id="register-email-error" className="signin-field-error" role="alert">
                    {fieldErrors.email}
                  </span>
                )}
              </div>

              <div className="signin-field">
                <div className="signin-label-row">
                  <label htmlFor="register-password" className="signin-label">
                    Password
                  </label>
                  <span className="signin-password-hint">At least 6 characters</span>
                </div>
                <div className="signin-password-wrap">
                  <Lock size={17} className="signin-input-icon" aria-hidden="true" />
                  <input
                    id="register-password"
                    name="password"
                    type={showPassword ? "text" : "password"}
                    autoComplete="new-password"
                    value={password}
                    onChange={(e) => {
                      setPassword(e.target.value);
                      if (fieldErrors.password) {
                        setFieldErrors((prev) => ({ ...prev, password: undefined }));
                      }
                    }}
                    placeholder="Enter a password"
                    className={`signin-input signin-input-with-icon signin-password-input ${fieldErrors.password ? "has-error" : ""
                      }`}
                    aria-invalid={Boolean(fieldErrors.password)}
                    aria-describedby={fieldErrors.password ? "register-password-error" : undefined}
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
                {fieldErrors.password && (
                  <span id="register-password-error" className="signin-field-error" role="alert">
                    {fieldErrors.password}
                  </span>
                )}
              </div>

              <div className="signin-field">
                <label htmlFor="register-confirm-password" className="signin-label">
                  Confirm password
                </label>
                <div className="signin-input-wrap">
                  <Lock size={17} className="signin-input-icon" aria-hidden="true" />
                  <input
                    id="register-confirm-password"
                    name="confirmPassword"
                    type={showPassword ? "text" : "password"}
                    autoComplete="new-password"
                    value={confirmPassword}
                    onChange={(e) => {
                      setConfirmPassword(e.target.value);
                      if (fieldErrors.confirmPassword) {
                        setFieldErrors((prev) => ({ ...prev, confirmPassword: undefined }));
                      }
                    }}
                    placeholder="Re-enter your password"
                    className={`signin-input signin-input-with-icon ${fieldErrors.confirmPassword ? "has-error" : ""
                      }`}
                    aria-invalid={Boolean(fieldErrors.confirmPassword)}
                    aria-describedby={
                      fieldErrors.confirmPassword ? "register-confirm-password-error" : undefined
                    }
                    disabled={isSubmitting}
                    required
                  />
                </div>
                {fieldErrors.confirmPassword && (
                  <span
                    id="register-confirm-password-error"
                    className="signin-field-error"
                    role="alert"
                  >
                    {fieldErrors.confirmPassword}
                  </span>
                )}
              </div>

              <TermsAcceptanceBlock
                checkboxId="register-accept-terms"
                checked={acceptTerms}
                onChange={(checked) => {
                  setAcceptTerms(checked);
                  if (fieldErrors.acceptTerms) {
                    setFieldErrors((prev) => ({ ...prev, acceptTerms: undefined }));
                  }
                }}
                error={fieldErrors.acceptTerms}
                privacyChecked={acceptPrivacy}
                onPrivacyChange={(checked) => {
                  setAcceptPrivacy(checked);
                  if (fieldErrors.acceptPrivacy) {
                    setFieldErrors((prev) => ({ ...prev, acceptPrivacy: undefined }));
                  }
                }}
                privacyError={fieldErrors.acceptPrivacy}
                disabled={isSubmitting}
              />

              <button type="submit" className="signin-submit-btn" disabled={isSubmitting}>
                {isSubmitting ? "Creating account…" : "Create account"}
              </button>
            </form>

            <div className="oauth-divider" role="separator" aria-label="or">
              <span className="oauth-divider-line" />
              <span className="oauth-divider-text">or</span>
              <span className="oauth-divider-line" />
            </div>

            <OAuthProviderButtons
              nextPath="/profile"
              disabled={isSubmitting}
              showDivider={false}
            />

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
