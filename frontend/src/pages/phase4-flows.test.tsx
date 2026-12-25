import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api/client";
import { EligibilityPage } from "./EligibilityPage";
import { ProfileChangePage } from "./ProfileChangePage";

const api = vi.hoisted(() => ({
  getChatStatus: vi.fn(),
  sendChatMessage: vi.fn(),
  cancelProfileChange: vi.fn(),
  confirmProfileChange: vi.fn(),
  createMyProfile: vi.fn(),
  createProfileChangeProposal: vi.fn(),
  evaluateScholarship: vi.fn(),
  evaluateWhatIf: vi.fn(),
  getMyProfile: vi.fn(),
  getSavedEligibility: vi.fn(),
  listPublishedScholarships: vi.fn(),
}));

vi.mock("../api/chat", () => ({
  getChatStatus: api.getChatStatus,
  sendChatMessage: api.sendChatMessage,
  deleteChatSession: vi.fn(),
}));
vi.mock("../api/eligibility", () => ({
  evaluateScholarshipEligibility: api.evaluateScholarship,
  evaluateWhatIfEligibility: api.evaluateWhatIf,
  getSavedEligibility: api.getSavedEligibility,
  listPublishedScholarships: api.listPublishedScholarships,
}));
vi.mock("../api/profiles", () => ({
  cancelProfileChangeProposal: api.cancelProfileChange,
  confirmProfileChangeProposal: api.confirmProfileChange,
  createMyProfile: api.createMyProfile,
  createProfileChangeProposal: api.createProfileChangeProposal,
  getMyProfile: api.getMyProfile,
}));

function renderPage(page: React.ReactNode) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(<QueryClientProvider client={queryClient}>{page}</QueryClientProvider>);
}

const scholarship = {
  id: "sch-jpa-ppn-2026",
  title: "JPA PPN 2026",
  provider: "JPA",
} as never;

const profile = {
  id: "profile-1",
  user_id: "student-1",
  cgpa: 3.5,
  household_income: null,
  intended_field: "Engineering",
  study_level: "Undergraduate",
  nationality: "Malaysian",
  citizenship: "Malaysian",
  state_of_origin: "Selangor",
  academic_results: {},
} as never;

const proposal = {
  proposal_id: "proposal-1",
  status: "pending",
  server_now: "2026-12-05T00:00:00Z",
  expires_at: "2099-01-01T00:15:00Z",
  changes: [{ field: "cgpa", label: "CGPA", before: 3.5, after: 3.8 }],
  impact: {
    scope: "saved",
    items: [],
    unchanged: [],
    evaluated_count: 0,
    changed_count: 0,
    unchanged_count: 0,
    evaluated_at: "2026-12-05T00:00:00Z",
    truncated: false,
  },
} as never;

