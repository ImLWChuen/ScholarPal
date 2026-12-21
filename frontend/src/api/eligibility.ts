import { apiClient } from "./client";
import type {
  EligibilityEvaluationBatch,
  EligibilityEvaluationRequest,
  EligibilityEvaluationResult,
  EligibilityWhatIfRequest,
  EligibilityWhatIfResponse,
  ScholarshipRead,
} from "../types/api";

export async function listPublishedScholarships(
  includeClosed = false
): Promise<ScholarshipRead[]> {
  const suffix = includeClosed ? "&include_closed=true" : "";
  return apiClient<ScholarshipRead[]>(`/api/v1/scholarships?limit=200${suffix}`);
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
