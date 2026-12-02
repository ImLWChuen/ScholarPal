import React, { useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { AlertCircle, Eye, EyeOff, RotateCcw, ShieldCheck } from "lucide-react";
import { getOAuthLoginUrl } from "../api/auth";
import { ApiError } from "../api/client";
import { OAuthProviderButtons } from "../components/OAuthProviderButtons";
import { ScholarPalCampusPhoto } from "../components/ScholarPalCampusPhoto";
import { useAuth } from "../features/auth/AuthContext";

const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

interface FromLocation {
  pathname?: string;
  search?: string;
  hash?: string;
}

function getPostLoginDestination(
  role: "student" | "administrator",
  fromLocation?: FromLocation
): string {
  if (role === "administrator") {
    return "/admin";
  }
  const pathname = fromLocation?.pathname;
  if (
    pathname &&
    pathname !== "/login" &&
    pathname !== "/register" &&
    pathname !== "/admin"
  ) {
    return `${pathname}${fromLocation.search || ""}${fromLocation.hash || ""}`;
  }
  return "/dashboard";
}

export const LoginPage: React.FC = () => {
  const { login, completeOAuthLink, isAuthenticated, user } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const fromLocation = (location.state as { from?: FromLocation } | null)?.from;
  const requestedFrom = fromLocation?.pathname
    ? `${fromLocation.pathname}${fromLocation.search || ""}${fromLocation.hash || ""}`
    : undefined;

  const oauthErrorParam = searchParams.get("oauth_error");
  const oauthProviderParam = searchParams.get("oauth_provider") as "google" | "apple" | null;
  const oauthLinkToken = searchParams.get("oauth_link");
  const oauthLinkEmail = searchParams.get("email");
  const oauthLinkProvider = searchParams.get("provider");

  const [email, setEmail] = useState(oauthLinkEmail || "");
  const [password, setPassword] = useState("");
  const [linkPassword, setLinkPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [fieldErrors, setFieldErrors] = useState<{ email?: string; password?: string }>({});
  const [apiError, setApiError] = useState<string | null>(oauthErrorParam);
  const [isSubmitting, setIsSubmitting] = useState(false);

  useEffect(() => {
    if (oauthErrorParam) {
      setApiError(oauthErrorParam);
    }
  }, [oauthErrorParam]);

  useEffect(() => {
    if (isAuthenticated && user) {
      navigate(getPostLoginDestination(user.role, fromLocation), { replace: true });
    }
  }, [isAuthenticated, user, navigate, fromLocation]);

  const validate = (): boolean => {
    const errors: { email?: string; password?: string } = {};
    const trimmedEmail = email.trim();

    if (!trimmedEmail) {
      errors.email = "Enter your email address.";
    } else if (trimmedEmail.length > 255) {
      errors.email = "Email address must be 255 characters or fewer.";
    } else if (!EMAIL_REGEX.test(trimmedEmail)) {
      errors.email = "Enter a valid email address.";
    }

    if (!password) {
      errors.password = "Enter your password.";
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
      const authenticatedUser = await login(email.trim(), password);
      navigate(getPostLoginDestination(authenticatedUser.role, fromLocation), {
        replace: true,
      });
    } catch (err) {
      if (err instanceof ApiError) {
        setApiError(err.message);
      } else {
        setApiError("Unable to sign in right now. Please try again.");
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleLinkSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (isSubmitting || !oauthLinkToken) return;

    setApiError(null);
    if (!linkPassword) {
      setApiError("Enter your existing ScholarPal password to verify ownership.");
      return;
    }

    setIsSubmitting(true);
    try {
      const authenticatedUser = await completeOAuthLink(oauthLinkToken, linkPassword);
      navigate(getPostLoginDestination(authenticatedUser.role, fromLocation), {
        replace: true,
      });
    } catch (err) {
      if (err instanceof ApiError) {
        setApiError(err.message);
      } else {
        setApiError("Unable to verify account ownership. Please try again.");
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleRetryOAuth = () => {
    if (oauthProviderParam === "google" || oauthProviderParam === "apple") {
      window.location.assign(getOAuthLoginUrl(oauthProviderParam, requestedFrom));
      return;
    }
    setApiError(null);
    setSearchParams({});
  };

  const providerLabel =
    oauthLinkProvider === "apple"
      ? "Apple"
      : oauthLinkProvider === "google"
        ? "Google"
        : "your provider";

  return (
    <div className="signin-canvas">
      <div className="signin-shell">
        {/* Compact mobile photo header */}
        <header className="signin-mobile-header">
          <ScholarPalCampusPhoto />
        </header>

        {/* Left inset campus library photograph */}
        <aside className="signin-art-panel">
          <ScholarPalCampusPhoto />
        </aside>

        {/* Right sign-in form panel */}
        <main className="signin-form-panel">
          <div className="signin-form-container">
            {oauthLinkToken ? (
              <>
                <h1 className="signin-heading">Verify account ownership</h1>
                <div className="signin-link-notice">
                  <ShieldCheck size={18} aria-hidden="true" />
                  <span>
                    An account already exists for <strong>{oauthLinkEmail}</strong>. Enter your
                    ScholarPal password to link {providerLabel} sign-in.
                  </span>
                </div>

                {apiError && (
                  <div className="signin-error-banner" role="alert" aria-live="assertive">
                    <AlertCircle size={17} className="signin-error-icon" aria-hidden="true" />
                    <span>{apiError}</span>
                  </div>
                )}

                <form onSubmit={handleLinkSubmit} noValidate className="signin-form">
                  <div className="signin-field">
                    <label htmlFor="link-password" className="signin-label">
                      ScholarPal password
                    </label>
                    <input
                      id="link-password"
                      name="password"
                      type="password"
                      autoComplete="current-password"
                      value={linkPassword}
                      onChange={(e) => setLinkPassword(e.target.value)}
                      placeholder="Enter your existing password"
                      className="signin-input"
                      disabled={isSubmitting}
                      required
                    />
                  </div>

                  <button
                    type="submit"
                    className="signin-submit-btn"
                    disabled={isSubmitting}
                  >
                    {isSubmitting ? "Verifying…" : `Verify & link ${providerLabel}`}
                  </button>
                </form>

                <p className="signin-register-row">
                  <button
                    type="button"
                    className="signin-text-btn"
                    onClick={() => {
                      setApiError(null);
                      setSearchParams({});
                    }}
                  >
                    Back to sign in
                  </button>
                </p>
              </>
            ) : (
              <>
                <h1 className="signin-heading">Sign in</h1>

                {apiError && (
                  <div className="signin-error-banner" role="alert" aria-live="assertive">
                    <AlertCircle size={17} className="signin-error-icon" aria-hidden="true" />
                    <div className="signin-error-content">
                      <span>{apiError}</span>
                      {oauthErrorParam && (
                        <button
                          type="button"
                          className="signin-retry-btn"
                          onClick={handleRetryOAuth}
                        >
                          <RotateCcw size={13} aria-hidden="true" />
                          <span>Try again</span>
                        </button>
                      )}
                    </div>
                  </div>
                )}

                <OAuthProviderButtons nextPath={requestedFrom} disabled={isSubmitting} />

                <form onSubmit={handleSubmit} noValidate className="signin-form">
                  <div className="signin-field">
                    <label htmlFor="signin-email" className="signin-label">
                      Email
                    </label>
                    <input
                      id="signin-email"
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
                      className={`signin-input ${fieldErrors.email ? "has-error" : ""}`}
                      aria-invalid={Boolean(fieldErrors.email)}
                      aria-describedby={fieldErrors.email ? "signin-email-error" : undefined}
                      disabled={isSubmitting}
                      required
                    />
                    {fieldErrors.email && (
                      <span id="signin-email-error" className="signin-field-error" role="alert">
                        {fieldErrors.email}
                      </span>
                    )}
                  </div>

                  <div className="signin-field">
                    <label htmlFor="signin-password" className="signin-label">
                      Password
                    </label>
                    <div className="signin-password-wrap">
                      <input
                        id="signin-password"
                        name="password"
                        type={showPassword ? "text" : "password"}
                        autoComplete="current-password"
                        value={password}
                        onChange={(e) => {
                          setPassword(e.target.value);
                          if (fieldErrors.password) {
                            setFieldErrors((prev) => ({ ...prev, password: undefined }));
                          }
                        }}
                        placeholder="Enter your password"
                        className={`signin-input signin-password-input ${
                          fieldErrors.password ? "has-error" : ""
                        }`}
                        aria-invalid={Boolean(fieldErrors.password)}
                        aria-describedby={fieldErrors.password ? "signin-password-error" : undefined}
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
                      <span id="signin-password-error" className="signin-field-error" role="alert">
                        {fieldErrors.password}
                      </span>
                    )}
                  </div>

                  <button
                    type="submit"
                    className="signin-submit-btn"
                    disabled={isSubmitting}
                  >
                    {isSubmitting ? "Signing in…" : "Sign in"}
                  </button>
                </form>

                <p className="signin-register-row">
                  Don’t have an account?{" "}
                  <Link to="/register" className="signin-register-link">
                    Create a student account
                  </Link>
                </p>
              </>
            )}
          </div>
        </main>
      </div>
    </div>
  );
};
