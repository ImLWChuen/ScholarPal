// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../api/adminReviews";
import { AdminPage } from "./AdminPage";

vi.mock("../api/adminReviews", async (importOriginal) => ({
  ...await importOriginal<typeof api>(),
  listAdminReviews: vi.fn(),
  cloneAdminVersionToDraft: vi.fn(),
  getAdminReviewDetail: vi.fn(),
  listRetrievalSources: vi.fn(),
  listRetrievalHistory: vi.fn(),
  dismissAdminClarification: vi.fn(),
  extractAdminReviewFile: vi.fn(),
  promoteAdminClarification: vi.fn(),
  getAdminVersionDiff: vi.fn(),
  listScholarshipVersionHistory: vi.fn(),
}));

vi.mock("../features/reports/hooks", () => ({
  useAdminReports: () => ({ data: [] }),
}));

const clarification: api.AdminReviewDetailDto = {
  id: "clar-1",
  version_id: null,
  clarification_id: "clar-1",
  scholarship_id: "sch-1",
  source_id: "src-1",
  retrieval_id: null,
  title: "Sample Scholarship",
  provider: "Sample Foundation",
  version_number: null,
  application_cycle: null,
  official_portal_url: "https://example.org/scholarship",
  deadline: null,
  review_status: "needs_clarification",
  freshness: "uncertain",
  retrieved_at: null,
  retrieval_status: null,
  evidence_check_count: 0,
  latest_jev_verdict: null,
  approved_by: null,
  approved_at: null,
  created_at: "2026-12-20T00:00:00Z",
  clarification_reason: "application_cycle_missing",
  description: "Captured description",
  coverage_details: null,
  raw_extracted_data: null,
  retrieval_error: null,
  content_hash: null,
  cleaned_snapshot: "Official programme information",
  requirements: [],
  required_documents: [],
  evidence_checks: [],
  clarification_notes: [],
  requirement_verifications: [],
  audit_history: [],
};

const draft: api.AdminReviewDetailDto = {
  ...clarification,
  id: "ver-1",
  version_id: "ver-1",
  clarification_id: null,
  application_cycle: "2099",
  version_number: 1,
  review_status: "draft",
};

let rows: api.AdminReviewDetailDto[];

function renderAdmin() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><AdminPage /></QueryClientProvider>);
}

async function openQueue(tabLabel = "Needs Clarification") {
  fireEvent.click(screen.getByRole("tab", { name: /Review Queue/ }));
  fireEvent.click(screen.getByRole("button", { name: tabLabel }));
  await screen.findByRole("heading", { name: clarification.title });
}

