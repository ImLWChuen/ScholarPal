import { ApiError, apiClient } from "./client";
import type {
  ComparisonAddItemRequest,
  ComparisonBoardReplaceRequest,
  ComparisonBoardResponse,
  ComparisonItemRef,
  ComparisonMatrixRequest,
  ComparisonMatrixResponse,
} from "../types/api";

export interface ComparisonCostParams {
  estimated_annual_cost?: number | null;
  cost_currency?: string;
}

export interface ComparisonSlotSummary {
  item_type: "scholarship" | "award_offer";
  item_id: string;
  title: string;
  provider: string;
}

export interface ComparisonConflictDetail {
  code: "comparison_limit_reached" | "item_already_in_comparison" | string;
  message: string;
  max_items?: number;
  current_items?: ComparisonSlotSummary[];
}

export function extractComparisonConflict(err: unknown): ComparisonConflictDetail | null {
  if (!(err instanceof ApiError) || err.status !== 409) return null;
  const details = err.details as { detail?: ComparisonConflictDetail | string } | undefined;
  if (details?.detail && typeof details.detail === "object" && "code" in details.detail) {
    return details.detail;
  }
  return null;
}

function buildCostQuery(cost?: ComparisonCostParams): string {
  if (!cost) return "";
  const params = new URLSearchParams();
  if (
    cost.estimated_annual_cost !== undefined &&
    cost.estimated_annual_cost !== null &&
    Number.isFinite(cost.estimated_annual_cost)
  ) {
    params.set("estimated_annual_cost", String(cost.estimated_annual_cost));
  }
  if (cost.cost_currency && cost.cost_currency.trim().length === 3) {
    params.set("cost_currency", cost.cost_currency.trim().toUpperCase());
  }
  const qs = params.toString();
  return qs ? `?${qs}` : "";
}

export async function getCurrentComparisonBoard(
  cost?: ComparisonCostParams
): Promise<ComparisonBoardResponse> {
  return apiClient<ComparisonBoardResponse>(`/api/v1/comparisons/current${buildCostQuery(cost)}`);
}

export async function replaceComparisonBoard(
  payload: ComparisonBoardReplaceRequest
): Promise<ComparisonBoardResponse> {
  return apiClient<ComparisonBoardResponse>("/api/v1/comparisons/current", {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export async function addComparisonBoardItem(
  payload: ComparisonAddItemRequest
): Promise<ComparisonBoardResponse> {
  return apiClient<ComparisonBoardResponse>("/api/v1/comparisons/current/items", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function removeComparisonBoardItem(
  itemType: ComparisonItemRef["item_type"],
  itemId: string,
  cost?: ComparisonCostParams
): Promise<ComparisonBoardResponse> {
  return apiClient<ComparisonBoardResponse>(
    `/api/v1/comparisons/current/items/${encodeURIComponent(itemType)}/${encodeURIComponent(itemId)}${buildCostQuery(cost)}`,
    { method: "DELETE" }
  );
}

export async function calculateComparisonMatrix(
  payload: ComparisonMatrixRequest
): Promise<ComparisonMatrixResponse> {
  return apiClient<ComparisonMatrixResponse>("/api/v1/comparisons/matrix", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
