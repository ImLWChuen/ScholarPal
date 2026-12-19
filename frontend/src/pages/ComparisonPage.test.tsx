import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { ApiError } from "../api/client";
import { ComparisonPage } from "./ComparisonPage";

const mocks = vi.hoisted(() => ({
  useComparisonBoard: vi.fn(),
  addItem: vi.fn(),
  removeItem: vi.fn(),
  replaceBoard: vi.fn(),
  createOffer: vi.fn(),
  updateOffer: vi.fn(),
  deleteOffer: vi.fn(),
}));

vi.mock("../features/auth/AuthContext", () => ({
  useAuth: () => ({
    isAuthenticated: true,
    user: { id: "stu-1", role: "student", email: "stu@test.my", full_name: "Student One" },
  }),
}));

vi.mock("../features/profile/hooks", () => ({
  usePublishedScholarships: () => ({
    data: [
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
    ],
    isLoading: false,
  }),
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
  useOffers: () => ({ data: [], isLoading: false }),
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
});