describe("Phase 4 eligibility and profile flows", () => {
  beforeEach(() => {
    api.getChatStatus.mockResolvedValue({ enabled: false });
    api.cancelProfileChange.mockResolvedValue(undefined);
    api.confirmProfileChange.mockResolvedValue({ tasks_created: 1 });
    api.createMyProfile.mockResolvedValue(profile);
    api.createProfileChangeProposal.mockResolvedValue(proposal);
    api.evaluateScholarship.mockResolvedValue({});
    api.evaluateWhatIf.mockResolvedValue({
      scope: "named",
      items: [],
      unchanged: [],
      evaluated_count: 1,
      changed_count: 1,
      unchanged_count: 0,
      evaluated_at: "2026-12-05T00:00:00Z",
      truncated: false,
    });
    api.getMyProfile.mockResolvedValue(profile);
    api.getSavedEligibility.mockResolvedValue({ scope: "saved", items: [], evaluated_count: 0, truncated: false });
    api.listPublishedScholarships.mockResolvedValue([scholarship]);
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.clearAllMocks();
  });

  it("keeps chat hidden and sends no messages when disabled", async () => {
    renderPage(<EligibilityPage />);
    await waitFor(() => expect(api.getChatStatus).toHaveBeenCalled());
    await screen.findAllByText(/JPA PPN 2026/, { selector: "option" });
    expect(screen.queryByRole("button", { name: "Ask ScholarPal" })).toBeNull();
    expect(screen.queryByLabelText("Message eligibility assistant")).toBeNull();
    expect(api.sendChatMessage).not.toHaveBeenCalled();
  });

  it("focuses enabled chat and offers follow-ups only for the latest response", async () => {
    const user = userEvent.setup();
    api.getChatStatus.mockResolvedValue({ enabled: true, assistant_available: true });
    api.sendChatMessage.mockResolvedValueOnce({
      session_id: "demo",
      blocks: [{ type: "text", text: "Here are the results." }],
      quick_replies: [{ label: "Explain this result", message: "Why?" }],
    }).mockResolvedValueOnce({
      session_id: "demo",
      blocks: [{ type: "text", text: "Your CGPA meets the minimum." }],
    });
    renderPage(<EligibilityPage />);
    await user.click(await screen.findByRole("button", { name: "Ask ScholarPal" }));
    expect(document.activeElement).toBe(screen.getByLabelText("Message eligibility assistant"));
    await user.click(screen.getByRole("button", { name: "Check all scholarships" }));
    await user.click(await screen.findByRole("button", { name: "Explain this result" }));
    await screen.findByText("Your CGPA meets the minimum.");
    expect(screen.queryByRole("button", { name: "Explain this result" })).toBeNull();
    expect(api.sendChatMessage.mock.calls[1][0]).toMatchObject({ session_id: "demo", message: "Why?" });
  });

  it("shows a non-blocking notice and adopts the new session_id on session_reset", async () => {
    const user = userEvent.setup();
    api.getChatStatus.mockResolvedValue({
      enabled: true,
      assistant_available: true,
      external_llm_allowed: true,
    });
    api.sendChatMessage
      .mockResolvedValueOnce({
        session_id: "fresh-session-2",
        session_reset: true,
        blocks: [{ type: "text", text: "Started cleanly." }],
      })
      .mockResolvedValueOnce({
        session_id: "fresh-session-2",
        session_reset: false,
        blocks: [{ type: "text", text: "Follow-up reply." }],
      });

    renderPage(<EligibilityPage />);
    await user.click(await screen.findByRole("button", { name: "Ask ScholarPal" }));
    expect(screen.getByText(/Messages may be parsed by an external AI service/)).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Show open scholarships" }));
    expect(
      await screen.findByText(
        "Your previous chat session expired after idle time. Started a fresh session.",
      ),
    ).toBeTruthy();

    const input = screen.getByLabelText("Message eligibility assistant");
    await user.type(input, "Thanks!");
    await user.click(screen.getByRole("button", { name: "Send" }));
    await screen.findByText("Follow-up reply.");

    expect(api.sendChatMessage.mock.calls[1][0]).toMatchObject({
      session_id: "fresh-session-2",
      message: "Thanks!",
    });
    expect(
      screen.queryByText(
        "Your previous chat session expired after idle time. Started a fresh session.",
      ),
    ).toBeNull();

    // Explicit Reset clears turns and starts fresh without an old session_id.
    await user.click(screen.getByRole("button", { name: "Reset" }));
    expect(screen.queryByText("Follow-up reply.")).toBeNull();
  });

  it("sends an explicit null for unknown household income in a what-if", async () => {
    const user = userEvent.setup();
    renderPage(<EligibilityPage />);

    await waitFor(() => expect(screen.getAllByRole("option").some((option) => option.textContent?.includes("JPA PPN 2026"))).toBe(true));
    await user.selectOptions(screen.getByLabelText("Published scholarship"), "sch-jpa-ppn-2026");
    await user.click(screen.getByLabelText(/I don't know my income/));
    await user.click(screen.getByRole("button", { name: "Preview what-if" }));

    await waitFor(() => expect(api.evaluateWhatIf.mock.calls[0]?.[0]).toEqual({
      scope: "named",
      scholarship_ids: ["sch-jpa-ppn-2026"],
      overrides: { household_income: null },
    }));
    expect(await screen.findByText("Hypothetical: nothing was saved.")).toBeTruthy();
  });

  it("previews a profile change and only confirms after explicit confirmation", async () => {
    const user = userEvent.setup();
    renderPage(<ProfileChangePage />);

    const cgpa = await screen.findByLabelText(/CGPA/);
    await waitFor(() => expect(cgpa).toHaveProperty("value", "3.5"));
    await user.clear(cgpa);
    await user.type(cgpa, "3.8");
    await user.click(screen.getByRole("button", { name: "Preview changes" }));

    await waitFor(() => expect(api.createProfileChangeProposal.mock.calls[0]?.[0]).toEqual({
      cgpa: 3.8,
    }));
    expect(api.confirmProfileChange).not.toHaveBeenCalled();
    expect(await screen.findByRole("heading", { name: "Review before saving" })).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Confirm change" }));
    await waitFor(() => expect(api.confirmProfileChange.mock.calls[0]?.[0]).toBe("proposal-1"));
  });

  it("shows a successful confirmation only after the confirm request resolves", async () => {
    const user = userEvent.setup();
    let resolveConfirm!: (value: { tasks_created: number }) => void;
    api.confirmProfileChange.mockReturnValue(
      new Promise<{ tasks_created: number }>((resolve) => { resolveConfirm = resolve; }),
    );
    renderPage(<ProfileChangePage />);

    const cgpa = await screen.findByLabelText(/CGPA/);
    await waitFor(() => expect(cgpa).toHaveProperty("value", "3.5"));
    await user.clear(cgpa);
    await user.type(cgpa, "3.8");
    await user.click(screen.getByRole("button", { name: "Preview changes" }));
    await screen.findByRole("heading", { name: "Review before saving" });
    await user.click(screen.getByRole("button", { name: "Confirm change" }));

    expect(screen.queryByText(/preparation task/)).toBeNull();
    resolveConfirm({ tasks_created: 1 });
    expect((await screen.findByRole("status")).textContent).toContain("1 preparation task created.");
  });

  it("disables confirmation when the server-adjusted proposal countdown reaches zero", async () => {
    const serverNow = new Date();
    api.createProfileChangeProposal.mockResolvedValue({
      proposal_id: "proposal-1",
      status: "pending",
      server_now: serverNow.toISOString(),
      expires_at: new Date(serverNow.getTime() + 1200).toISOString(),
      changes: [{ field: "cgpa", label: "CGPA", before: 3.5, after: 3.8 }],
      impact: {
        scope: "saved",
        items: [],
        unchanged: [],
        evaluated_count: 0,
        changed_count: 0,
        unchanged_count: 0,
        evaluated_at: serverNow.toISOString(),
        truncated: false,
      },
    } as never);
    renderPage(<ProfileChangePage />);

    const cgpa = await screen.findByLabelText(/CGPA/);
    await waitFor(() => expect(cgpa).toHaveProperty("value", "3.5"));
    fireEvent.change(cgpa, { target: { value: "3.8" } });
    fireEvent.click(screen.getByRole("button", { name: "Preview changes" }));
    const confirm = await screen.findByRole("button", { name: "Confirm change" });
    expect((confirm as HTMLButtonElement).disabled).toBe(false);

    await waitFor(() => expect((confirm as HTMLButtonElement).disabled).toBe(true), {
      timeout: 4000,
      interval: 50,
    });
    expect(screen.getByRole("timer").textContent).toContain("Expired, start again.");
  });

  it.each([
    ["proposal_expired", "This proposal expired. Review your profile and create a new proposal."],
    ["profile_changed", "Your saved profile changed. Reload it and review a new proposal."],
    ["proposal_cancelled", "This proposal was cancelled. Create a new one to continue."],
    ["proposal_claimed", "Another request resolved this proposal."],
  ])("does not report success when confirm returns 409 %s", async (code, message) => {
    const user = userEvent.setup();
    api.confirmProfileChange.mockRejectedValue(
      new ApiError(409, "Conflict", { detail: { code, message } }),
    );
    renderPage(<ProfileChangePage />);

    const cgpa = await screen.findByLabelText(/CGPA/);
    await waitFor(() => expect(cgpa).toHaveProperty("value", "3.5"));
    await user.clear(cgpa);
    await user.type(cgpa, "3.8");
    await user.click(screen.getByRole("button", { name: "Preview changes" }));
    await screen.findByRole("heading", { name: "Review before saving" });
    await user.click(screen.getByRole("button", { name: "Confirm change" }));

    expect((await screen.findByRole("alert")).textContent).toContain(message);
    expect(screen.queryByText(/preparation task/)).toBeNull();
  });

  it.each([
    ["no_changes", "These values already match your profile; there is nothing to confirm."],
    ["pending_proposal_exists", "A pending proposal already exists; retry to replace it."],
  ])("shows the server's safe message when proposal creation returns 409 %s", async (code, message) => {
    const user = userEvent.setup();
    api.createProfileChangeProposal.mockRejectedValue(
      new ApiError(409, "Conflict", { detail: { code, message } }),
    );
    renderPage(<ProfileChangePage />);

    const cgpa = await screen.findByLabelText(/CGPA/);
    await waitFor(() => expect(cgpa).toHaveProperty("value", "3.5"));
    await user.clear(cgpa);
    await user.type(cgpa, "3.8");
    await user.click(screen.getByRole("button", { name: "Preview changes" }));

    expect((await screen.findByRole("alert")).textContent).toContain(message);
    expect(api.confirmProfileChange).not.toHaveBeenCalled();
  });

  it("rejects an invalid academic-results shape before creating a profile", async () => {
    const user = userEvent.setup();
    api.getMyProfile.mockRejectedValue(new ApiError(404, "Profile not found"));
    renderPage(<ProfileChangePage />);

    const results = await screen.findByLabelText(/Academic results/);
    await user.clear(results);
    fireEvent.change(results, { target: { value: '{"exam":"SPM","subjects":[]}' } });
    await user.click(screen.getByRole("button", { name: "Create profile" }));

    expect((await screen.findByRole("alert")).textContent).toMatch(/subjects/);
    expect(api.createMyProfile).not.toHaveBeenCalled();
  });

  it.each([
    ['{', /valid JSON/],
    ['{"exam":"SPM","subjects":[],"padding":"' + "x".repeat(8200) + '"}', /too large/],
    ['{"nested":{"a":{"b":{"c":{"d":1}}}}}', /nested too deeply/],
  ])("rejects malformed or unsafe academic results before profile creation", async (value, error) => {
    const user = userEvent.setup();
    api.getMyProfile.mockRejectedValue(new ApiError(404, "Profile not found"));
    renderPage(<ProfileChangePage />);

    const results = await screen.findByLabelText(/Academic results/);
    await user.clear(results);
    fireEvent.change(results, { target: { value } });
    await user.click(screen.getByRole("button", { name: "Create profile" }));

    expect((await screen.findByRole("alert")).textContent).toMatch(error);
    expect(api.createMyProfile).not.toHaveBeenCalled();
  });

  it("handles getMyProfile returning null cleanly on EligibilityPage without firing saved eligibility", async () => {
    api.getMyProfile.mockResolvedValue(null);
    renderPage(<EligibilityPage />);

    expect(await screen.findByText(/Create your student profile/i)).toBeTruthy();
    expect(api.getSavedEligibility).not.toHaveBeenCalled();
  });

  it("handles getMyProfile returning null as create mode on ProfileChangePage", async () => {
    const user = userEvent.setup();
    api.getMyProfile.mockResolvedValue(null);
    api.createMyProfile.mockResolvedValue({
      id: "profile-created",
      user_id: "student-1",
      cgpa: 3.85,
      household_income: 5000,
      study_level: "Undergraduate",
      field_of_study: "Engineering",
      nationality: "Malaysian",
      academic_results: null,
      created_at: "2026-04-12T00:00:00Z",
      updated_at: "2026-04-12T00:00:00Z",
    });
    renderPage(<ProfileChangePage />);

    const createBtn = await screen.findByRole("button", { name: "Create profile" });
    expect(createBtn).toBeTruthy();
    await user.click(createBtn);

    await waitFor(() => expect(api.createMyProfile).toHaveBeenCalledTimes(1));
  });
});
