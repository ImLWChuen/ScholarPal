import React from "react";
import { Link } from "react-router-dom";
import { Button } from "../components/ui";
import { useAuth } from "../features/auth/AuthContext";

export const NotFoundPage: React.FC = () => {
  const { isAuthenticated, user } = useAuth();
  const destination = !isAuthenticated
    ? "/"
    : user?.role === "administrator"
      ? "/admin"
      : "/dashboard";
  const label = !isAuthenticated
    ? "Return to Home"
    : user?.role === "administrator"
      ? "Return to Admin Console"
      : "Return to Dashboard";

  return (
    <div className="lg-glass-panel" style={{ maxWidth: 520, margin: "3rem auto", textAlign: "center", alignItems: "center" }}>
      <h1 className="lg-section-title" style={{ fontSize: "1.6rem" }}>404 — Page Not Found</h1>
      <p className="lg-panel-subtitle" style={{ fontSize: "0.9rem" }}>
        The page you requested could not be found or has moved.
      </p>
      <Link to={destination}>
        <Button>{label}</Button>
      </Link>
    </div>
  );
};