describe("Admin review queue", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    rows = [clarification];
    vi.mocked(api.listAdminReviews).mockImplementation(async (params) => {
      const matching = rows.filter((row) =>
        params?.status === "all" ||
        (params?.status === "pending_review"
          ? ["draft", "pending", "needs_clarification"].includes(row.review_status)
          : row.review_status === params?.status)
      );
      return matching.slice(params?.skip ?? 0, (params?.skip ?? 0) + (params?.limit ?? 100));
    });
    vi.mocked(api.getAdminReviewDetail).mockImplementation(async (id) => {
      const row = rows.find((item) => item.id === id);
      if (!row) throw new Error("Unknown review");
      return row;
    });
    vi.mocked(api.listRetrievalSources).mockResolvedValue([{
      source_id: "src-1",
      source_name: "Sample Foundation",
      base_url: "https://example.org",
      is_active: true,
      total_retrievals: 1,
      success_count: 1,
      failed_count: 0,
      latest_retrieved_at: null,
    }]);
    vi.mocked(api.listRetrievalHistory).mockResolvedValue([]);
    vi.mocked(api.listScholarshipVersionHistory).mockResolvedValue([]);
    vi.mocked(api.getAdminVersionDiff).mockResolvedValue({
      candidate_version_id: "ver-1",
      scholarship_id: "sch-1",
      baseline_version_id: null,
      baseline_cycle: null,
      baseline_version_number: null,
      field_changes: [],
      requirements_added: [],
      requirements_removed: [],
      requirements_changed: [],
      documents_added: [],
      documents_removed: [],
      documents_changed: [],
      conflict_warnings: [],
    });
  });

  afterEach(cleanup);

  it("preserves filters on dismissal and renders rejected clarifications read-only", async () => {
    vi.mocked(api.dismissAdminClarification).mockImplementation(async () => {
      rows = [{ ...clarification, review_status: "rejected", admin_notes: "Outdated" }];
      return {
        clarification_id: "clar-1", previous_status: "needs_clarification",
        review_status: "rejected", audit_log_id: "audit-1",
        decided_at: "2026-12-20T00:00:00Z", notes: "Outdated",
      };
    });
    renderAdmin();
    await openQueue();
    fireEvent.change(screen.getByLabelText("Search review queue"), { target: { value: "Sample" } });
    fireEvent.change(screen.getByLabelText("Filter by source portal"), { target: { value: "src-1" } });
    await screen.findByRole("button", { name: "Dismiss Clarification" });
    vi.mocked(api.listAdminReviews).mockClear();
    fireEvent.click(screen.getByRole("button", { name: "Dismiss Clarification" }));
    await waitFor(() => expect(api.listAdminReviews).toHaveBeenCalledWith(
      expect.objectContaining({ status: "needs_clarification", q: "Sample", source_id: "src-1" })
    ));
    await waitFor(() => expect(screen.queryByRole("heading", { name: clarification.title })).toBeNull());
    for (const tab of ["Rejected", "All Versions"]) {
      fireEvent.click(screen.getByRole("button", { name: tab }));
      await screen.findByText(/Clarification finalized \(rejected\)/);
      expect(screen.queryByRole("button", { name: "Dismiss Clarification" })).toBeNull();
      expect(screen.queryByRole("button", { name: "Enter Missing Info & Create Draft" })).toBeNull();
    }
  });

  it("creates an unpublished draft and expands it in the pending queue", async () => {
    vi.mocked(api.promoteAdminClarification).mockImplementation(async () => {
      rows = [draft];
      return draft;
    });
    renderAdmin();
    await openQueue();
    fireEvent.click(screen.getByRole("button", { name: "Needs Clarification" }));
    fireEvent.click(await screen.findByRole("button", { name: "Enter Missing Info & Create Draft" }));
    const cycle = await screen.findByLabelText("Application cycle");
    expect((screen.getByLabelText("Title") as HTMLInputElement).value).toBe(clarification.title);
    fireEvent.change(cycle, { target: { value: "2099" } });
    fireEvent.click(screen.getByRole("button", { name: "Create Draft Version" }));
    await waitFor(() => expect(api.promoteAdminClarification).toHaveBeenCalledWith(
      clarification.id, expect.objectContaining({ application_cycle: "2099" })
    ));
    await screen.findByText(/Created draft v1 for cycle 2099/);
    await waitFor(() => expect(screen.getByRole("button", { name: "Drafts" }).getAttribute("aria-pressed")).toBe("true"));
    await screen.findByRole("button", { name: "Hide Details" });
    expect(screen.getByRole("button", { name: /Approve Version/ })).toBeTruthy();
  });

  it("selects canonical filters from the overview", async () => {
    renderAdmin();
    await screen.findByText(/1 clarifications/);
    fireEvent.click(screen.getByRole("button", { name: /Actionable Queue/ }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Needs Clarification" }).getAttribute("aria-pressed")).toBe("true"));
    fireEvent.click(screen.getByRole("tab", { name: "Overview" }));
    fireEvent.click(screen.getByRole("button", { name: /Open Queue/ }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Drafts" }).getAttribute("aria-pressed")).toBe("true"));
    fireEvent.click(screen.getByRole("tab", { name: "Overview" }));
    fireEvent.click(screen.getByRole("button", { name: /Approved Versions/ }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Published" }).getAttribute("aria-pressed")).toBe("true"));
  });

  it("auto-fills financial value, requirements, and documents from an uploaded PDF before promotion", async () => {
    vi.mocked(api.extractAdminReviewFile).mockResolvedValueOnce({
      filename: "brochure-2027.pdf",
      source_type: "pdf_attachment",
      content_hash: "c".repeat(64),
      extracted_chars: 320,
      provider_used: "offline",
      title: "Sample Scholarship 2027",
      application_cycle: "2027",
      description: "Full scholarship brochure text.",
      deadline: "2027-06-30T15:59:59Z",
      coverage_details: {
        tuition: "Full tuition fees",
        monthly_allowance: 2500,
        currency: "RM",
        other_benefits: ["Airfare", "Accommodation"],
        bond_required: true,
        bond_years: 5,
        bond_summary: "Serve 5 years upon graduation",
      },
      requirements: [
        {
          type: "academic_cgpa",
          operator: "gte",
          value: 3.5,
          is_mandatory: true,
          is_subjective: false,
          source_excerpt: "Minimum CGPA of 3.50",
        },
      ],
      required_documents: [
        {
          name: "Official Transcript",
          description: "Certified copy",
          is_mandatory: true,
          format_instructions: "PDF",
        },
      ],
      warnings: [],
      cleaned_text: "Minimum CGPA of 3.50. Full tuition fees and RM 2,500 monthly allowance.",
    });
    const promotedWithCov: api.AdminReviewDetailDto = {
      ...draft,
      application_cycle: "2027",
      coverage_details: {
        tuition: "Full tuition fees",
        monthly_allowance: 2500,
        currency: "RM",
        bond_years: 5,
      },
    };
    vi.mocked(api.promoteAdminClarification).mockImplementationOnce(async () => {
      rows = [promotedWithCov];
      return promotedWithCov;
    });

    renderAdmin();
    await openQueue();
    fireEvent.click(screen.getByRole("button", { name: "Enter Missing Info & Create Draft" }));

    const fileInput = await screen.findByLabelText("Upload scholarship brochure file");
    const pdf = new File(["%PDF-1.4 sample"], "brochure-2027.pdf", { type: "application/pdf" });
    fireEvent.change(fileInput, { target: { files: [pdf] } });
    fireEvent.click(screen.getByRole("button", { name: "Extract & Auto-Fill" }));

    await screen.findByText(/Auto-filled from brochure-2027\.pdf/);
    expect((screen.getByLabelText("Application cycle") as HTMLInputElement).value).toBe("2027");
    expect((screen.getByLabelText("Tuition coverage") as HTMLInputElement).value).toBe("Full tuition fees");
    expect((screen.getByLabelText("Monthly allowance") as HTMLInputElement).value).toBe("2500");
    expect((screen.getByLabelText("Service bond duration (years)") as HTMLInputElement).value).toBe("5");

    fireEvent.click(screen.getByRole("button", { name: "Create Draft Version" }));
    await waitFor(() =>
      expect(api.promoteAdminClarification).toHaveBeenCalledWith(
        clarification.id,
        expect.objectContaining({
          application_cycle: "2027",
          coverage_details: expect.objectContaining({
            tuition: "Full tuition fees",
            monthly_allowance: 2500,
            currency: "RM",
            bond_years: 5,
          }),
          attached_document: expect.objectContaining({
            filename: "brochure-2027.pdf",
            content_hash: "c".repeat(64),
          }),
        })
      )
    );
  });

  it("applies Malaysia B40/M40/T20 income presets and displays operator symbols", async () => {
    rows = [clarification];
    vi.mocked(api.getAdminReviewDetail).mockResolvedValue(clarification);
    vi.mocked(api.promoteAdminClarification).mockResolvedValue(draft);

    renderAdmin();
    await openQueue();
    fireEvent.click(screen.getByRole("button", { name: "Enter Missing Info & Create Draft" }));

    const incomeSelect = await screen.findByLabelText("Household Income Group (Malaysia DOSM 2022)");
    fireEvent.change(incomeSelect, { target: { value: "b40" } });
    fireEvent.click(screen.getByRole("button", { name: "Add / Update Income" }));

    const operatorSelect = screen.getByLabelText("Operator") as HTMLSelectElement;
    expect(operatorSelect.value).toBe("lt");
    expect(operatorSelect.options[operatorSelect.selectedIndex].textContent).toBe("<");
    expect(Array.from(operatorSelect.options).map((o) => o.textContent)).toEqual([
      "=",
      "≥",
      "≤",
      "<",
      ">",
      "in",
      "contains",
    ]);
    expect((screen.getByLabelText("Value (text or JSON)") as HTMLInputElement).value).toBe("5250");

    // Switching from B40 to M40 replaces previous income rule cleanly with both lower & upper bounds
    fireEvent.change(incomeSelect, { target: { value: "m40" } });
    fireEvent.click(screen.getByRole("button", { name: "Add / Update Income" }));

    const valueInputs = screen.getAllByLabelText("Value (text or JSON)") as HTMLInputElement[];
    expect(valueInputs.map((el) => el.value)).toEqual(["5250", "11820"]);

    fireEvent.change(screen.getByLabelText("Application cycle"), { target: { value: "2026" } });
    fireEvent.click(screen.getByRole("button", { name: "Create Draft Version" }));

    await waitFor(() =>
      expect(api.promoteAdminClarification).toHaveBeenCalledWith(
        clarification.id,
        expect.objectContaining({
          requirements: [
            expect.objectContaining({ type: "household_income", operator: "gte", value: 5250 }),
            expect.objectContaining({ type: "household_income_max", operator: "lt", value: 11820 }),
          ],
        })
      )
    );
  });

  it("supports tiered SPM grade rules (A+ only / A+ and A / All A's) in quick academic requirements", async () => {
    rows = [clarification];
    vi.mocked(api.getAdminReviewDetail).mockResolvedValue(clarification);
    vi.mocked(api.promoteAdminClarification).mockResolvedValue(draft);

    renderAdmin();
    await openQueue();
    fireEvent.click(screen.getByRole("button", { name: "Enter Missing Info & Create Draft" }));

    const spmInput = await screen.findByLabelText(/Min SPM A's/);
    const spmTierSelect = screen.getByLabelText("SPM grade tier");
    fireEvent.change(spmInput, { target: { value: "8" } });
    fireEvent.change(spmTierSelect, { target: { value: "A+" } });
    fireEvent.click(screen.getByRole("button", { name: "Add / Update SPM" }));

    expect((screen.getByLabelText("Value (text or JSON)") as HTMLInputElement).value).toBe(
      JSON.stringify({ count: 8, min_grade: "A+" })
    );

    // Switching tier to "All A's" stores plain integer for backwards compatibility
    fireEvent.change(spmInput, { target: { value: "8" } });
    fireEvent.change(spmTierSelect, { target: { value: "A-" } });
    fireEvent.click(screen.getByRole("button", { name: "Add / Update SPM" }));
    expect((screen.getByLabelText("Value (text or JSON)") as HTMLInputElement).value).toBe("8");

    // Switching to "A+ and A only" stores { count: 8, min_grade: "A" }
    fireEvent.change(spmInput, { target: { value: "8" } });
    fireEvent.change(spmTierSelect, { target: { value: "A" } });
    fireEvent.click(screen.getByRole("button", { name: "Add / Update SPM" }));
    expect((screen.getByLabelText("Value (text or JSON)") as HTMLInputElement).value).toBe(
      JSON.stringify({ count: 8, min_grade: "A" })
    );

    fireEvent.change(screen.getByLabelText("Application cycle"), { target: { value: "2026" } });
    fireEvent.click(screen.getByRole("button", { name: "Create Draft Version" }));

    await waitFor(() =>
      expect(api.promoteAdminClarification).toHaveBeenCalledWith(
        clarification.id,
        expect.objectContaining({
          requirements: [
            expect.objectContaining({
              type: "academic_spm",
              operator: "gte",
              value: { count: 8, min_grade: "A" },
            }),
          ],
        })
      )
    );
  });

  it("opens a reused editable draft on the second queue page", async () => {
    const live = { ...draft, id: "live", version_id: "live", review_status: "approved" };
    rows = [live];
    vi.mocked(api.cloneAdminVersionToDraft).mockImplementationOnce(async () => {
      rows = Array.from({ length: 20 }, (_, index) => ({
        ...draft,
        id: `new-${index}`,
        version_id: `new-${index}`,
        title: `Newer scholarship ${index}`,
      }));
      rows.push(draft, live);
      return draft;
    });
    renderAdmin();
    await openQueue("All Versions");
    fireEvent.click(await screen.findByRole("button", { name: /Inspect Draft/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Edit Published" }));
    await screen.findByRole("button", { name: "Save Draft" });
    expect(api.getAdminReviewDetail).toHaveBeenCalledWith(draft.id);
  });
});
