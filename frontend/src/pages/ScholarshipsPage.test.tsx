import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useNavigate } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ScholarshipRead } from "../types/api";
import { ScholarshipsPage } from "./ScholarshipsPage";

const sampleScholarships: ScholarshipRead[] = [
  {
    id: "sch-khazanah-global-2026",
    title: "Yayasan Khazanah Global Scholarship Programme 2026",
    provider: "Yayasan Khazanah",
    official_portal_url: "https://www.yayasankhazanah.com.my/scholarships/global",
    freshness: "fresh" as ScholarshipRead["freshness"],
    application_cycle: "2026",
    study_levels: ["Undergraduate"],
    fields_of_study: ["Engineering"],
    coverage_details: {
      coverage_type: "full",
      tuition: "Full",
      source_excerpt: "Scholarship Coverage: Full",
    },
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  },
  {
    id: "sch-jpa-ppn-2026",
    title: "JPA Program Penajaan Nasional (PPN) 2026",
    provider: "Jabatan Perkhidmatan Awam (JPA)",
    official_portal_url: "https://penajaan.jpa.gov.my",
    freshness: "fresh" as ScholarshipRead["freshness"],
    application_cycle: "2026",
    study_levels: ["Pre-University", "Undergraduate"],
    fields_of_study: [],
    coverage_details: {
      coverage_type: "convertible_loan",
      source_excerpt: "Bentuk penajaan: Pinjaman Boleh Ubah (PBU) Berasaskan Merit Akademik",
    },
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  },
  {
    id: "sch-jpa-pil-2026",
    title: "JPA Program Ijazah Lanjutan (PIL) 2026",
    provider: "Jabatan Perkhidmatan Awam (JPA)",
    official_portal_url: "https://penajaan.jpa.gov.my/pil.html",
    freshness: "fresh" as ScholarshipRead["freshness"],
    application_cycle: "2026",
    study_levels: ["Postgraduate"],
    fields_of_study: [],
    coverage_details: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  },
];

vi.mock("../features/auth/AuthContext", () => ({
  useAuth: () => ({ isAuthenticated: false }),
}));

const mockUsePublishedScholarships = vi.fn((_enabled = true, _includeClosed = false) => ({
  data: sampleScholarships,
  isLoading: false,
  isError: false,
  error: null,
  refetch: vi.fn(),
}));

vi.mock("../features/profile/hooks", () => ({
  useMyProfile: () => ({ data: undefined }),
  usePublishedScholarships: (enabled = true, includeClosed = false) =>
    mockUsePublishedScholarships(enabled, includeClosed),
  usePublishedEligibility: () => ({ data: undefined }),
}));

