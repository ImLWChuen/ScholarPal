import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { ApiError } from "../api/client";
import {
  parseScholarshipCoverage,
  sanitizeExternalPortalUrl,
} from "../utils/scholarshipCoverage";
import { ScholarshipDetailPage } from "./ScholarshipDetailPage";

const sampleScholarship = {
  id: "sch-khazanah-global-2026",
  title: "Yayasan Khazanah Global Scholarship Programme 2026",
  provider: "Yayasan Khazanah",
  official_portal_url: "https://example.test",
  freshness: "fresh",
  application_cycle: "2026",
  description: "Crawled global scholarship overview.",
  coverage_details: {
    coverage_type: "full",
    source_excerpt: "Scholarship Coverage: Full",
    tuition: "Full tuition",
    monthly_allowance: 2500,
    bond_years: 5,
    summary: "Full tuition and RM 2,500 monthly living allowance",
    notes: "Serve 5 years with a Khazanah-linked organisation.",
  },
  study_levels: ["Undergraduate"],
  fields_of_study: ["Engineering", "Economics"],
};

const api = vi.hoisted(() => ({
  cancelProfileChange: vi.fn(),
  confirmProfileChange: vi.fn(),
  createProfileChangeProposal: vi.fn(),
  evaluateScholarship: vi.fn(),
  evaluateWhatIf: vi.fn(),
  refetchList: vi.fn(),
  refetchDetail: vi.fn(),
  usePublishedScholarships: vi.fn(),
  usePublishedScholarship: vi.fn(),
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
  useDeleteChecklistItem: () => ({ mutate: vi.fn(), mutateAsync: vi.fn(), isPending: false }),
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
  usePublishedScholarships: () => api.usePublishedScholarships(),
  usePublishedScholarship: () => api.usePublishedScholarship(),
  useScholarshipEligibility: () => ({
    data: { overall_result: "Meets recorded requirements", evaluations: [] },
  }),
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
    api.usePublishedScholarships.mockReturnValue({
      data: [sampleScholarship],
      isLoading: false,
      isError: false,
      error: null,
      refetch: api.refetchList,
    });
    api.usePublishedScholarship.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: false,
      error: null,
      refetch: api.refetchDetail,
    });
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

  it("renders real published tuition, monthly allowance, and service bond on the Overview tab", async () => {
    const user = userEvent.setup();
    renderDetailPage();

    await user.click(await screen.findByRole("button", { name: /Overview & Financial Terms/ }));

    expect(await screen.findByText("Full Coverage")).toBeTruthy();
    expect(screen.getByText("Full tuition")).toBeTruthy();
    expect(screen.getByText("RM 2,500 / month")).toBeTruthy();
    expect(screen.getByText("5 years obligation")).toBeTruthy();
    expect(screen.getByText("Serve 5 years with a Khazanah-linked organisation.")).toBeTruthy();
    expect(screen.getByText(/Scholarship Coverage: Full/)).toBeTruthy();
  });

  it("transitions cleanly from cold loading to loaded scholarship without hook-order errors", async () => {
    api.usePublishedScholarships.mockReturnValue({
      data: [],
      isLoading: true,
      isError: false,
      error: null,
      refetch: api.refetchList,
    });
    api.usePublishedScholarship.mockReturnValue({
      data: undefined,
      isLoading: true,
      isError: false,
      error: null,
      refetch: api.refetchDetail,
    });

    const { rerender } = renderDetailPage();
    expect(screen.getByText("Loading Scholarship…")).toBeTruthy();

    api.usePublishedScholarships.mockReturnValue({
      data: [],
      isLoading: false,
      isError: false,
      error: null,
      refetch: api.refetchList,
    });
    api.usePublishedScholarship.mockReturnValue({
      data: sampleScholarship,
      isLoading: false,
      isError: false,
      error: null,
      refetch: api.refetchDetail,
    });

    rerender(
      <MemoryRouter initialEntries={["/scholarships/sch-khazanah-global-2026"]}>
        <Routes>
          <Route path="/scholarships/:id" element={<ScholarshipDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(
      await screen.findByText("Yayasan Khazanah Global Scholarship Programme 2026"),
    ).toBeTruthy();
  });

  it("shows a retry state for server errors and reserves Not Found for 404", async () => {
    const user = userEvent.setup();
    api.usePublishedScholarships.mockReturnValue({
      data: [],
      isLoading: false,
      isError: true,
      error: new ApiError(503, "Service Unavailable"),
      refetch: api.refetchList,
    });
    api.usePublishedScholarship.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: new ApiError(503, "Service Unavailable"),
      refetch: api.refetchDetail,
    });

    const { rerender } = renderDetailPage();
    expect(screen.getByText("Unable to Load Scholarship")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: /Retry/ }));
    expect(api.refetchList).toHaveBeenCalledTimes(1);
    expect(api.refetchDetail).toHaveBeenCalledTimes(1);

    api.usePublishedScholarships.mockReturnValue({
      data: [],
      isLoading: false,
      isError: false,
      error: null,
      refetch: api.refetchList,
    });
    api.usePublishedScholarship.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: new ApiError(404, "Scholarship not found"),
      refetch: api.refetchDetail,
    });

    rerender(
      <MemoryRouter initialEntries={["/scholarships/sch-khazanah-global-2026"]}>
        <Routes>
          <Route path="/scholarships/:id" element={<ScholarshipDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(screen.getByText("Scholarship Not Found")).toBeTruthy();
  });

  it("classifies positive and negated tuition text conservatively", () => {
    expect(parseScholarshipCoverage({ tuition: "Full tuition" }).tuitionIsFull).toBe(true);
    expect(parseScholarshipCoverage({ tuition: "100% Fully Covered" }).tuitionIsFull).toBe(true);
    expect(parseScholarshipCoverage({ tuition: "Not fully covered" }).tuitionIsFull).toBe(false);
    expect(parseScholarshipCoverage({ tuition: "Not 100% covered" }).tuitionIsFull).toBe(false);
    expect(parseScholarshipCoverage({ tuition: "Partial tuition" }).tuitionIsFull).toBe(false);
    expect(parseScholarshipCoverage({ tuition: "Up to RM 10,000" }).tuitionIsFull).toBeNull();
  });

  it("parses verbatim coverage tiers and preserves null when source has no coverage text", () => {
    const full = parseScholarshipCoverage({
      coverage_type: "full",
      source_excerpt: "Scholarship Coverage: Full",
    });
    expect(full.coverageTier).toBe("full");
    expect(full.coverageTierLabel).toBe("Full Coverage");
    expect(full.sourceExcerpt).toBe("Scholarship Coverage: Full");

    const pbu = parseScholarshipCoverage({
      coverage_type: "convertible_loan",
      source_excerpt: "Bentuk penajaan: Pinjaman Boleh Ubah (PBU) Berasaskan Merit Akademik",
    });
    expect(pbu.coverageTier).toBe("convertible_loan");
    expect(pbu.coverageTierLabel).toBe("Convertible Loan (PBU)");
    expect(pbu.coverageSummary).toBe(
      "Bentuk penajaan: Pinjaman Boleh Ubah (PBU) Berasaskan Merit Akademik",
    );

    const bursary = parseScholarshipCoverage({
      coverage_type: "bursary",
      source_excerpt: "Bentuk penajaan: Dermasiswa",
    });
    expect(bursary.coverageTier).toBe("bursary");
    expect(bursary.coverageTierLabel).toBe("Bursary (Dermasiswa)");

    const partial = parseScholarshipCoverage({
      tuition: "Not fully covered",
    });
    expect(partial.coverageTier).toBe("partial");
    expect(partial.coverageTierLabel).toBe("Partial Coverage");

    const standalonePartial = parseScholarshipCoverage({
      tuition: "Partial",
    });
    expect(standalonePartial.coverageTier).toBe("partial");
    expect(standalonePartial.coverageTierLabel).toBe("Partial Coverage");

    const negatedFullSummary = parseScholarshipCoverage({
      summary: "This award does not cover full tuition.",
    });
    expect(negatedFullSummary.coverageTier).toBeNull();

    const contractedNegatedTuition = parseScholarshipCoverage({
      tuition: "Doesn't cover full tuition",
    });
    expect(contractedNegatedTuition.tuitionIsFull).toBe(false);
    expect(contractedNegatedTuition.coverageTier).toBeNull();

    const pctPartial = parseScholarshipCoverage({
      tuition: "80% (not 100%)",
    });
    expect(pctPartial.tuitionIsFull).toBe(false);
    expect(pctPartial.coverageTier).toBe("partial");
    expect(pctPartial.coverageTierLabel).toBe("Partial Coverage");

    const notOnlySummary = parseScholarshipCoverage({
      summary: "The scholarship covers not only full tuition but also accommodation.",
    });
    expect(notOnlySummary.coverageTier).toBe("full");

    const notOnlyTuition = parseScholarshipCoverage({
      tuition: "Covers not only full tuition but also accommodation",
    });
    expect(notOnlyTuition.tuitionIsFull).toBe(true);
    expect(notOnlyTuition.coverageTier).toBe("full");

    const empty = parseScholarshipCoverage(null);
    expect(empty.coverageTier).toBeNull();
    expect(empty.coverageTierLabel).toBeNull();
    expect(empty.sourceExcerpt).toBeNull();
    expect(empty.coverageSummary).toBeNull();
  });

  it("blocks unsafe non-http(s) schemes in external portal URLs", () => {
    expect(sanitizeExternalPortalUrl("https://penajaan.jpa.gov.my/ppn.html")).toBe(
      "https://penajaan.jpa.gov.my/ppn.html",
    );
    expect(sanitizeExternalPortalUrl("http://localhost:9000/portal")).toBe(
      "http://localhost:9000/portal",
    );
    expect(sanitizeExternalPortalUrl("javascript:alert(1)")).toBeNull();
    expect(sanitizeExternalPortalUrl("data:text/html,<script>alert(1)</script>")).toBeNull();
    expect(sanitizeExternalPortalUrl("vbscript:msgbox(1)")).toBeNull();
    expect(sanitizeExternalPortalUrl("")).toBeNull();
    expect(sanitizeExternalPortalUrl(null)).toBeNull();
  });

  it.each([
    [
      "explicit mandatory bond without duration",
      { bond_required: true, bond_years: null, bond_summary: "Service bond applies upon graduation." },
      "Bond Required",
    ],
    [
      "explicit no bond",
      { bond_required: false, bond_years: null, bond_summary: "No service bond required." },
      "Bond-Free",
    ],
    [
      "conditional obligation",
      {
        bond_required: null,
        bond_years: null,
        bond_summary: "No service bond is required unless the recipient studies overseas.",
      },
      "Requires Clarification",
    ],
    [
      "conditional waiver",
      {
        bond_required: true,
        bond_years: null,
        bond_summary: "A service bond is required but may be waived subject to approval.",
      },
      "Requires Clarification",
    ],
    [
      "contradictory evidence (bond_required=false with positive years)",
      { bond_required: false, bond_years: 3, bond_summary: "Conflicting bond evidence." },
      "Requires Clarification",
    ],
    [
      "conflicting scoped durations",
      {
        bond_required: true,
        bond_years: null,
        bond_summary: "Service bond: 2 years for local students and 4 years for overseas students.",
      },
      "Requires Clarification",
    ],
    [
      "mandatory bond with zero duration",
      { bond_required: true, bond_years: 0 },
      "Requires Clarification",
    ],
    [
      "missing bond info with generic study location note",
      { bond_required: null, bond_years: null, notes: "Study location: Malaysia" },
      "Not specified",
    ],
  ] as const)(
    "renders consistent R5 bond presentation on Overview tab for %s",
    async (_label, coverageDetails, expectedBadgeText) => {
      const user = userEvent.setup();
      api.usePublishedScholarships.mockReturnValue({
        data: [
          {
            ...sampleScholarship,
            coverage_details: coverageDetails,
          },
        ],
        isLoading: false,
        isError: false,
        error: null,
        refetch: api.refetchList,
      });

      renderDetailPage();
      await user.click(await screen.findByRole("button", { name: /Overview & Financial Terms/ }));

      const serviceBondRow = screen.getByText("Service Bond:").closest(".spec-item");
      expect(serviceBondRow).toBeTruthy();
      expect(serviceBondRow?.textContent).toContain(expectedBadgeText);
      if (expectedBadgeText === "Requires Clarification") {
        expect(serviceBondRow?.textContent).not.toContain("Bond Required");
        expect(serviceBondRow?.textContent).not.toContain("Bond-Free");
      }
      if (expectedBadgeText === "Not specified") {
        expect(serviceBondRow?.textContent).not.toContain("Requires Clarification");
        expect(serviceBondRow?.textContent).not.toContain("Bond Required");
      }
    },
  );
});
