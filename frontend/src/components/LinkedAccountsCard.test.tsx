import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as authApi from "../api/auth";
import { LinkedAccountsCard } from "./LinkedAccountsCard";

vi.mock("../api/auth", async () => {
  const actual = await vi.importActual<typeof import("../api/auth")>("../api/auth");
  return {
    ...actual,
    fetchLinkedOAuthAccounts: vi.fn(),
    startOAuthAccountLink: vi.fn(),
  };
});

describe("LinkedAccountsCard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it("shows Google link option when Google is not linked", async () => {
    vi.mocked(authApi.fetchLinkedOAuthAccounts).mockResolvedValue({
      has_password: true,
      providers_available: { google: true, apple: true },
      accounts: [
        {
          provider: "google",
          linked: false,
          provider_email: null,
          linked_at: null,
        },
        {
          provider: "apple",
          linked: false,
          provider_email: null,
          linked_at: null,
        },
      ],
    });
    vi.mocked(authApi.startOAuthAccountLink).mockResolvedValue({
      authorize_url: "https://accounts.google.com/o/oauth2/v2/auth?state=abc",
    });

    const assignSpy = vi.fn();
    Object.defineProperty(window, "location", {
      writable: true,
      value: { ...window.location, assign: assignSpy },
    });

    render(
      <MemoryRouter initialEntries={["/profile"]}>
        <LinkedAccountsCard />
      </MemoryRouter>
    );

    expect(await screen.findByText("Not linked yet")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Link Apple" })).toBeNull();
    expect(screen.queryByText("Apple")).toBeNull();

    const linkGoogleBtn = screen.getByRole("button", { name: "Link Google" }) as HTMLButtonElement;
    expect(linkGoogleBtn.disabled).toBe(false);
    fireEvent.click(linkGoogleBtn);

    await waitFor(() => {
      expect(authApi.startOAuthAccountLink).toHaveBeenCalledWith("google", "/profile");
      expect(assignSpy).toHaveBeenCalledWith(
        "https://accounts.google.com/o/oauth2/v2/auth?state=abc"
      );
    });
  });

  it("shows Google linked and surfaces callback banner", async () => {
    vi.mocked(authApi.fetchLinkedOAuthAccounts).mockResolvedValue({
      has_password: false,
      providers_available: { google: true, apple: true },
      accounts: [
        {
          provider: "google",
          linked: true,
          provider_email: "student@gmail.com",
          linked_at: "2026-12-25T10:00:00Z",
        },
      ],
    });

    render(
      <MemoryRouter initialEntries={["/profile?oauth_linked=google"]}>
        <LinkedAccountsCard />
      </MemoryRouter>
    );

    expect(
      await screen.findByText("Your Google account is now linked to ScholarPal.")
    ).toBeTruthy();
    expect(await screen.findByText("Google linked")).toBeTruthy();
    expect(screen.getByText(/student@gmail\.com/)).toBeTruthy();
    expect(screen.getAllByText("Connected")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: /Link Google|Link Apple/ })).toBeNull();
  });

  it("disables Google linking when unconfigured on the server", async () => {
    vi.mocked(authApi.fetchLinkedOAuthAccounts).mockResolvedValue({
      has_password: true,
      providers_available: { google: false, apple: false },
      accounts: [
        { provider: "google", linked: false, provider_email: null, linked_at: null },
      ],
    });

    render(
      <MemoryRouter initialEntries={["/profile"]}>
        <LinkedAccountsCard />
      </MemoryRouter>
    );

    expect(await screen.findByText("Not linked yet")).toBeTruthy();
    expect(
      (screen.getByRole("button", { name: "Link Google" }) as HTMLButtonElement).disabled
    ).toBe(true);
    expect(screen.queryByRole("button", { name: "Link Apple" })).toBeNull();
  });
});