function renderDirectory(initialEntry = "/scholarships") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <ScholarshipsPage />
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("ScholarshipsPage study level display and filtering", () => {
  afterEach(() => {
    cleanup();
    localStorage.clear();
    sessionStorage.clear();
  });

  it("displays study level badges and filters by dropdown and quick pills", async () => {
    const user = userEvent.setup();
    renderDirectory();

    expect(screen.getByText("Showing 3 of 3 scholarships")).toBeTruthy();

    await user.click(screen.getByRole("button", { name: /Filters/ }));

    // Filter to Postgraduate via quick pill
    await user.click(screen.getByRole("button", { name: "Postgraduate (1)" }));
    expect(screen.getByText("Showing 1 of 3 scholarships")).toBeTruthy();
    expect(screen.getByText("JPA Program Ijazah Lanjutan (PIL) 2026")).toBeTruthy();
    expect(screen.queryByText("Yayasan Khazanah Global Scholarship Programme 2026")).toBeNull();

    // Filter to Pre-University via dropdown (includes multi-level PPN)
    await user.selectOptions(screen.getByLabelText("Study Level:"), "Pre-University");
    expect(screen.getByText("Showing 1 of 3 scholarships")).toBeTruthy();
    expect(screen.getByText("JPA Program Penajaan Nasional (PPN) 2026")).toBeTruthy();

    // Filter to Undergraduate via quick pill (includes both Khazanah Global and multi-level PPN)
    await user.click(screen.getByRole("button", { name: "Undergraduate (2)" }));
    expect(screen.getByText("Showing 2 of 3 scholarships")).toBeTruthy();
    expect(screen.getByText("Yayasan Khazanah Global Scholarship Programme 2026")).toBeTruthy();
    expect(screen.getByText("JPA Program Penajaan Nasional (PPN) 2026")).toBeTruthy();
    expect(screen.queryByText("JPA Program Ijazah Lanjutan (PIL) 2026")).toBeNull();

    // Clicking the active pill again resets to All Levels
    await user.click(screen.getByRole("button", { name: "Undergraduate (2)" }));
    expect(screen.getByText("Showing 3 of 3 scholarships")).toBeTruthy();
  });

  it("renders only the coverage tier status in Financial Value on cards", () => {
    renderDirectory();

    expect(screen.getByText("Full Coverage")).toBeTruthy();
    expect(screen.getByText("Full Coverage").className).not.toMatch(/success/);
    expect(screen.getByText("Convertible Loan (PBU)")).toBeTruthy();
    expect(screen.queryByText("Scholarship Coverage: Full")).toBeNull();
    expect(
      screen.queryByText("Bentuk penajaan: Pinjaman Boleh Ubah (PBU) Berasaskan Merit Akademik")
    ).toBeNull();
  });

  it("preserves a cleared search when selecting a study level after arriving via ?q=", async () => {
    const user = userEvent.setup();
    renderDirectory("/scholarships?q=Global");

    expect(screen.getByText("Showing 1 of 3 scholarships")).toBeTruthy();

    const searchInput = screen.getByPlaceholderText(
      "Search by scholarship title, sponsor, or field of study…"
    );
    await user.clear(searchInput);
    await user.click(screen.getByRole("button", { name: /Filters/ }));
    await user.click(screen.getByRole("button", { name: "Postgraduate (1)" }));

    expect((searchInput as HTMLInputElement).value).toBe("");
    expect(screen.getByText("Showing 1 of 3 scholarships")).toBeTruthy();
    expect(screen.getByText("JPA Program Ijazah Lanjutan (PIL) 2026")).toBeTruthy();
  });

  it("restores search input when navigating to the same ?q= from outside the directory", async () => {
    function NavbarSearchStub() {
      const navigate = useNavigate();
      return (
        <button type="button" onClick={() => navigate("/scholarships?q=Global")}>
          Submit Navbar Search
        </button>
      );
    }

    const user = userEvent.setup();
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={["/scholarships?q=Global&study_level=Undergraduate"]}>
          <NavbarSearchStub />
          <ScholarshipsPage />
        </MemoryRouter>
      </QueryClientProvider>
    );

    const searchInput = screen.getByPlaceholderText(
      "Search by scholarship title, sponsor, or field of study…"
    ) as HTMLInputElement;
    expect(searchInput.value).toBe("Global");

    await user.clear(searchInput);
    expect(searchInput.value).toBe("");

    await user.click(screen.getByRole("button", { name: "Submit Navbar Search" }));
    expect(searchInput.value).toBe("Global");
    expect(screen.getByText("Showing 1 of 3 scholarships")).toBeTruthy();
  });

  it("renders MYT deadline, trust metadata, freshness/status badges, and Show closed toggle", async () => {
    const user = userEvent.setup();
    mockUsePublishedScholarships.mockImplementation((_enabled = true, includeClosed = false) => ({
      data: includeClosed
        ? [
            {
              id: "sch-closed-myt",
              title: "Closed MYT Boundary Award",
              provider: "Yayasan Khazanah",
              official_portal_url: "https://yk.my/closed",
              deadline: "2026-12-21T15:59:59Z",
              deadline_type: "fixed",
              application_status: "closed",
              freshness: "uncertain" as ScholarshipRead["freshness"],
              freshness_status: "uncertain",
              application_cycle: null,
              study_levels: ["Undergraduate"],
              fields_of_study: [],
              coverage_details: null,
              last_successful_check_at: "2026-12-20T04:00:00Z",
              last_reviewed_at: "2026-12-19T08:00:00Z",
              created_at: "2026-01-01T00:00:00Z",
              updated_at: "2026-01-01T00:00:00Z",
            },
          ]
        : [
            {
              id: "sch-rolling-open",
              title: "Rolling Active Award",
              provider: "Kuok Foundation Berhad",
              official_portal_url: "https://kuokfoundation.com/award",
              deadline: null,
              deadline_type: "rolling",
              application_status: "rolling",
              freshness: "fresh" as ScholarshipRead["freshness"],
              freshness_status: "verified",
              application_cycle: "2027",
              study_levels: ["Undergraduate"],
              fields_of_study: [],
              coverage_details: null,
              last_successful_check_at: "2026-12-20T04:00:00Z",
              last_reviewed_at: "2026-12-19T08:00:00Z",
              created_at: "2026-01-01T00:00:00Z",
              updated_at: "2026-01-01T00:00:00Z",
            },
          ],
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    }));

    renderDirectory();
    expect(screen.getByText("Rolling Active Award")).toBeTruthy();
    expect(screen.getAllByText("Rolling").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("Last Checked")).toBeTruthy();
    expect(screen.getByText("Last Human Review")).toBeTruthy();

    const toggle = screen.getByLabelText("Show closed / past cycles") as HTMLInputElement;
    expect(toggle.checked).toBe(false);
    await user.click(toggle);
    expect(toggle.checked).toBe(true);
    expect(mockUsePublishedScholarships).toHaveBeenLastCalledWith(true, true);

    expect(screen.getByText("Closed MYT Boundary Award")).toBeTruthy();
    expect(screen.getByText("Closed")).toBeTruthy();
    expect(screen.getByText("Freshness uncertain")).toBeTruthy();
    expect(screen.getByText("Cycle unknown")).toBeTruthy();
    expect(screen.getByText("21 Dec 2026 MYT")).toBeTruthy();

    mockUsePublishedScholarships.mockImplementation(() => ({
      data: sampleScholarships,
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    }));
  });

  it("filters scholarships by study destination from URL query and toolbar dropdown", async () => {
    const user = userEvent.setup();
    const withDestinations: ScholarshipRead[] = [
      { ...sampleScholarships[0], study_destinations: ["Malaysia"] },
      { ...sampleScholarships[1], study_destinations: ["United Kingdom", "United States"] },
      { ...sampleScholarships[2], study_destinations: ["Malaysia", "Australia"] },
    ];
    mockUsePublishedScholarships.mockImplementation(() => ({
      data: withDestinations,
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    }));

    renderDirectory("/scholarships?destination=Malaysia");
    expect(screen.getByText("Showing 2 of 3 scholarships")).toBeTruthy();

    const destSelect = screen.getByLabelText("Filter by study destination") as HTMLSelectElement;
    expect(destSelect.value).toBe("Malaysia");

    await user.selectOptions(destSelect, "United Kingdom");
    expect(screen.getByText("Showing 1 of 3 scholarships")).toBeTruthy();

    await user.selectOptions(destSelect, "Overseas");
    expect(screen.getByText("Showing 2 of 3 scholarships")).toBeTruthy();

    await user.selectOptions(destSelect, "ALL");
    expect(screen.getByText("Showing 3 of 3 scholarships")).toBeTruthy();

    mockUsePublishedScholarships.mockImplementation(() => ({
      data: sampleScholarships,
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    }));
  });
});
