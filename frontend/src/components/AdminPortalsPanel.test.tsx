import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AdminPortalsPanel } from "./AdminPortalsPanel";
import * as adminReviewsApi from "../api/adminReviews";
import { RetrievalStatus } from "../types";

vi.mock("../api/adminReviews", async (importOriginal) => {
  const actual = await importOriginal<typeof adminReviewsApi>();
  return {
    ...actual,
    updateAdminSource: vi.fn(),
    triggerAdminSourceCrawl: vi.fn(),
    getAdminCrawlRunStatus: vi.fn(),
    manualImportUrl: vi.fn(),
    manualImportSnapshot: vi.fn(),
    manualImportPdf: vi.fn(),
    syncAdminSources: vi.fn(),
  };
});

const SAMPLE_SOURCES: adminReviewsApi.RetrievalSourceSummaryDto[] = [
  {
    source_id: "src-yayasan-khazanah",
    portal_key: "yayasan_khazanah",
    source_name: "Yayasan Khazanah",
    base_url: "https://www.yayasankhazanah.com.my",
    seed_urls: ["https://www.yayasankhazanah.com.my/scholarship-programmes"],
    spider_name: "yayasan_khazanah",
    crawl_mode: "automated",
    schedule: "0 2 * * *",
    is_active: true,
    consecutive_failures: 0,
    last_attempted_at: "2026-12-21T02:00:00Z",
    last_successful_at: "2026-12-21T02:00:00Z",
    last_outcome: "success_with_items",
    last_http_status: 200,
    last_item_count: 10,
    total_retrievals: 10,
    success_count: 10,
    failed_count: 0,
    latest_retrieved_at: "2026-12-21T02:00:00Z",
  },
  {
    source_id: "src-bnm",
    portal_key: "bnm",
    source_name: "Bank Negara Malaysia (BNM)",
    base_url: "https://www.bnm.gov.my/careers/scholarships",
    seed_urls: ["https://www.bnm.gov.my/careers/scholarships"],
    spider_name: null,
    crawl_mode: "manual_import_only",
    schedule: "0 4 * * *",
    is_active: false,
    consecutive_failures: 3,
    last_attempted_at: "2026-12-21T01:00:00Z",
    last_successful_at: null,
    last_outcome: "blocked_403",
    last_http_status: 403,
    last_error_summary: "Cloudflare HTTP 403",
    admin_notes: "Use Manual Import (HTML/PDF).",
    total_retrievals: 1,
    success_count: 0,
    failed_count: 1,
    latest_retrieved_at: "2026-12-21T01:00:00Z",
  },
];

const SAMPLE_RETRIEVALS: adminReviewsApi.RetrievalHistoryItemDto[] = [
  {
    id: "ret-1",
    source_id: "src-yayasan-khazanah",
    url: "https://www.yayasankhazanah.com.my/scholarship-programmes/global",
    status: RetrievalStatus.SUCCESS,
    outcome: "success_no_change",
    retrieval_origin: "automated_crawl",
    http_status_code: 200,
    error: null,
    content_hash: "a".repeat(64),
    cleaned_snapshot: "snapshot",
    retrieved_at: "2026-12-21T02:00:00Z",
  },
];

