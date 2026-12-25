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

  it("shows Google linked and Apple link option when only Google is linked", async () => {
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
        {
          provider: "apple",
          linked: false,
          provider_email: null,
          linked_at: null,
        },
      ],
    });
    vi.mocked(authApi.startOAuthAccountLink).mockResolvedValue({
      authorize_url: "https://appleid.apple.com/auth/authorize?state=abc",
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

    expect(await screen.findByText("Google linked")).toBeTruthy();
    expect(screen.getByText(/student@gmail\.com/)).toBeTruthy();
    expect(screen.getByText("Connected")).toBeTruthy();

    const linkAppleBtn = screen.getByRole("button", { name: "Link Apple" }) as HTMLButtonElement;
    expect(linkAppleBtn.disabled).toBe(false);
    fireEvent.click(linkAppleBtn);

    await waitFor(() => {
      expect(authApi.startOAuthAccountLink).toHaveBeenCalledWith("apple", "/profile");
      expect(assignSpy).toHaveBeenCalledWith(
        "https://appleid.apple.com/auth/authorize?state=abc"
      );
    });
  });

  it("shows Google & Apple linked when both are connected and surfaces callback banner", async () => {
    vi.mocked(authApi.fetchLinkedOAuthAccounts).mockResolvedValue({
      has_password: true,
      providers_available: { google: true, apple: true },
      accounts: [
        {
          provider: "google",
          linked: true,
          provider_email: "student@gmail.com",
          linked_at: "2026-12-25T10:00:00Z",
        },
        {
          provider: "apple",
          linked: true,
          provider_email: "relay@privaterelay.appleid.com",
          linked_at: "2026-12-25T11:00:00Z",
        },
      ],
    });

    render(
      <MemoryRouter initialEntries={["/profile?oauth_linked=apple"]}>
        <LinkedAccountsCard />
      </MemoryRouter>
    );

    expect(
      await screen.findByText("Your Apple account is now linked to ScholarPal.")
    ).toBeTruthy();
    expect(await screen.findByText("Google & Apple linked")).toBeTruthy();
    expect(screen.getAllByText("Connected")).toHaveLength(2);
    expect(screen.queryByRole("button", { name: /Link Google|Link Apple/ })).toBeNull();
  });

  it("disables linking when a provider is unconfigured on the server", async () => {
    vi.mocked(authApi.fetchLinkedOAuthAccounts).mockResolvedValue({
      has_password: true,
      providers_available: { google: true, apple: false },
      accounts: [
        { provider: "google", linked: false, provider_email: null, linked_at: null },
        { provider: "apple", linked: false, provider_email: null, linked_at: null },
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
    ).toBe(false);
    expect(
      (screen.getByRole("button", { name: "Link Apple" }) as HTMLButtonElement).disabled
    ).toBe(true);
  });
});
