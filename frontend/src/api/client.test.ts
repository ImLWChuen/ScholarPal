import { afterEach, describe, expect, it, vi } from "vitest";
import { getOAuthLoginUrl } from "./auth";
import { resolveApiBaseUrl } from "./client";

describe("resolveApiBaseUrl & getOAuthLoginUrl", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("resolves unset or empty VITE_API_URL to same-origin relative empty string", () => {
    vi.stubEnv("VITE_API_URL", "");
    expect(resolveApiBaseUrl(undefined, true)).toBe("");
    expect(resolveApiBaseUrl(undefined, false)).toBe("");
    expect(resolveApiBaseUrl("", true)).toBe("");
    expect(resolveApiBaseUrl("   ", true)).toBe("");
    expect(getOAuthLoginUrl("google", "/dashboard", undefined, true)).toBe(
      "/api/v1/auth/oauth/google/login?next=%2Fdashboard"
    );
    expect(getOAuthLoginUrl("apple", undefined, "", true)).toBe(
      "/api/v1/auth/oauth/apple/login"
    );
  });

  it("strips trailing slashes from explicit API URLs", () => {
    expect(resolveApiBaseUrl("https://api.example.com/", true)).toBe("https://api.example.com");
    expect(resolveApiBaseUrl("https://api.example.com///", false)).toBe("https://api.example.com");
    expect(getOAuthLoginUrl("google", undefined, "https://api.example.com/", true)).toBe(
      "https://api.example.com/api/v1/auth/oauth/google/login"
    );
  });

  it("allows localhost in dev builds but guards production builds against localhost leaks", () => {
    expect(resolveApiBaseUrl("http://localhost:9000/", false)).toBe("http://localhost:9000");
    expect(resolveApiBaseUrl("http://localhost:9000", true)).toBe("");
    expect(resolveApiBaseUrl("http://127.0.0.1:8000/", true)).toBe("");
  });
});
