import { apiClient, apiClientWithHeaders } from "./client";
import type {
  EligibilityEvaluationBatch,
  EligibilityEvaluationRequest,
  EligibilityEvaluationResult,
  EligibilityWhatIfRequest,
  EligibilityWhatIfResponse,
  ScholarshipRead,
} from "../types/api";

const CATALOGUE_PAGE_SIZE = 200;
const MAX_CATALOGUE_PAGES = 50;

export async function listPublishedScholarships(
  includeClosed = false,
  destination?: string
): Promise<ScholarshipRead[]> {
  const buildUrl = (offset: number) => {
    const params: string[] = [`limit=${CATALOGUE_PAGE_SIZE}`];
    if (offset > 0) params.push(`offset=${offset}`);
    if (includeClosed) params.push("include_closed=true");
    if (destination && destination.trim() && destination.trim().toUpperCase() !== "ALL") {
      params.push(`destination=${encodeURIComponent(destination.trim())}`);
    }
    return `/api/v1/scholarships?${params.join("&")}`;
  };

  const results: ScholarshipRead[] = [];
  const seenIds = new Set<string>();
  let offset = 0;
  for (let pageIndex = 0; pageIndex < MAX_CATALOGUE_PAGES; pageIndex += 1) {
    const { data: page, headers } = await apiClientWithHeaders<ScholarshipRead[]>(buildUrl(offset));
    let added = 0;
    for (const item of page) {
      if (!seenIds.has(item.id)) {
        seenIds.add(item.id);
        results.push(item);
        added += 1;
      }
    }

    const hasMoreHeader = headers?.get("x-has-more");
    const nextOffsetRaw = headers?.get("x-next-offset");
    if (hasMoreHeader !== null && hasMoreHeader !== undefined) {
      if (hasMoreHeader.toLowerCase() !== "true") {
        break;
      }
      const parsedNext = nextOffsetRaw !== null ? Number(nextOffsetRaw) : NaN;
      if (!Number.isInteger(parsedNext) || parsedNext <= offset) {
        break;
      }
      offset = parsedNext;
      continue;
    }

    if (page.length < CATALOGUE_PAGE_SIZE || added === 0) {
      break;
    }
    offset += CATALOGUE_PAGE_SIZE;
  }
  return results;
}

export async function getPublishedScholarship(scholarshipId: string): Promise<ScholarshipRead> {
  return apiClient<ScholarshipRead>(`/api/v1/scholarships/${encodeURIComponent(scholarshipId)}`);
}

export async function evaluateScholarshipEligibility(
  scholarshipId: string
): Promise<EligibilityEvaluationResult> {
  const payload: EligibilityEvaluationRequest = { scholarship_id: scholarshipId };
  return apiClient<EligibilityEvaluationResult>("/api/v1/eligibility/evaluate", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function evaluateWhatIfEligibility(
  payload: EligibilityWhatIfRequest
): Promise<EligibilityWhatIfResponse> {
  return apiClient<EligibilityWhatIfResponse>("/api/v1/eligibility/what-if", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function getSavedEligibility(): Promise<EligibilityEvaluationBatch> {
  return apiClient<EligibilityEvaluationBatch>("/api/v1/eligibility/saved");
}

export async function getPublishedEligibility(
  includeClosed = false
): Promise<EligibilityEvaluationBatch> {
  const suffix = includeClosed ? "&include_closed=true" : "";
  return apiClient<EligibilityEvaluationBatch>(`/api/v1/eligibility/published?limit=100${suffix}`);
}
