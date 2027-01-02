import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { ApiError } from "../api/client";
import { ComparisonPage, formatCurrency } from "./ComparisonPage";

const mocks = vi.hoisted(() => ({
  useComparisonBoard: vi.fn(),
  usePublishedScholarships: vi.fn(),
  useOffers: vi.fn(),
  addItem: vi.fn(),
  removeItem: vi.fn(),
  replaceBoard: vi.fn(),
  createOffer: vi.fn(),
  updateOffer: vi.fn(),
  deleteOffer: vi.fn(),
}));

const defaultPublishedScholarships = [
  {
    id: "sch-1",
    title: "Yayasan Khazanah Global 2026",
    provider: "Yayasan Khazanah",
    official_portal_url: "https://khazanah.example.my",
    freshness: "fresh",
  },
  {
    id: "sch-2",
    title: "JPA PIDN 2026",
    provider: "JPA",
    official_portal_url: "https://jpa.example.my",
    freshness: "fresh",
  },
];

vi.mock("../features/auth/AuthContext", () => ({
  useAuth: () => ({
    isAuthenticated: true,
    user: { id: "stu-1", role: "student", email: "stu@test.my", full_name: "Student One" },
  }),
}));

vi.mock("../features/profile/hooks", () => ({
  usePublishedScholarships: () => mocks.usePublishedScholarships(),
}));

vi.mock("../features/applications/hooks", () => ({
  useApplications: () => ({
    data: [
      {
        id: "app-1",
        student_id: "stu-1",
        scholarship_id: "sch-1",
        scholarship_title: "Yayasan Khazanah Global 2026",
        stage: "offered",
        created_at: "2026-04-01T00:00:00Z",
        updated_at: "2026-04-02T00:00:00Z",
      },
    ],
  }),
}));

vi.mock("../features/comparison/hooks", () => ({
  useComparisonBoard: (cost?: unknown, enabled?: boolean) => mocks.useComparisonBoard(cost, enabled),
  useAddComparisonBoardItem: () => ({ mutateAsync: mocks.addItem, isPending: false }),
  useRemoveComparisonBoardItem: () => ({ mutateAsync: mocks.removeItem, isPending: false }),
  useReplaceComparisonBoard: () => ({ mutateAsync: mocks.replaceBoard, isPending: false }),
  useOffers: () => mocks.useOffers(),
  useCreateOffer: () => ({ mutateAsync: mocks.createOffer, isPending: false }),
  useUpdateOffer: () => ({ mutateAsync: mocks.updateOffer, isPending: false }),
  useDeleteOffer: () => ({ mutateAsync: mocks.deleteOffer, isPending: false }),
}));

const sampleBoard = {
  id: "board-1",
  max_items: 3,
  items: [{ item_type: "scholarship", item_id: "sch-1" }],
  pruned_items: [],
  matrix: {
    evaluated_at: "2026-04-12T08:00:00Z",
    estimated_annual_cost: 40000,
    cost_currency: "MYR",
    options: [
      {
        item_type: "scholarship",
        item_id: "sch-1",
        scholarship_id: "sch-1",
        title: "Yayasan Khazanah Global 2026",
        provider: "Yayasan Khazanah",
        official_portal_url: "https://khazanah.example.my",
        freshness: "fresh",
        last_verified_at: "2026-04-10T00:00:00Z",
        deadline: "2026-07-01T15:59:59Z",
        currency: "MYR",
        tuition_coverage: "Full tuition",
        monthly_allowance: 2500,
        annual_allowance: 30000,
        total_known_annual_value: 30000,
        funding_duration: "4 years",
        renewal_terms: "Maintain CGPA >= 3.50",
        bond_duration_years: 5,
        bond_notes: "Serve 5 years with Khazanah-linked company",
        other_benefits: ["Book allowance"],
        coverage_summary: "Full tuition + RM 2,500/month",
        estimated_annual_cost: 40000,
        cost_currency: "MYR",
        estimated_funding_gap: 10000,
        funding_gap_note: "Estimated shortfall of MYR 10,000/year.",
        eligibility: {
          overall_status: "Meets recorded requirements",
          satisfied_count: 3,
          unmet_count: 0,
          unresolved_count: 0,
        },
        readiness: null,
        offer_decision: null,
        offer_decision_deadline: null,
      },
    ],
  },
};

