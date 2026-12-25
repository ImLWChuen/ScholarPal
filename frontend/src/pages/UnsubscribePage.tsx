import React, { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { AlertCircle, CheckCircle2, MailX } from "lucide-react";
import { ApiError } from "../api/client";
import { unsubscribeEmailByToken } from "../api/notifications";
import { Badge, Button, Card } from "../components/ui";
import { useAuth } from "../features/auth/AuthContext";

export const UnsubscribePage: React.FC = () => {
  const [searchParams] = useSearchParams();
  const { isAuthenticated, user } = useAuth();
  const token = searchParams.get("token") || "";

  const [status, setStatus] = useState<"loading" | "success" | "error">(
    token ? "loading" : "error"
  );
  const [message, setMessage] = useState<string>(
    token
      ? "Updating your email notification preferences…"
      : "This unsubscribe link is missing its verification token."
  );
  const [category, setCategory] = useState<string | null>(null);
  const requestedTokenRef = useRef<string | null>(null);

  useEffect(() => {
    if (!token || requestedTokenRef.current === token) return;
    requestedTokenRef.current = token;
    setStatus("loading");
    unsubscribeEmailByToken(token)
      .then((res) => {
        setStatus("success");
        setCategory(res.category);
        setMessage(res.message);
      })
      .catch((err) => {
        setStatus("error");
        setMessage(
          err instanceof ApiError
            ? err.message
            : "This unsubscribe link is invalid or has expired."
        );
      });
  }, [token]);

  const manageDestination = isAuthenticated
    ? user?.role === "administrator"
      ? "/admin"
      : "/profile"
    : "/login";

  return (
    <div
      style={{
        minHeight: "100vh",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: "2rem 1rem",
        background: "#f8f6f1",
      }}
    >
      <div style={{ width: "100%", maxWidth: 500 }}>
        <div style={{ textAlign: "center", marginBottom: "1.25rem" }}>
          <img src="/logo-long.svg" alt="ScholarPal" style={{ height: 34 }} />
        </div>

        <Card>
          <div style={{ display: "flex", alignItems: "center", gap: "0.6rem", marginBottom: "0.75rem" }}>
            {status === "success" ? (
              <CheckCircle2 size={22} color="#15803d" aria-hidden="true" />
            ) : status === "error" ? (
              <AlertCircle size={22} color="#dc2626" aria-hidden="true" />
            ) : (
              <MailX size={22} color="#b45309" aria-hidden="true" />
            )}
            <h1 style={{ margin: 0, fontSize: "1.2rem" }}>
              {status === "success"
                ? "Email preferences updated"
                : status === "error"
                  ? "Unable to unsubscribe"
                  : "Updating email preferences…"}
            </h1>
          </div>

          <p className="text-muted" style={{ margin: "0 0 0.85rem", lineHeight: 1.55 }}>
            {message}
          </p>

          {status === "success" && (
            <div style={{ marginBottom: "1rem", display: "flex", flexWrap: "wrap", gap: "0.45rem" }}>
              {category && <Badge variant="neutral">Category: {category.replace(/_/g, " ")}</Badge>}
              <Badge variant="info">Account security alerts remain enabled</Badge>
            </div>
          )}

          <div style={{ display: "flex", gap: "0.65rem", flexWrap: "wrap" }}>
            <Link to={manageDestination} style={{ textDecoration: "none" }}>
              <Button type="button" variant="primary" size="sm">
                {isAuthenticated ? "Manage Email Preferences" : "Sign in to Manage Preferences"}
              </Button>
            </Link>
            <Link to="/" style={{ textDecoration: "none" }}>
              <Button type="button" variant="outline" size="sm">
                Back to ScholarPal
              </Button>
            </Link>
          </div>
        </Card>
      </div>
    </div>
  );
};
