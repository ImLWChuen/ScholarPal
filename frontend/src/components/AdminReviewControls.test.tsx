import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  AdminTriageBar,
  EvidenceOverrideControl,
  PastDeadlinePublishGuard,
  ReextractProviderControl,
  VersionDiffPanel,
  VersionLifecyclePanel,
} from "./AdminReviewControls";
import * as adminReviewsApi from "../api/adminReviews";
import { EvidenceLabel, VersionStatus } from "../types";

vi.mock("../api/adminReviews", async (importOriginal) => {
  const actual = await importOriginal<typeof adminReviewsApi>();
  return {
    ...actual,
    overrideEvidenceCheck: vi.fn(),
    getAdminVersionDiff: vi.fn(),
    archiveAdminVersion: vi.fn(),
    cloneAdminVersionToDraft: vi.fn(),
    listScholarshipVersionHistory: vi.fn(),
    rollbackAdminVersion: vi.fn(),
  };
});

describe("AdminReviewControls (Phase 5)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it("renders triage filter tabs, keyword search, and source dropdown", () => {
    const onStatus = vi.fn();
    const onSearch = vi.fn();
    const onSource = vi.fn();

    render(
      <AdminTriageBar
        activeStatus="draft"
        searchQuery=""
        selectedSourceId=""
        sources={[
          {
            source_id: "src-yk",
            source_name: "Yayasan Khazanah",
            base_url: "https://www.yayasankhazanah.com.my",
            is_active: true,
            total_retrievals: 5,
            success_count: 5,
            failed_count: 0,
            latest_retrieved_at: null,
          },
        ]}
        onStatusChange={onStatus}
        onSearchChange={onSearch}
        onSourceChange={onSource}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: "Drafts" }));
    expect(onStatus).toHaveBeenCalledWith("draft");

    fireEvent.click(screen.getByRole("button", { name: "AI Unavailable" }));
    expect(onStatus).toHaveBeenCalledWith("ai_pending");

    fireEvent.click(screen.getByRole("button", { name: "Needs Clarification" }));
    expect(onStatus).toHaveBeenCalledWith("needs_clarification");

    fireEvent.click(screen.getByRole("button", { name: "Deadline Passed" }));
    expect(onStatus).toHaveBeenCalledWith("deadline_passed");

    fireEvent.change(screen.getByLabelText("Search review queue"), {
      target: { value: "Khazanah" },
    });
    expect(onSearch).toHaveBeenCalledWith("Khazanah");

    fireEvent.change(screen.getByLabelText("Filter by source portal"), {
      target: { value: "src-yk" },
    });
    expect(onSource).toHaveBeenCalledWith("src-yk");
  });

  it("renders System One model ID, probabilities, template explanation, and submits evidence override", async () => {
    vi.mocked(adminReviewsApi.overrideEvidenceCheck).mockResolvedValueOnce({
      id: "ver-1",
    } as adminReviewsApi.AdminReviewDetailDto);

    const onUpdated = vi.fn();
    render(
      <EvidenceOverrideControl
        versionId="ver-1"
        editable={true}
        insight={{
          requirement_id: "req-1",
          check_id: "chk-1",
          jev_label: EvidenceLabel.CONTRADICTED,
          confidence: 0.91,
          probabilities: { supported: 0.05, contradicted: 0.91, unclear: 0.04 },
          model_id: "system-one-2026-09",
          explanation: "TypeSafe System One (system-one-2026-09) flagged a potential contradiction.",
          evidence_excerpt: "Minimum CGPA 3.50",
          admin_verdict: null,
          admin_notes: null,
          excerpt_location: null,
          numeric_precheck: null,
        }}
        onUpdated={onUpdated}
      />
    );

    expect(screen.getByText("Model: system-one-2026-09")).toBeTruthy();
    expect(screen.getByText(/P\(sup=5%, con=91%, unc=4%\)/)).toBeTruthy();
    expect(screen.getByText(/flagged a potential contradiction/i)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /Override Verdict/i }));
    // Blank rationale blocked client-side before API call
    fireEvent.click(screen.getByRole("button", { name: "Save Override" }));
    expect(screen.getByText(/at least 3 characters/i)).toBeTruthy();
    expect(adminReviewsApi.overrideEvidenceCheck).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("Override rationale notes"), {
      target: { value: "Verified directly on PDF page 2." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save Override" }));

    await waitFor(() => {
      expect(adminReviewsApi.overrideEvidenceCheck).toHaveBeenCalledWith("ver-1", "chk-1", {
        admin_verdict: EvidenceLabel.SUPPORTED,
        admin_notes: "Verified directly on PDF page 2.",
      });
    });
    expect(onUpdated).toHaveBeenCalled();
  });

  it("renders DEADLINE PASSED guard checkbox + reason and supports re-extract provider selector", () => {
    const onAllow = vi.fn();
    const onReason = vi.fn();
    const onReextract = vi.fn();

    render(
      <>
        <PastDeadlinePublishGuard
          deadlinePassed={true}
          isPastCycle={false}
          allowOverride={true}
          overrideReason=""
          onAllowOverrideChange={onAllow}
          onOverrideReasonChange={onReason}
        />
        <ReextractProviderControl
          retrievalId="ret-99"
          busy={false}
          onReextract={onReextract}
        />
      </>
    );

    expect(screen.getByText(/DEADLINE PASSED/i)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Past-deadline publish override reason"), {
      target: { value: "Publishing 2026 cycle for archive reference" },
    });
    expect(onReason).toHaveBeenCalledWith("Publishing 2026 cycle for archive reference");

    fireEvent.change(screen.getByLabelText("Re-extract provider"), {
      target: { value: "offline" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Re-extract/i }));
    expect(onReextract).toHaveBeenCalledWith("ret-99", "offline");
  });

  it("loads version diff and executes archive and safe rollback actions", async () => {
    vi.mocked(adminReviewsApi.getAdminVersionDiff).mockResolvedValueOnce({
      candidate_version_id: "ver-2",
      scholarship_id: "sch-1",
      baseline_version_id: "ver-1",
      baseline_cycle: "2026",
      baseline_version_number: 1,
      field_changes: [{ field: "deadline", before: "2026-05-01", after: "2027-05-01" }],
      requirements_added: [{ type: "academic_cgpa" }],
      requirements_removed: [],
      requirements_changed: [],
      documents_added: [{ name: "Offer Letter" }],
      documents_removed: [],
      documents_changed: [],
      conflict_warnings: [],
    });
    vi.mocked(adminReviewsApi.cloneAdminVersionToDraft).mockResolvedValueOnce({
      id: "ver-3",
      version_number: 3,
      title: "Sample Scholarship",
    } as adminReviewsApi.AdminReviewDetailDto);
    vi.mocked(adminReviewsApi.archiveAdminVersion).mockResolvedValueOnce({
      id: "ver-2",
      version_number: 2,
    } as adminReviewsApi.AdminReviewDetailDto);
    vi.mocked(adminReviewsApi.listScholarshipVersionHistory).mockResolvedValueOnce([
      {
        version_id: "ver-1",
        scholarship_id: "sch-1",
        application_cycle: "2026",
        version_number: 1,
        title: "Old Version",
        status: VersionStatus.ARCHIVED,
        deadline: null,
        approved_by: "adm-1",
        approved_at: "2026-01-01T00:00:00Z",
        parent_version_id: null,
        created_at: "2026-01-01T00:00:00Z",
      },
    ]);
    vi.mocked(adminReviewsApi.rollbackAdminVersion).mockResolvedValueOnce({
      id: "ver-3",
      version_number: 3,
    } as adminReviewsApi.AdminReviewDetailDto);

    const onChanged = vi.fn();
    render(
      <>
        <VersionDiffPanel versionId="ver-2" />
        <VersionLifecyclePanel
          scholarshipId="sch-1"
          currentVersionId="ver-2"
          currentStatus="approved"
          onVersionChanged={onChanged}
        />
      </>
    );

    await waitFor(() => {
      expect(screen.getByText(/Diff vs Live Baseline/i)).toBeTruthy();
      expect(screen.getByText(/\+ 1 requirement\(s\) added/i)).toBeTruthy();
      expect(screen.getByText(/\+ 1 document\(s\) added/i)).toBeTruthy();
    });

    fireEvent.click(screen.getByRole("button", { name: /Edit Published/i }));
    await waitFor(() => {
      expect(adminReviewsApi.cloneAdminVersionToDraft).toHaveBeenCalledWith(
        "ver-2",
        "Edit published version"
      );
      expect(onChanged).toHaveBeenCalledWith(
        expect.objectContaining({ id: "ver-3", version_number: 3 }),
        "edit"
      );
    });

    fireEvent.click(screen.getByRole("button", { name: /Archive \/ Close/i }));
    await waitFor(() => {
      expect(adminReviewsApi.archiveAdminVersion).toHaveBeenCalledWith(
        "ver-2",
        "Archived via Admin Console"
      );
    });

    fireEvent.click(screen.getByRole("button", { name: /Version History & Rollback/i }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Rollback to Draft/i })).toBeTruthy();
    });
    fireEvent.click(screen.getByRole("button", { name: /Rollback to Draft/i }));
    await waitFor(() => {
      expect(adminReviewsApi.rollbackAdminVersion).toHaveBeenCalledWith(
        "ver-1",
        "Safe rollback draft created from version history"
      );
    });
  });
});