function renderComparisonPage() {
  return render(
    <MemoryRouter>
      <ComparisonPage />
    </MemoryRouter>,
  );
}

describe("ComparisonPage live Module 6 integration", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.usePublishedScholarships.mockReturnValue({
      data: defaultPublishedScholarships,
      isLoading: false,
    });
    mocks.useOffers.mockReturnValue({ data: [], isLoading: false });
    mocks.useComparisonBoard.mockReturnValue({
      data: sampleBoard,
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    });
  });

  afterEach(() => {
    cleanup();
  });

  it("renders live comparison matrix details including duration, renewal terms, eligibility, funding gap, and portal link", () => {
    renderComparisonPage();

    expect(screen.getByText("4 years")).toBeTruthy();
    expect(screen.getByText("Maintain CGPA >= 3.50")).toBeTruthy();
    expect(screen.getByText("Meets recorded requirements")).toBeTruthy();
    expect(screen.getByText(/Est\. gap: MYR 10,000 \/ yr/i)).toBeTruthy();
    expect(screen.getByText(/Estimated shortfall of MYR 10,000\/year/i)).toBeTruthy();
    const portalLinks = screen.getAllByRole("link", { name: /Official Portal/i });
    expect(portalLinks.some((a) => a.getAttribute("href") === "https://khazanah.example.my")).toBe(true);
  });

  it("recalculates funding gap against user-supplied annual cost and currency", async () => {
    const user = userEvent.setup();
    renderComparisonPage();

    const costInput = screen.getByLabelText(/Estimated Annual Cost/i);
    await user.type(costInput, "55000");
    await user.click(screen.getByRole("button", { name: /Calculate Gap/i }));

    await waitFor(() => {
      expect(mocks.useComparisonBoard).toHaveBeenCalledWith(
        { estimated_annual_cost: 55000, cost_currency: "MYR" },
        true,
      );
    });
  });

  it("opens the 3-slot replacement modal on HTTP 409 comparison_limit_reached and replaces the chosen slot", async () => {
    const user = userEvent.setup();
    mocks.addItem
      .mockRejectedValueOnce(
        new ApiError(409, "Conflict", {
          detail: {
            code: "comparison_limit_reached",
            message: "Comparison board already has 3 items.",
            max_items: 3,
            current_items: [
              { item_type: "scholarship", item_id: "sch-1", title: "Yayasan Khazanah Global 2026" },
            ],
          },
        }),
      )
      .mockResolvedValueOnce(sampleBoard);

    renderComparisonPage();

    await user.click(screen.getByRole("button", { name: /JPA PIDN 2026/i }));

    expect(await screen.findByText(/Comparison Board Full/i)).toBeTruthy();
    const replaceBtn = screen.getByRole("button", { name: "Replace Slot" });
    await user.click(replaceBtn);

    await waitFor(() => {
      expect(mocks.addItem).toHaveBeenLastCalledWith(
        expect.objectContaining({
          item_type: "scholarship",
          item_id: "sch-2",
          replace_item_type: "scholarship",
          replace_item_id: "sch-1",
        }),
      );
    });
  });

  it("records a personal award offer via the modal with structured coverage terms", async () => {
    const user = userEvent.setup();
    mocks.createOffer.mockResolvedValue({
      id: "offer-99",
      application_id: "app-1",
      offer_amount: 42000,
      currency: "MYR",
      decision: "pending",
    });
    mocks.addItem.mockResolvedValue(sampleBoard);

    renderComparisonPage();

    await user.click(screen.getByRole("button", { name: /Record Personal Offer/i }));
    await user.type(screen.getByLabelText(/Annual Offer Amount/i), "42000");
    await user.type(screen.getByLabelText(/Funding Duration/i), "3 years");
    await user.type(screen.getByLabelText(/Renewal Conditions/i), "CGPA >= 3.30");

    await user.click(screen.getByRole("button", { name: /Save Personal Offer/i }));

    await waitFor(() => {
      expect(mocks.createOffer).toHaveBeenCalledWith(
        expect.objectContaining({
          application_id: "app-1",
          offer_amount: 42000,
          currency: "MYR",
          coverage_terms: expect.objectContaining({
            duration: "3 years",
            renewal_terms: "CGPA >= 3.30",
          }),
        }),
      );
    });
  });

  it("displays unknown scholarship currency explicitly instead of defaulting to MYR while preserving known currencies, decimals, zero, and gap notes (M6-01)", () => {
    const baseOption = sampleBoard.matrix.options[0];
    mocks.useComparisonBoard.mockReturnValue({
      data: {
        ...sampleBoard,
        items: [
          { item_type: "scholarship", item_id: "sch-null" },
          { item_type: "scholarship", item_id: "sch-empty" },
          { item_type: "scholarship", item_id: "sch-ws" },
        ],
        matrix: {
          ...sampleBoard.matrix,
          options: [
            {
              ...baseOption,
              item_id: "sch-null",
              scholarship_id: "sch-null",
              title: "Unknown Currency Null Grant",
              currency: null,
              estimated_annual_support: 1500,
              monthly_allowance: 125.5,
              support_basis: "allowance_only",
              estimated_funding_gap: null,
              funding_gap_note: "Support currency is not disclosed; funding gap cannot be computed.",
            },
            {
              ...baseOption,
              item_id: "sch-empty",
              scholarship_id: "sch-empty",
              title: "Unknown Currency Empty Grant",
              currency: "",
              estimated_annual_support: 0,
              monthly_allowance: null,
              support_basis: "offer_amount",
              estimated_funding_gap: null,
              funding_gap_note: "Support currency is unspecified.",
            },
            {
              ...baseOption,
              item_id: "sch-ws",
              scholarship_id: "sch-ws",
              title: "Unknown Currency Whitespace Grant",
              currency: "   ",
              estimated_annual_support: null,
              monthly_allowance: 1500,
              support_basis: "not_disclosed",
              estimated_funding_gap: 0,
              cost_currency: "MYR",
              funding_gap_note: null,
            },
          ],
        },
      },
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    });

    renderComparisonPage();

    // Null currency with non-zero amount & decimal allowance
    expect(screen.getByText("1,500 (Currency unspecified) / yr")).toBeTruthy();
    expect(screen.getByText(/Monthly allowance: 125\.50 \(Currency unspecified\) \/ mo/)).toBeTruthy();
    expect(
      screen.getByText("Support currency is not disclosed; funding gap cannot be computed."),
    ).toBeTruthy();

    // Empty currency with zero amount (distinguishable from Not disclosed)
    expect(screen.getByText("0 (Currency unspecified) / yr")).toBeTruthy();

    // Whitespace currency with null annual support and non-null monthly allowance
    expect(screen.getByText("Not disclosed")).toBeTruthy();
    expect(screen.getByText(/Monthly allowance: 1,500 \(Currency unspecified\) \/ mo/)).toBeTruthy();

    // Known MYR cost currency on zero funding gap still displays MYR 0
    expect(screen.getByText("Est. gap: MYR 0 / yr")).toBeTruthy();

    // Must never display fabricated "MYR 1,500" or "MYR 125.50"
    expect(screen.queryByText(/MYR 1,500/)).toBeNull();
    expect(screen.queryByText(/MYR 125\.50/)).toBeNull();

    // Legitimate MYR default on student annual cost currency selector remains intact
    const costCurrencySelect = screen.getByLabelText(/Currency/i) as HTMLSelectElement;
    expect(costCurrencySelect.value).toBe("MYR");
  });

  it("preserves USD and MYR currency prefixes for disclosed scholarship amounts (M6-01)", () => {
    const baseOption = sampleBoard.matrix.options[0];
    mocks.useComparisonBoard.mockReturnValue({
      data: {
        ...sampleBoard,
        items: [
          { item_type: "scholarship", item_id: "sch-myr" },
          { item_type: "scholarship", item_id: "sch-usd" },
        ],
        matrix: {
          ...sampleBoard.matrix,
          options: [
            {
              ...baseOption,
              item_id: "sch-myr",
              scholarship_id: "sch-myr",
              title: "MYR Grant",
              currency: "MYR",
              estimated_annual_support: 1500,
              monthly_allowance: null,
              estimated_funding_gap: null,
            },
            {
              ...baseOption,
              item_id: "sch-usd",
              scholarship_id: "sch-usd",
              title: "USD Grant",
              currency: "USD",
              estimated_annual_support: 1500,
              monthly_allowance: null,
              estimated_funding_gap: null,
              funding_gap_note: "Currency mismatch (USD vs MYR).",
            },
          ],
        },
      },
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    });

    renderComparisonPage();

    expect(screen.getByText("MYR 1,500 / yr")).toBeTruthy();
    expect(screen.getByText("USD 1,500 / yr")).toBeTruthy();
    expect(screen.getByText("Currency mismatch (USD vs MYR).")).toBeTruthy();
  });

  it("renders R5 conditional, contradictory, bond-free, required, and unknown bond badges cleanly without flattening conditional summaries", () => {
    const baseOption = sampleBoard.matrix.options[0];
    mocks.usePublishedScholarships.mockReturnValue({
      data: [
        {
          id: "sch-free",
          title: "Bond-Free Award",
          provider: "Provider A",
          official_portal_url: "https://a.example.my",
          freshness: "fresh",
          coverage_details: { bond_required: false, bond_years: null },
        },
        {
          id: "sch-3yr",
          title: "Three-Year Bond Award",
          provider: "Provider B",
          official_portal_url: "https://b.example.my",
          freshness: "fresh",
          coverage_details: { bond_required: true, bond_years: 3 },
        },
        {
          id: "sch-req-unk",
          title: "Confirmed Bond Unknown Duration",
          provider: "Provider C",
          official_portal_url: "https://c.example.my",
          freshness: "fresh",
          coverage_details: { bond_required: true, bond_years: null },
        },
      ],
      isLoading: false,
    });
    mocks.useComparisonBoard.mockReturnValue({
      data: {
        ...sampleBoard,
        items: [
          { item_type: "scholarship", item_id: "sch-free" },
          { item_type: "scholarship", item_id: "sch-3yr" },
          { item_type: "scholarship", item_id: "sch-req-unk" },
        ],
        matrix: {
          ...sampleBoard.matrix,
          options: [
            {
              ...baseOption,
              item_id: "sch-free",
              scholarship_id: "sch-free",
              title: "Bond-Free Award",
              currency: "GBP",
              estimated_annual_support: 8000,
              monthly_allowance: null,
              bond_duration_years: null,
              bond_notes: null,
            },
            {
              ...baseOption,
              item_id: "sch-3yr",
              scholarship_id: "sch-3yr",
              title: "Three-Year Bond Award",
              bond_duration_years: 3,
              bond_notes: "Serve 3 years after graduation.",
            },
            {
              ...baseOption,
              item_id: "sch-req-unk",
              scholarship_id: "sch-req-unk",
              title: "Confirmed Bond Unknown Duration",
              bond_duration_years: null,
              bond_notes: "A service bond is required upon graduation.",
            },
          ],
        },
      },
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    });

    renderComparisonPage();
    expect(screen.getByText("GBP 8,000 / yr")).toBeTruthy();
    expect(screen.getByText("Bond-Free")).toBeTruthy();
    expect(screen.getByText("3-year bond")).toBeTruthy();
    expect(screen.getByText("Bond Required")).toBeTruthy();
  });

  it("renders Requires Clarification (never Bond Required) for conditional waivers, mixed local/overseas bonds, and contradictory values (R5)", () => {
    const baseOption = sampleBoard.matrix.options[0];
    mocks.usePublishedScholarships.mockReturnValue({
      data: [
        {
          id: "sch-waiver",
          title: "Waivable Bond Grant",
          provider: "Provider W",
          official_portal_url: "https://w.example.my",
          freshness: "fresh",
          coverage_details: {
            bond_required: null,
            bond_years: null,
            bond_summary: "A service bond may be waived subject to approval.",
          },
        },
        {
          id: "sch-mixed",
          title: "Local vs Overseas Bond Grant",
          provider: "Provider M",
          official_portal_url: "https://m.example.my",
          freshness: "fresh",
          coverage_details: {
            bond_required: null,
            bond_years: null,
            bond_summary:
              "Local recipients are bond-free, but overseas recipients must serve for 3 years.",
          },
        },
        {
          id: "sch-contra",
          title: "Contradictory Bond Grant",
          provider: "Provider X",
          official_portal_url: "https://x.example.my",
          freshness: "fresh",
          coverage_details: {
            bond_required: false,
            bond_years: 3,
            bond_summary: "Conflicting bond metadata.",
          },
        },
      ],
      isLoading: false,
    });
    mocks.useComparisonBoard.mockReturnValue({
      data: {
        ...sampleBoard,
        items: [
          { item_type: "scholarship", item_id: "sch-waiver" },
          { item_type: "scholarship", item_id: "sch-mixed" },
          { item_type: "scholarship", item_id: "sch-contra" },
        ],
        matrix: {
          ...sampleBoard.matrix,
          options: [
            {
              ...baseOption,
              item_id: "sch-waiver",
              scholarship_id: "sch-waiver",
              title: "Waivable Bond Grant",
              bond_duration_years: null,
              bond_notes: "A service bond may be waived subject to approval.",
            },
            {
              ...baseOption,
              item_id: "sch-mixed",
              scholarship_id: "sch-mixed",
              title: "Local vs Overseas Bond Grant",
              bond_duration_years: null,
              bond_notes:
                "Local recipients are bond-free, but overseas recipients must serve for 3 years.",
            },
            {
              ...baseOption,
              item_id: "sch-contra",
              scholarship_id: "sch-contra",
              title: "Contradictory Bond Grant",
              bond_duration_years: 3,
              bond_notes: "Conflicting bond metadata.",
            },
          ],
        },
      },
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    });

    renderComparisonPage();
    expect(screen.getAllByText("Requires Clarification")).toHaveLength(3);
    expect(screen.queryByText("Bond Required")).toBeNull();
    expect(screen.getByText("A service bond may be waived subject to approval.")).toBeTruthy();
    expect(
      screen.getByText(
        "Local recipients are bond-free, but overseas recipients must serve for 3 years.",
      ),
    ).toBeTruthy();
  });

  it("renders Not disclosed for unknown bond with no evidence and preserves personal offer positive and zero durations (R5)", () => {
    const baseOption = sampleBoard.matrix.options[0];
    mocks.usePublishedScholarships.mockReturnValue({
      data: [
        {
          id: "sch-nobondinfo",
          title: "No Bond Info Grant",
          provider: "Provider N",
          official_portal_url: "https://n.example.my",
          freshness: "fresh",
          coverage_details: { bond_required: null, bond_years: null, bond_summary: null },
        },
      ],
      isLoading: false,
    });
    mocks.useOffers.mockReturnValue({
      data: [
        {
          id: "offer-pos",
          application_id: "app-1",
          offer_amount: 35000,
          currency: "MYR",
          bond_duration_years: 2,
          coverage_terms: { notes: "2-year service with sponsor." },
          decision: "pending",
        },
        {
          id: "offer-zero",
          application_id: "app-1",
          offer_amount: 20000,
          currency: "MYR",
          bond_duration_years: 0,
          coverage_terms: {},
          decision: "pending",
        },
      ],
      isLoading: false,
    });
    mocks.useComparisonBoard.mockReturnValue({
      data: {
        ...sampleBoard,
        items: [
          { item_type: "scholarship", item_id: "sch-nobondinfo" },
          { item_type: "award_offer", item_id: "offer-pos" },
          { item_type: "award_offer", item_id: "offer-zero" },
        ],
        matrix: {
          ...sampleBoard.matrix,
          options: [
            {
              ...baseOption,
              item_id: "sch-nobondinfo",
              scholarship_id: "sch-nobondinfo",
              title: "No Bond Info Grant",
              tuition_coverage: "Full tuition",
              funding_duration: "4 years",
              renewal_terms: "CGPA >= 3.0",
              bond_duration_years: null,
              bond_notes: null,
            },
            {
              ...baseOption,
              item_type: "award_offer",
              item_id: "offer-pos",
              offer_id: "offer-pos",
              title: "Personal Offer 2yr",
              bond_duration_years: 2,
              bond_notes: "2-year service with sponsor.",
            },
            {
              ...baseOption,
              item_type: "award_offer",
              item_id: "offer-zero",
              offer_id: "offer-zero",
              title: "Personal Offer Bond-Free",
              bond_duration_years: 0,
              bond_notes: null,
            },
          ],
        },
      },
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    });

    renderComparisonPage();
    expect(screen.getByText("2-year bond")).toBeTruthy();
    expect(screen.getByText("Bond-Free")).toBeTruthy();
    expect(screen.getByText("2-year service with sponsor.")).toBeTruthy();
    // At least one "Not disclosed" for the unknown-bond scholarship
    expect(screen.getAllByText("Not disclosed").length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText("Bond Required")).toBeNull();
  });

  it("renders Requires Clarification for conflicting scoped durations and zero-year mandatory bond, while ignoring generic notes (Phase 1B R5)", () => {
    const baseOption = sampleBoard.matrix.options[0];
    mocks.usePublishedScholarships.mockReturnValue({
      data: [
        {
          id: "sch-scoped",
          title: "Scoped Bond Grant",
          provider: "Provider S",
          official_portal_url: "https://s.example.my",
          freshness: "fresh",
          coverage_details: {
            bond_required: true,
            bond_years: null,
            bond_summary:
              "Service bond: 2 years for local students and 4 years for overseas students.",
          },
        },
        {
          id: "sch-zero-mand",
          title: "Zero-Year Mandatory Bond Grant",
          provider: "Provider Z",
          official_portal_url: "https://z.example.my",
          freshness: "fresh",
          coverage_details: {
            bond_required: true,
            bond_years: 0,
          },
        },
        {
          id: "sch-generic-note",
          title: "Generic Note Only Grant",
          provider: "Provider G",
          official_portal_url: "https://g.example.my",
          freshness: "fresh",
          coverage_details: {
            bond_required: null,
            bond_years: null,
            notes: "Study location: Malaysia",
          },
        },
      ],
      isLoading: false,
    });
    mocks.useComparisonBoard.mockReturnValue({
      data: {
        ...sampleBoard,
        items: [
          { item_type: "scholarship", item_id: "sch-scoped" },
          { item_type: "scholarship", item_id: "sch-zero-mand" },
          { item_type: "scholarship", item_id: "sch-generic-note" },
        ],
        matrix: {
          ...sampleBoard.matrix,
          options: [
            {
              ...baseOption,
              item_id: "sch-scoped",
              scholarship_id: "sch-scoped",
              title: "Scoped Bond Grant",
              bond_duration_years: null,
              bond_notes:
                "Service bond: 2 years for local students and 4 years for overseas students.",
            },
            {
              ...baseOption,
              item_id: "sch-zero-mand",
              scholarship_id: "sch-zero-mand",
              title: "Zero-Year Mandatory Bond Grant",
              bond_duration_years: 0,
              bond_notes: null,
            },
            {
              ...baseOption,
              item_id: "sch-generic-note",
              scholarship_id: "sch-generic-note",
              title: "Generic Note Only Grant",
              bond_duration_years: null,
              bond_notes: "Study location: Malaysia",
            },
          ],
        },
      },
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    });

    renderComparisonPage();
    expect(screen.getAllByText("Requires Clarification")).toHaveLength(2);
    expect(screen.queryByText("Bond Required")).toBeNull();
    expect(screen.queryByText("Bond-Free")).toBeNull();
    expect(screen.getAllByText("Not disclosed").length).toBeGreaterThanOrEqual(1);
  });
});

describe("formatCurrency (M6-01)", () => {
  it.each([
    [1500, "MYR", "MYR 1,500"],
    [1500, "USD", "USD 1,500"],
    [1500, null, "1,500 (Currency unspecified)"],
    [1500, "", "1,500 (Currency unspecified)"],
    [1500, "   ", "1,500 (Currency unspecified)"],
    [null, "MYR", "Not disclosed"],
    [null, null, "Not disclosed"],
    [0, "MYR", "MYR 0"],
    [0, null, "0 (Currency unspecified)"],
    [1500.5, null, "1,500.50 (Currency unspecified)"],
    [1500.5, "MYR", "MYR 1,500.50"],
  ] as const)("formats amount=%s currency=%s as %s", (amount, currency, expected) => {
    expect(formatCurrency(amount, currency)).toBe(expected);
  });
});
