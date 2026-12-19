import { apiClient } from "./client";
import { EvidenceLabel, FreshnessStatus, RetrievalStatus, VersionStatus } from "../types";

export type AdminReviewDecision = "approve" | "reject" | "defer";

export interface AdminReviewAuditEntryDto {
  id: string;
  actor_id: string | null;
  action: string;
  entity_type: string;
  entity_id: string;
  changes: Record<string, unknown> | null;
  ip_address: string | null;
  timestamp: string;
}

export interface AdminReviewRequirementDto {
  id: string;
  scholarship_version_id: string;
  type: string;
  operator: string;
  value: unknown;
  is_mandatory: boolean;
  source_excerpt: string | null;
  is_subjective: boolean;
  created_at: string;
}

export interface AdminReviewDocumentDto {
  id: string;
  scholarship_version_id: string;
  name: string;
  description: string | null;
  is_mandatory: boolean;
  format_instructions: string | null;
  created_at: string;
}

export interface AdminReviewEvidenceCheckDto {
  id: string;
  scholarship_version_id: string;
  requirement_id: string | null;
  retrieval_id: string | null;
  jev_label: EvidenceLabel;
  probabilities: Record<string, number>;
  confidence: number;
  evidence_excerpt: string | null;
  admin_verdict: string | null;
  admin_notes: string | null;
  created_at: string;
}

export interface AdminReviewQueueItemDto {
  id: string;
  version_id: string | null;
  clarification_id?: string | null;
  scholarship_id: string;
  retrieval_id: string | null;
  version_number: number | null;
  title: string;
  provider: string;
  application_cycle: string | null;
  official_portal_url: string;
  deadline: string | null;
  review_status: VersionStatus | string;
  freshness: FreshnessStatus | string;
  retrieved_at: string | null;
  retrieval_status: RetrievalStatus | string | null;
  evidence_check_count: number;
  latest_jev_verdict: EvidenceLabel | null;
  approved_by: string | null;
  approved_at: string | null;
  created_at: string;
}

export interface ExcerptLocationDto {
  status: string;
  match_type: string | null;
  score: number | null;
  start: number | null;
  end: number | null;
  matched_text: string | null;
  context: string | null;
  warnings: string[];
}

export interface NumericPrecheckDto {
  verdict: EvidenceLabel | null;
  confidence: number;
  reason_code: string;
  qualifiers: string[];
  explanation: string;
}

export type RequirementVerificationInsightDto = Pick<AdminReviewEvidenceCheckDto,
  "evidence_excerpt" | "admin_notes"> & {
  requirement_id: string;
  admin_verdict: EvidenceLabel | null;
  jev_label: EvidenceLabel | null;
  probabilities: Record<string,number> | null;
  confidence: number | null;
  excerpt_location: ExcerptLocationDto | null;
  numeric_precheck: NumericPrecheckDto | null;
};

export type DraftRequirementPatchDto = Omit<AdminReviewRequirementDto,
  "id" | "created_at" | "scholarship_version_id"> & {id?: string};
export type DraftRequiredDocumentPatchDto = Omit<AdminReviewDocumentDto,
  "id" | "created_at" | "scholarship_version_id"> & {id?: string};

export interface AdminReviewDraftUpdateRequestDto {
  title?: string;
  application_cycle?: string;
  description?: string;
  deadline?: string;
  clear_deadline?: boolean;
  coverage_details?: Record<string,unknown>;
  expected_revision?: string;
  expected_status?: VersionStatus;
  notes?: string;
  requirements?: DraftRequirementPatchDto[];
  required_documents?: DraftRequiredDocumentPatchDto[];
}

export function updateAdminReviewDraft(versionId: string, payload: AdminReviewDraftUpdateRequestDto) {
  return apiClient<AdminReviewDetailDto>(`/api/v1/admin/reviews/${encodeURIComponent(versionId)}`,
    {method:"PATCH", body:JSON.stringify(payload)});
}

export function reverifyAdminReview(versionId: string) {
  return apiClient<AdminReviewDetailDto>(`/api/v1/admin/reviews/${encodeURIComponent(versionId)}/reverify`,
    {method:"POST"});
}