describe("AdminPortalsPanel (Phase 4)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it("renders source health badges, pause/resume toggle, and triggers async crawl", async () => {
    vi.mocked(adminReviewsApi.updateAdminSource).mockResolvedValueOnce({
      ...SAMPLE_SOURCES[0],
      is_active: false,
    });
    vi.mocked(adminReviewsApi.triggerAdminSourceCrawl).mockResolvedValueOnce({
      run_id: "run_abc123",
      source_id: "src-yayasan-khazanah",
      portal_key: "yayasan_khazanah",
      spider_name: "yayasan_khazanah",
      status: "running",
      started_at: "2026-12-21T03:00:00Z",
    });

    const onRefreshAll = vi.fn();
    render(
      <AdminPortalsPanel
        sources={SAMPLE_SOURCES}
        selectedSourceId="src-yayasan-khazanah"
        retrievals={SAMPLE_RETRIEVALS}
        loadingSources={false}
        loadingRetrievals={false}
        sourcesError={null}
        retrievalsError={null}
        onSelectSource={vi.fn()}
        onRefreshAll={onRefreshAll}
      />
    );

    expect(screen.getByText("Healthy")).toBeTruthy();
    expect(screen.getByText("Manual Only")).toBeTruthy();
    expect(screen.getByText("No Change")).toBeTruthy();

    // Pause Yayasan Khazanah
    fireEvent.click(screen.getByRole("button", { name: "Pause Yayasan Khazanah" }));
    await waitFor(() => {
      expect(adminReviewsApi.updateAdminSource).toHaveBeenCalledWith("src-yayasan-khazanah", {
        is_active: false,
      });
    });

    // Trigger crawl now on Yayasan Khazanah
    const runButtons = screen.getAllByRole("button", {
      name: /Run Crawl Now/i,
    }) as HTMLButtonElement[];
    expect(runButtons[0].disabled).toBe(false);
    expect(runButtons[1].disabled).toBe(true); // Manual Only BNM cannot run automated crawl
    fireEvent.click(runButtons[0]);
    await waitFor(() => {
      expect(adminReviewsApi.triggerAdminSourceCrawl).toHaveBeenCalledWith("src-yayasan-khazanah");
    });
    expect(screen.getByText(/run_abc123/i)).toBeTruthy();
  });

  it("opens Manual Import modal and submits URL and HTML snapshot imports", async () => {
    vi.mocked(adminReviewsApi.manualImportUrl).mockResolvedValueOnce({
      retrieval_id: "ret_manual_1",
      source_id: "src-bnm",
      url: "https://www.bnm.gov.my/careers/scholarships",
      outcome: "success_with_items",
      content_hash: "b".repeat(64),
      claim_status: "processed",
      created_version_ids: ["ver_1"],
      clarification_ids: [],
      extracted_chars: 420,
    });

    render(
      <AdminPortalsPanel
        sources={SAMPLE_SOURCES}
        selectedSourceId="src-bnm"
        retrievals={[]}
        loadingSources={false}
        loadingRetrievals={false}
        sourcesError={null}
        retrievalsError={null}
        onSelectSource={vi.fn()}
        onRefreshAll={vi.fn()}
      />
    );

    const importBtns = screen.getAllByRole("button", { name: /Manual Import/i });
    fireEvent.click(importBtns[1]); // BNM

    const importDialog = screen.getByRole("dialog", { name: "Manual Snapshot Import" });
    expect(importDialog.className).toContain("lg-modal-card");
    expect(importDialog.parentElement?.className).toContain("lg-modal-backdrop");
    fireEvent.click(screen.getByRole("button", { name: "Import to Review Queue" }));

    await waitFor(() => {
      expect(adminReviewsApi.manualImportUrl).toHaveBeenCalledWith("src-bnm", {
        url: "https://www.bnm.gov.my/careers/scholarships",
        title: undefined,
        application_cycle: undefined,
      });
    });
    expect(screen.getByText(/Manual import queued for review/i)).toBeTruthy();
  });

  it("opens Edit Portal modal with liquid-glass overlay, shows inline errors, and saves updates", async () => {
    vi.mocked(adminReviewsApi.updateAdminSource)
      .mockRejectedValueOnce(new Error("Invalid cron expression"))
      .mockResolvedValueOnce({ ...SAMPLE_SOURCES[0], schedule: "0 6 * * *" });

    const onRefreshAll = vi.fn();
    render(
      <AdminPortalsPanel
        sources={SAMPLE_SOURCES}
        selectedSourceId="src-yayasan-khazanah"
        retrievals={[]}
        loadingSources={false}
        loadingRetrievals={false}
        sourcesError={null}
        retrievalsError={null}
        onSelectSource={vi.fn()}
        onRefreshAll={onRefreshAll}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: "Edit settings for Yayasan Khazanah" }));
    const dialog = screen.getByRole("dialog", { name: "Edit Portal Settings" });
    expect(dialog.className).toContain("lg-modal-card");
    expect(dialog.parentElement?.className).toContain("lg-modal-backdrop");

    // Failed save surfaces inline error inside the open modal
    fireEvent.click(screen.getByRole("button", { name: "Save Settings" }));
    await screen.findByText(/Failed to save source settings/i);

    // Updating schedule and saving closes modal and refreshes list
    fireEvent.change(screen.getByLabelText("Cron Schedule (MYT, 5-field)"), {
      target: { value: "0 6 * * *" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save Settings" }));
    await waitFor(() => {
      expect(adminReviewsApi.updateAdminSource).toHaveBeenLastCalledWith("src-yayasan-khazanah", {
        schedule: "0 6 * * *",
        crawl_mode: "automated",
        admin_notes: null,
        seed_urls: ["https://www.yayasankhazanah.com.my/scholarship-programmes"],
      });
    });
    expect(onRefreshAll).toHaveBeenCalled();
  });
});
