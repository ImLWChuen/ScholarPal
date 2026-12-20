import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../api/client";
import type { ScholarshipRead } from "../../types/api";
import { getStoredComparisonIds, saveStoredComparisonIds } from "../../utils/comparisonStorage";
import { useComparisonQueue } from "./useComparisonQueue";

const api = vi.hoisted(() => ({
  getPublishedScholarship: vi.fn(),
}));

vi.mock("../../api/eligibility", async () => {
  const actual = await vi.importActual<typeof import("../../api/eligibility")>(
    "../../api/eligibility"
  );
  return {
    ...actual,
    getPublishedScholarship: api.getPublishedScholarship,
  };
});

function makeScholarship(id: string): ScholarshipRead {
  return {
    id,
    title: `Scholarship ${id}`,
    provider: "Test Provider",
    official_portal_url: "https://example.test",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

function createWrapper() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
}

describe("useComparisonQueue detail verification", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("prunes only 404 IDs and preserves published-beyond-cap and 5xx IDs", async () => {
    saveStoredComparisonIds(["sch-beyond-cap", "sch-temp-503", "sch-deleted-404"]);

    api.getPublishedScholarship.mockImplementation(async (id: string) => {
      if (id === "sch-beyond-cap") return makeScholarship("sch-beyond-cap");
      if (id === "sch-temp-503") throw new ApiError(503, "Service Unavailable");
      throw new ApiError(404, "Scholarship not found");
    });

    const { result } = renderHook(
      () => useComparisonQueue([makeScholarship("sch-in-list")], false, false),
      { wrapper: createWrapper() }
    );

    await waitFor(() =>
      expect(result.current.comparisonIds).toEqual(["sch-beyond-cap", "sch-temp-503"])
    );
    expect(result.current.extraScholarshipsById["sch-beyond-cap"]?.id).toBe("sch-beyond-cap");
    expect(getStoredComparisonIds()).toEqual(["sch-beyond-cap", "sch-temp-503"]);
  });
});
