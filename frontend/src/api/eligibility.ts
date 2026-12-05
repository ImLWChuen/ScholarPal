import { apiClient } from "./client";
import type {
  EligibilityEvaluationRequest,
  EligibilityEvaluationResult,
  EligibilityWhatIfRequest,
  EligibilityWhatIfResponse,
} from "../types/api";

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
