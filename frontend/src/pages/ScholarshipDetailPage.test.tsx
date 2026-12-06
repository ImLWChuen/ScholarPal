import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { ScholarshipDetailPage } from "./ScholarshipDetailPage";

const api = vi.hoisted(() => ({
  cancelProfileChange: vi.fn(),
  confirmProfileChange: vi.fn(),
  createProfileChangeProposal: vi.fn(),
  evaluateScholarship: vi.fn(),
  evaluateWhatIf: vi.fn(),
}));

vi.mock("../features/auth/AuthContext", () => ({
  useAuth: () => ({ isAuthenticated: true }),
}));
vi.mock("../features/applications/hooks", () => ({
  useApplications: () => ({ data: [] }),
  useCreateApplication: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useUpdateApplication: () => ({ mutateAsync: vi.fn(), isPending: false }),
}));
vi.mock("../features/preparation/hooks", () => ({
  useApplicationChecklist: () => ({ data: undefined, isLoading: false, isError: false }),
  useCreateChecklistItem: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useSyncChecklistRequirements: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useUpdateChecklistItem: () => ({ mutateAsync: vi.fn(), isPending: false }),
}));
vi.mock("../features/profile/hooks", () => ({
  useCancelProfileChange: () => ({ mutateAsync: api.cancelProfileChange, isPending: false }),
  useConfirmProfileChange: () => ({ mutateAsync: api.confirmProfileChange, isPending: false }),
  useCreateProfileChangeProposal: () => ({
    mutateAsync: api.createProfileChangeProposal,
    isPending: false,
  }),
  useMyProfile: () => ({
    data: {
      id: "profile-1",
      user_id: "student-1",
      cgpa: 3.5,
      household_income: 4800,
      study_level: "Undergraduate",
      field_of_study: "Engineering",
    },
  }),
  usePublishedScholarships: () => ({
    data: [{ id: "sch-khazanah-global-2026", official_portal_url: "https://example.test" }],
  }),
  useScholarshipEligibility: () => ({ data: { overall_result: "Meets recorded requirements", evaluations: [] } }),
  useWhatIfEligibility: () => ({ mutateAsync: api.evaluateWhatIf, isPending: false }),
}));

function renderDetailPage() {
  return render(
    <MemoryRouter initialEntries={["/scholarships/sch-khazanah-global-2026"]}>
      <Routes>
        <Route path="/scholarships/:id" element={<ScholarshipDetailPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

const proposal = {
  proposal_id: "proposal-1",
  status: "pending",
  server_now: new Date().toISOString(),
  expires_at: "2099-01-01T00:15:00Z",
  changes: [{ field: "cgpa", label: "CGPA", before: 3.5, after: 3.7 }],
  impact: {
    scope: "saved",
    items: [],
    unchanged: [],
    evaluated_count: 0,
    changed_count: 0,
    unchanged_count: 0,
    evaluated_at: new Date().toISOString(),
    truncated: false,
  },
};

describe("Scholarship detail backend integration", () => {
  beforeEach(() => {
    api.evaluateWhatIf.mockResolvedValue({
      scope: "named",
      items: [],
      unchanged: [
        {
          scholarship_id: "sch-khazanah-global-2026",
          overall_result: "Meets recorded requirements",
        },
      ],
      evaluated_count: 1,
      changed_count: 0,
      unchanged_count: 1,
      evaluated_at: new Date().toISOString(),
      truncated: false,
    });
    api.createProfileChangeProposal.mockResolvedValue(proposal);
    api.confirmProfileChange.mockResolvedValue({
      applied_changes: [],
      impact: proposal.impact,
      tasks_created: 1,
    });
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("uses the deterministic API and proposal confirmation without writing profile values locally", async () => {
    const user = userEvent.setup();
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    renderDetailPage();

    await screen.findByText("Deterministic Evaluation Result:");
    await user.click(screen.getByRole("button", { name: /What-If Simulation/ }));
    const cgpa = screen.getByLabelText("Hypothetical CGPA");
    await user.clear(cgpa);
    await user.type(cgpa, "3.7");
    await user.click(screen.getByRole("button", { name: "Run hypothetical check" }));

    await waitFor(() =>
      expect(api.evaluateWhatIf).toHaveBeenCalledWith({
        scope: "named",
        scholarship_ids: ["sch-khazanah-global-2026"],
        overrides: { cgpa: 3.7 },
      }),
    );
    expect(await screen.findByText("Hypothetical: nothing was saved.")).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Create profile change proposal" }));
    await waitFor(() =>
      expect(api.createProfileChangeProposal).toHaveBeenCalledWith({ cgpa: 3.7 }),
    );
    expect(api.confirmProfileChange).not.toHaveBeenCalled();

    await user.click(await screen.findByRole("button", { name: "Confirm & Save Changes" }));
    await waitFor(() => expect(api.confirmProfileChange).toHaveBeenCalledWith("proposal-1"));
    expect(setItem).not.toHaveBeenCalled();
    setItem.mockRestore();
  });
});
