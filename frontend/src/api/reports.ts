import { apiClient } from "./client";
import type {
  SupportReportAdminUpdate,
  SupportReportCreateRequest,
  SupportReportRead,
} from "../types/api";

const PAGE_SIZE = 100;
const MAX_PAGES = 20;

export async function listMyReports(): Promise<SupportReportRead[]> {
  const all: SupportReportRead[] = [];
  for (let pageIndex = 0; pageIndex < MAX_PAGES; pageIndex += 1) {
    const skip = pageIndex * PAGE_SIZE;
    const page = await apiClient<SupportReportRead[]>(
      `/api/v1/reports?skip=${skip}&limit=${PAGE_SIZE}`
    );
    all.push(...page);
    if (page.length < PAGE_SIZE) break;
  }
  return all;
}

export async function createSupportReport(
  payload: SupportReportCreateRequest
): Promise<SupportReportRead> {
  return apiClient<SupportReportRead>("/api/v1/reports", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function deleteMyReport(reportId: string): Promise<{ message: string }> {
  return apiClient<{ message: string }>(`/api/v1/reports/${encodeURIComponent(reportId)}`, {
    method: "DELETE",
  });
}

export async function listAdminReports(statusFilter?: string): Promise<SupportReportRead[]> {
  const params = new URLSearchParams({ limit: "200" });
  if (statusFilter && statusFilter !== "all") {
    params.set("status", statusFilter);
  }
  return apiClient<SupportReportRead[]>(`/api/v1/reports/admin?${params.toString()}`);
}

export async function updateAdminReport(
  reportId: string,
  payload: SupportReportAdminUpdate
): Promise<SupportReportRead> {
  return apiClient<SupportReportRead>(`/api/v1/reports/admin/${encodeURIComponent(reportId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}
