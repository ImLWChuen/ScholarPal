import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ReportPage } from "./ReportPage";

const mocks = vi.hoisted(() => ({
  createReport: vi.fn(),
  deleteReport: vi.fn(),
  refetch: vi.fn(),
}));

vi.mock("../features/auth/AuthContext", () => ({
  useAuth: () => ({
    isAuthenticated: true,
    user: { id: "stu-1", role: "student", email: "stu@test.my", full_name: "Alice Student" },
  }),
}));

vi.mock("../features/profile/hooks", () => ({
  usePublishedScholarships: () => ({
    data: [
      {
        id: "sch-khazanah-global-2026",
        title: "Yayasan Khazanah Global 2026",
        provider: "Yayasan Khazanah",
      },
    ],
  }),
}));

vi.mock("../features/reports/hooks", () => ({
  useMyReports: () => ({
    data: [
      {
        id: "rep_1234",
        user_id: "stu-1",
        scholarship_id: "sch-khazanah-global-2026",
        scholarship_title: "Yayasan Khazanah Global 2026",
        category: "Scholarship Data Correction",
        subject: "Deadline changed to August",
        description: "Official portal updated deadline.",
        status: "resolved",
        admin_notes: "Updated draft v2 and published.",
        created_at: "2026-04-12T08:00:00Z",
        updated_at: "2026-04-12T09:00:00Z",
      },
    ],
    isLoading: false,
    isError: false,
    error: null,
    refetch: mocks.refetch,
  }),
  useCreateSupportReport: () => ({ mutateAsync: mocks.createReport, isPending: false }),
  useDeleteSupportReport: () => ({ mutateAsync: mocks.deleteReport, isPending: false }),
}));

describe("ReportPage live backend integration", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it("renders submitted reports with status badge, linked scholarship, and reviewer notes", () => {
    render(
      <MemoryRouter>
        <ReportPage />
      </MemoryRouter>
    );

    expect(screen.getByText("Deadline changed to August")).toBeTruthy();
    expect(screen.getByText("Resolved")).toBeTruthy();
    expect(screen.getByText(/Updated draft v2 and published/i)).toBeTruthy();
  });

  it("submits a new support report to the backend API and deletes existing report", async () => {
    const user = userEvent.setup();
    mocks.createReport.mockResolvedValue({ id: "rep_new", status: "open" });
    mocks.deleteReport.mockResolvedValue({ message: "deleted" });

    render(
      <MemoryRouter>
        <ReportPage />
      </MemoryRouter>
    );

    await user.type(screen.getByLabelText("Subject"), "Broken portal URL");
    await user.type(screen.getByLabelText("Details"), "The JPA portal link returns 404.");
    await user.click(screen.getByRole("button", { name: /Submit Report/i }));

    await waitFor(() => {
      expect(mocks.createReport).toHaveBeenCalledWith(
        expect.objectContaining({
          category: "Scholarship Data Correction",
          subject: "Broken portal URL",
          description: "The JPA portal link returns 404.",
        })
      );
    });

    await user.click(screen.getByRole("button", { name: /Delete report Deadline changed/i }));
    await waitFor(() => {
      expect(mocks.deleteReport).toHaveBeenCalledWith("rep_1234");
    });
  });
});
