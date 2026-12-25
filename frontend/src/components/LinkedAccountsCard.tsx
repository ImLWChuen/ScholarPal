import React, { useCallback, useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, Link2, ShieldCheck, X } from "lucide-react";
import { useSearchParams } from "react-router-dom";
import {
  fetchLinkedOAuthAccounts,
  LinkedOAuthAccountsResponseDto,
  startOAuthAccountLink,
} from "../api/auth";
import { ApiError } from "../api/client";
import { Badge, Button, Card } from "./ui";

const PROVIDER_LOGO_SRC: Record<"google" | "apple", string> = {
  google: "/images/oauth-google.webp",
  apple: "/images/oauth-apple.png",
};

const ProviderLogo: React.FC<{ provider: "google" | "apple"; size?: number }> = ({
  provider,
  size = 20,
}) => (
  <img
    src={PROVIDER_LOGO_SRC[provider]}
    alt=""
    aria-hidden="true"
    width={size}
    height={size}
    style={{
      width: size,
      height: size,
      objectFit: "contain",
      display: "block",
    }}
  />
);

function formatProviderName(provider: "google" | "apple"): string {
  return provider === "apple" ? "Apple" : "Google";
}

function formatLinkedDate(iso: string | null): string | null {
  if (!iso) return null;
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return null;
  return parsed.toLocaleDateString("en-MY", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

interface LinkedAccountsCardProps {
  nextPath?: string;
}

export const LinkedAccountsCard: React.FC<LinkedAccountsCardProps> = ({
  nextPath = "/profile",
}) => {
  const [searchParams, setSearchParams] = useSearchParams();
  const [data, setData] = useState<LinkedOAuthAccountsResponseDto | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [linkingProvider, setLinkingProvider] = useState<"google" | "apple" | null>(null);
  const [feedback, setFeedback] = useState<{
    kind: "success" | "error";
    message: string;
  } | null>(null);

  const loadAccounts = useCallback(async () => {
    setIsLoading(true);
    setLoadError(null);
    try {
      const res = await fetchLinkedOAuthAccounts();
      setData(res);
    } catch (err) {
      setLoadError(
        err instanceof ApiError
          ? err.message
          : "Could not load linked sign-in accounts right now."
      );
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAccounts();
  }, [loadAccounts]);

  // Surface callback banner (?oauth_linked=google|apple or ?oauth_link_error=...) and clean URL
  useEffect(() => {
    const linkedParam = searchParams.get("oauth_linked");
    const linkErrorParam = searchParams.get("oauth_link_error");
    if (!linkedParam && !linkErrorParam) return;

    if (linkedParam === "google" || linkedParam === "apple") {
      setFeedback({
        kind: "success",
        message: `Your ${formatProviderName(linkedParam)} account is now linked to ScholarPal.`,
      });
      void loadAccounts();
    } else if (linkErrorParam) {
      setFeedback({
        kind: "error",
        message: linkErrorParam,
      });
    }

    const cleaned = new URLSearchParams(searchParams);
    cleaned.delete("oauth_linked");
    cleaned.delete("oauth_link_error");
    cleaned.delete("oauth_provider");
    setSearchParams(cleaned, { replace: true });
  }, [searchParams, setSearchParams, loadAccounts]);

  // Reset redirecting spinner if browser restores this page from bfcache (Back button)
  useEffect(() => {
    const handlePageShow = (event: PageTransitionEvent) => {
      if (event.persisted) {
        setLinkingProvider(null);
      }
    };
    window.addEventListener("pageshow", handlePageShow);
    return () => {
      window.removeEventListener("pageshow", handlePageShow);
    };
  }, []);

  const handleLinkProvider = async (provider: "google" | "apple") => {
    if (linkingProvider) return;
    setFeedback(null);
    setLinkingProvider(provider);
    try {
      const res = await startOAuthAccountLink(provider, nextPath);
      window.location.assign(res.authorize_url);
    } catch (err) {
      setLinkingProvider(null);
      setFeedback({
        kind: "error",
        message:
          err instanceof ApiError
            ? err.message
            : `Could not start ${formatProviderName(provider)} account linking. Please try again.`,
      });
    }
  };

  const googleAccount = data?.accounts.find((a) => a.provider === "google");
  const appleAccount = data?.accounts.find((a) => a.provider === "apple");
  const googleLinked = Boolean(googleAccount?.linked);
  const appleLinked = Boolean(appleAccount?.linked);

  const summaryBadge = (() => {
    if (isLoading) return null;
    if (googleLinked && appleLinked) {
      return (
        <Badge variant="success">
          <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
            <ProviderLogo provider="google" size={13} />
            <ProviderLogo provider="apple" size={13} />
            <span>Google &amp; Apple linked</span>
          </span>
        </Badge>
      );
    }
    if (googleLinked) {
      return (
        <Badge variant="success">
          <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
            <ProviderLogo provider="google" size={13} />
            <span>Google linked</span>
          </span>
        </Badge>
      );
    }
    if (appleLinked) {
      return (
        <Badge variant="success">
          <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
            <ProviderLogo provider="apple" size={13} />
            <span>Apple linked</span>
          </span>
        </Badge>
      );
    }
    return <Badge variant="neutral">Not linked yet</Badge>;
  })();

  const providers: Array<{
    key: "google" | "apple";
    label: string;
    account: LinkedOAuthAccountsResponseDto["accounts"][number] | undefined;
    available: boolean;
  }> = [
    {
      key: "google",
      label: "Google",
      account: googleAccount,
      available: data ? data.providers_available.google : false,
    },
    {
      key: "apple",
      label: "Apple",
      account: appleAccount,
      available: data ? data.providers_available.apple : false,
    },
  ];

  return (
    <Card
      className="sp-linked-accounts-card"
      style={{ marginTop: "1rem" }}
      aria-label="Connected sign-in accounts"
    >
      <div
        style={{
          display: "flex",
          alignItems: "flex-start",
          justifyContent: "space-between",
          gap: "0.75rem",
          flexWrap: "wrap",
          marginBottom: "0.85rem",
        }}
      >
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
            <Link2 size={16} aria-hidden="true" />
            <h3 className="card-title" style={{ margin: 0, fontSize: "1rem" }}>
              Connected Sign-In Accounts
            </h3>
            {summaryBadge}
          </div>
          <p className="text-muted" style={{ margin: "0.25rem 0 0", fontSize: "0.86rem" }}>
            View whether your ScholarPal account is linked to Google or Apple, and connect another
            provider for faster sign-in.
          </p>
        </div>
        {data && (
          <Badge variant="neutral">
            <ShieldCheck
              size={12}
              style={{ verticalAlign: "-2px", marginRight: 4 }}
              aria-hidden="true"
            />
            {data.has_password ? "Email password enabled" : "OAuth-only sign-in"}
          </Badge>
        )}
      </div>

      {feedback && (
        <div
          role={feedback.kind === "error" ? "alert" : "status"}
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "0.6rem",
            padding: "0.65rem 0.85rem",
            marginBottom: "0.85rem",
            borderRadius: 10,
            fontSize: "0.86rem",
            background: feedback.kind === "success" ? "#ecfdf5" : "#fef2f2",
            border: `1px solid ${feedback.kind === "success" ? "#a7f3d0" : "#fecaca"}`,
            color: feedback.kind === "success" ? "#065f46" : "#991b1b",
          }}
        >
          <span style={{ display: "inline-flex", alignItems: "center", gap: "0.45rem" }}>
            {feedback.kind === "success" ? (
              <CheckCircle2 size={15} aria-hidden="true" />
            ) : (
              <AlertCircle size={15} aria-hidden="true" />
            )}
            <span>{feedback.message}</span>
          </span>
          <button
            type="button"
            onClick={() => setFeedback(null)}
            aria-label="Dismiss notification"
            style={{
              background: "transparent",
              border: "none",
              color: "inherit",
              cursor: "pointer",
              padding: 2,
              display: "inline-flex",
            }}
          >
            <X size={14} aria-hidden="true" />
          </button>
        </div>
      )}

      {isLoading ? (
        <p className="text-muted" style={{ margin: "0.25rem 0 0", fontSize: "0.88rem" }}>
          Checking linked sign-in providers…
        </p>
      ) : loadError ? (
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "0.75rem",
            flexWrap: "wrap",
          }}
        >
          <span style={{ fontSize: "0.86rem", color: "#991b1b" }}>{loadError}</span>
          <Button type="button" variant="outline" size="sm" onClick={() => void loadAccounts()}>
            Retry
          </Button>
        </div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: "0.65rem" }}>
          {providers.map(({ key, label, account, available }) => {
            const isLinked = Boolean(account?.linked);
            const isBusy = linkingProvider === key;
            const linkedDate = formatLinkedDate(account?.linked_at ?? null);

            return (
              <div
                key={key}
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: "0.85rem",
                  flexWrap: "wrap",
                  padding: "0.8rem 0.95rem",
                  borderRadius: 12,
                  background: isLinked ? "rgba(250, 245, 228, 0.55)" : "#faf9f6",
                  border: `1px solid ${isLinked ? "#e5d7a8" : "#ece7dc"}`,
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: "0.75rem", minWidth: 0 }}>
                  <span
                    style={{
                      width: 36,
                      height: 36,
                      borderRadius: 10,
                      display: "inline-flex",
                      alignItems: "center",
                      justifyContent: "center",
                      background: "#ffffff",
                      border: "1px solid #e7e2d8",
                      color: "#1c1917",
                      flexShrink: 0,
                      opacity: isLinked || available ? 1 : 0.55,
                    }}
                  >
                    <ProviderLogo provider={key} size={20} />
                  </span>
                  <div style={{ minWidth: 0 }}>
                    <div
                      style={{
                        display: "flex",
                        alignItems: "center",
                        gap: "0.45rem",
                        flexWrap: "wrap",
                      }}
                    >
                      <span style={{ fontWeight: 600, fontSize: "0.93rem", color: "#1c1917" }}>
                        {label}
                      </span>
                      {isLinked ? (
                        <Badge variant="success">Linked</Badge>
                      ) : (
                        <Badge variant="neutral">Not linked</Badge>
                      )}
                    </div>
                    <p
                      className="text-muted"
                      style={{
                        margin: "0.18rem 0 0",
                        fontSize: "0.83rem",
                        overflowWrap: "anywhere",
                      }}
                    >
                      {isLinked
                        ? [
                            account?.provider_email || `Connected to ${label}`,
                            linkedDate ? `Linked ${linkedDate}` : null,
                          ]
                            .filter(Boolean)
                            .join(" · ")
                        : available
                          ? `Link your ${label} account to sign in with one click.`
                          : `Sign in with ${label} is not configured on this server yet.`}
                    </p>
                  </div>
                </div>

                {isLinked ? (
                  <span
                    style={{
                      display: "inline-flex",
                      alignItems: "center",
                      gap: "0.35rem",
                      fontSize: "0.84rem",
                      fontWeight: 600,
                      color: "#15803d",
                    }}
                  >
                    <CheckCircle2 size={16} aria-hidden="true" />
                    Connected
                  </span>
                ) : (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={!available || linkingProvider !== null}
                    onClick={() => void handleLinkProvider(key)}
                    title={
                      !available
                        ? `Sign in with ${label} is not configured on this server yet`
                        : undefined
                    }
                  >
                    {isBusy ? `Redirecting to ${label}…` : `Link ${label}`}
                  </Button>
                )}
              </div>
            );
          })}
        </div>
      )}
    </Card>
  );
};