export interface AdminReviewDetailDto extends AdminReviewQueueItemDto {
  content_revision?: string | null;
  description: string | null;
  coverage_details: Record<string, unknown> | null;
  raw_extracted_data: Record<string, unknown> | null;
  retrieval_error: string | null;
  content_hash: string | null;
  cleaned_snapshot: string | null;
  requirements: AdminReviewRequirementDto[];
  required_documents: AdminReviewDocumentDto[];
  evidence_checks: AdminReviewEvidenceCheckDto[];
  clarification_notes: string[];
  requirement_verifications: RequirementVerificationInsightDto[];
  audit_history: AdminReviewAuditEntryDto[];
}

export interface AdminReviewDecisionRequestDto {
  decision: AdminReviewDecision;
  notes?: string | null;
  expected_revision?: string;
  expected_status?: VersionStatus | null;
}

export interface AdminReviewDecisionResponseDto {
  version_id: string;
  scholarship_id: string;
  previous_status: VersionStatus;
  review_status: VersionStatus;
  decision: AdminReviewDecision;
  approved_by: string | null;
  approved_at: string | null;
  audit_log_id: string;
  decided_at: string;
  notes: string | null;
}

export interface RetrievalHistoryItemDto {
  id: string;
  source_id: string;
  url: string;
  status: RetrievalStatus | string;
  http_status_code: number | null;
  error: string | null;
  content_hash: string | null;
  cleaned_snapshot: string | null;
  retrieved_at: string;
}

export interface RetrievalSourceSummaryDto {
  source_id: string;
  source_name: string;
  base_url: string;
  is_active: boolean;
  total_retrievals: number;
  success_count: number;
  failed_count: number;
  latest_retrieved_at: string | null;
}

export async function listAdminReviews(params?: {
  status?: VersionStatus | "needs_clarification" | "all";
  provider?: string;
  skip?: number;
  limit?: number;
}): Promise<AdminReviewQueueItemDto[]> {
  const search = new URLSearchParams();
  if (params?.status === "all") {
    search.set("include_reviewed", "true");
  } else if (params?.status) {
    search.set("status", params.status);
  }
  if (params?.provider) {
    search.set("provider", params.provider);
  }
  if (params?.skip !== undefined) {
    search.set("skip", String(params.skip));
  }
  if (params?.limit !== undefined) {
    search.set("limit", String(params.limit));
  }
  const qs = search.toString();
  return apiClient<AdminReviewQueueItemDto[]>(
    `/api/v1/admin/reviews${qs ? `?${qs}` : ""}`
  );
}

export async function getAdminReviewDetail(
  versionId: string
): Promise<AdminReviewDetailDto> {
  return apiClient<AdminReviewDetailDto>(
    `/api/v1/admin/reviews/${encodeURIComponent(versionId)}`
  );
}

export async function submitAdminReviewDecision(
  versionId: string,
  payload: AdminReviewDecisionRequestDto
): Promise<AdminReviewDecisionResponseDto> {
  return apiClient<AdminReviewDecisionResponseDto>(
    `/api/v1/admin/reviews/${encodeURIComponent(versionId)}/decision`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function listRetrievalSources(): Promise<RetrievalSourceSummaryDto[]> {
  return apiClient<RetrievalSourceSummaryDto[]>("/api/v1/ingestion/sources");
}

export async function listRetrievalHistory(params?: {
  source_id?: string;
  skip?: number;
  limit?: number;
}): Promise<RetrievalHistoryItemDto[]> {
  const search = new URLSearchParams();
  if (params?.source_id) {
    search.set("source_id", params.source_id);
  }
  if (params?.skip !== undefined) {
    search.set("skip", String(params.skip));
  }
  search.set("limit", String(params?.limit ?? 15));
  return apiClient<RetrievalHistoryItemDto[]>(`/api/v1/ingestion/retrievals?${search.toString()}`);
}

export async function dismissAdminClarification(
  clarificationId: string,
  notes?: string
): Promise<{
  clarification_id: string;
  previous_status: string;
  review_status: string;
  audit_log_id: string;
  decided_at: string;
  notes: string;
}> {
  const qs = notes?.trim() ? `?notes=${encodeURIComponent(notes.trim())}` : "";
  return apiClient(
    `/api/v1/admin/reviews/clarifications/${encodeURIComponent(clarificationId)}/dismiss${qs}`,
    { method: "POST" }
  );
}
