import { apiClient } from "./client";
import { EvidenceLabel, FreshnessStatus, RetrievalStatus, VersionStatus } from "../types";

export type AdminReviewDecision = "approve" | "reject" | "defer";
export type ReextractProvider = "auto" | "gemini" | "ollama" | "offline";
export type AdminTriageStatus =
  | "pending_review"
  | "ai_pending"
  | "conflicts"
  | "deferred"
  | "published"
  | "approved"
  | "rejected"
  | "archived"
  | "freshness_uncertain"
  | "deadline_passed"
  | "needs_clarification"
  | "draft"
  | "pending"
  | "all";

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
  study_level_scope?: string[] | null;
  confidence?: string | null;
  uncertainty_note?: string | null;
  created_at: string;
}

export interface SourceDocumentDto {
  doc_id: string;
  source_type: string;
  url: string;
  title?: string | null;
  http_status?: number | null;
  content_hash?: string | null;
  char_start?: number | null;
  char_end?: number | null;
  warnings?: string[];
}

export interface CrossSourceConflictSideDto {
  doc_id?: string | null;
  source_type?: string | null;
  url?: string | null;
  content_hash?: string | null;
  operator?: string | null;
  value?: unknown;
  source_excerpt?: string | null;
}

export interface CrossSourceConflictDetailsDto {
  requirement_type?: string | null;
  study_level_scope?: string[] | null;
  higher_precedence?: CrossSourceConflictSideDto | null;
  lower_precedence?: CrossSourceConflictSideDto | null;
}

export interface AdminReviewDocumentDto {
  id: string;
  scholarship_version_id: string;
  name: string;
  description: string | null;
  is_mandatory: boolean;
  format_instructions: string | null;
  study_level_scope?: string[] | null;
  source_doc_id?: string | null;
  source_url?: string | null;
  source_type?: string | null;
  source_doc_hash?: string | null;
  created_at: string;
}

export interface ExtractionWarningDto {
  code: string;
  severity: "warning" | "error" | "info" | string;
  field?: string | null;
  message: string;
  details?: CrossSourceConflictDetailsDto | Record<string, unknown> | null;
}

export interface FieldRestrictionsDto {
  eligible_fields?: string[];
  excluded_fields?: string[];
  excluded_applies_to_levels?: string[];
  exception_note?: string | null;
  source_excerpt?: string | null;
}

export interface CycleWindowDto {
  study_levels?: string[];
  window_text: string;
  open_date?: string | null;
  deadline?: string | null;
  source_excerpt?: string | null;
}

export interface RetrievalReextractResponseDto {
  retrieval_id: string;
  status: string;
  version_id: string | null;
  scholarship_id: string | null;
  application_cycle: string | null;
  cycle_status: string | null;
  requirements_count: number;
  required_documents_count: number;
  evidence_checks_count: number;
  supported_checks_count: number;
  clarification_id: string | null;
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
  source_doc_id?: string | null;
  source_url?: string | null;
  source_type?: string | null;
  source_doc_hash?: string | null;
  provider_name?: string | null;
  model_id?: string | null;
  explanation?: string | null;
  admin_verdict: string | null;
  admin_notes: string | null;
  created_at: string;
}

export interface AdminReviewQueueItemDto {
  id: string;
  version_id: string | null;
  clarification_id?: string | null;
  clarification_reason?: string | null;
  admin_notes?: string | null;
  scholarship_id: string;
  source_id?: string | null;
  retrieval_id: string | null;
  version_number: number | null;
  title: string;
  provider: string;
  application_cycle: string | null;
  official_portal_url: string;
  deadline: string | null;
  deadline_type?: string;
  effective_application_status?: string;
  deadline_passed?: boolean;
  is_past_cycle?: boolean;
  deadline_missing?: boolean;
  review_status: VersionStatus | string;
  ai_verification_status?: "verified" | "ai_pending" | "deterministic_only" | string;
  has_conflicts?: boolean;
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

export type RequirementVerificationInsightDto = Pick<
  AdminReviewEvidenceCheckDto,
  | "evidence_excerpt"
  | "admin_notes"
  | "source_doc_id"
  | "source_url"
  | "source_type"
  | "source_doc_hash"
  | "provider_name"
  | "model_id"
  | "explanation"
> & {
  requirement_id: string;
  check_id?: string | null;
  admin_verdict: EvidenceLabel | null;
  jev_label: EvidenceLabel | null;
  probabilities: Record<string, number> | null;
  confidence: number | null;
  excerpt_location: ExcerptLocationDto | null;
  numeric_precheck: NumericPrecheckDto | null;
};

export type DraftRequirementPatchDto = Omit<AdminReviewRequirementDto,
  "id" | "created_at" | "scholarship_version_id"> & {id?: string};
export type DraftRequiredDocumentPatchDto = Omit<AdminReviewDocumentDto,
  "id" | "created_at" | "scholarship_version_id"> & {id?: string};

export interface AdminAttachedSourceDocumentDto {
  filename: string;
  source_type: string;
  content_hash: string;
  cleaned_text: string;
}

export interface AdminCoverageDetailsPatchDto {
  summary?: string | null;
  tuition?: string | null;
  monthly_allowance?: number | null;
  monthly_stipend?: number | null;
  currency?: string | null;
  other_benefits?: string[];
  bond_required?: boolean | null;
  bond_years?: number | null;
  bond_summary?: string | null;
  notes?: string | null;
}

export interface AdminFileExtractionPreviewDto {
  filename: string;
  source_type: string;
  content_hash: string;
  extracted_chars: number;
  provider_used: string;
  title?: string | null;
  application_cycle?: string | null;
  description?: string | null;
  deadline?: string | null;
  coverage_details?: AdminCoverageDetailsPatchDto | null;
  study_destinations?: string[];
  field_restrictions?: Record<string, unknown> | null;
  requirements: DraftRequirementPatchDto[];
  required_documents: DraftRequiredDocumentPatchDto[];
  warnings: string[];
  cleaned_text: string;
}

interface AdminDraftContentFieldsDto {
  clear_deadline?: boolean;
  coverage_details?: AdminCoverageDetailsPatchDto | Record<string, unknown>;
  study_destinations?: string[];
  field_restrictions?: Record<string, unknown>;
  requirements?: DraftRequirementPatchDto[];
  required_documents?: DraftRequiredDocumentPatchDto[];
  attached_document?: AdminAttachedSourceDocumentDto | null;
  attached_documents?: AdminAttachedSourceDocumentDto[];
}

export interface AdminReviewDraftUpdateRequestDto extends AdminDraftContentFieldsDto {
  title?: string;
  application_cycle?: string;
  description?: string;
  deadline?: string;
  expected_revision?: string;
  expected_status?: VersionStatus;
  notes?: string;
}

export interface AdminClarificationPromoteRequestDto extends AdminDraftContentFieldsDto {
  application_cycle: string;
  title?: string | null;
  description?: string | null;
  deadline?: string | null;
  deadline_type?: "fixed" | "rolling" | "unknown" | null;
  field_restrictions?: Record<string, unknown>;
  notes?: string | null;
}

export function extractAdminReviewFile(
  file: File,
  options?: {
    provider?: ReextractProvider;
    defaultProvider?: string | null;
    reviewId?: string | null;
  }
): Promise<AdminFileExtractionPreviewDto> {
  const form = new FormData();
  form.append("file", file);
  form.append("provider", options?.provider ?? "auto");
  if (options?.defaultProvider) form.append("default_provider", options.defaultProvider);
  if (options?.reviewId) form.append("review_id", options.reviewId);
  return apiClient<AdminFileExtractionPreviewDto>("/api/v1/admin/reviews/extract-file", {
    method: "POST",
    body: form,
  });
}

export function promoteAdminClarification(
  clarificationId: string,
  payload: AdminClarificationPromoteRequestDto
): Promise<AdminReviewDetailDto> {
  return apiClient<AdminReviewDetailDto>(
    `/api/v1/admin/reviews/clarifications/${encodeURIComponent(clarificationId)}/promote`,
    { method: "POST", body: JSON.stringify(payload) }
  );
}

export function updateAdminReviewDraft(versionId: string, payload: AdminReviewDraftUpdateRequestDto) {
  return apiClient<AdminReviewDetailDto>(`/api/v1/admin/reviews/${encodeURIComponent(versionId)}`,
    {method:"PATCH", body:JSON.stringify(payload)});
}

export function reverifyAdminReview(versionId: string) {
  return apiClient<AdminReviewDetailDto>(`/api/v1/admin/reviews/${encodeURIComponent(versionId)}/reverify`,
    {method:"POST"});
}

export function reextractAdminRetrieval(
  retrievalId: string,
  force = true,
  provider: ReextractProvider = "auto"
) {
  return apiClient<RetrievalReextractResponseDto>(
    `/api/v1/admin/retrievals/${encodeURIComponent(retrievalId)}/reextract?force=${
      force ? "true" : "false"
    }&provider=${encodeURIComponent(provider)}`,
    { method: "POST" }
  );
}

export interface AdminEvidenceOverrideRequestDto {
  admin_verdict: EvidenceLabel;
  admin_notes: string;
}

export interface AdminVersionDiffFieldChangeDto {
  field: string;
  before: unknown;
  after: unknown;
}

export interface AdminVersionDiffDto {
  candidate_version_id: string;
  scholarship_id: string;
  baseline_version_id: string | null;
  baseline_cycle: string | null;
  baseline_version_number: number | null;
  field_changes: AdminVersionDiffFieldChangeDto[];
  requirements_added: Record<string, unknown>[];
  requirements_removed: Record<string, unknown>[];
  requirements_changed: { before: Record<string, unknown>; after: Record<string, unknown> }[];
  documents_added: Record<string, unknown>[];
  documents_removed: Record<string, unknown>[];
  documents_changed: { before: Record<string, unknown>; after: Record<string, unknown> }[];
  conflict_warnings: ExtractionWarningDto[];
}

export interface AdminVersionHistoryItemDto {
  version_id: string;
  scholarship_id: string;
  application_cycle: string;
  version_number: number;
  title: string;
  status: VersionStatus;
  ai_verification_status?: string;
  deadline: string | null;
  approved_by: string | null;
  approved_at: string | null;
  parent_version_id: string | null;
  created_at: string;
}

export function overrideEvidenceCheck(
  versionId: string,
  checkId: string,
  payload: AdminEvidenceOverrideRequestDto
) {
  return apiClient<AdminReviewDetailDto>(
    `/api/v1/admin/reviews/${encodeURIComponent(versionId)}/evidence-checks/${encodeURIComponent(
      checkId
    )}/override`,
    { method: "POST", body: JSON.stringify(payload) }
  );
}

export function getAdminVersionDiff(versionId: string) {
  return apiClient<AdminVersionDiffDto>(
    `/api/v1/admin/reviews/${encodeURIComponent(versionId)}/diff`
  );
}

export function cloneAdminVersionToDraft(versionId: string, notes?: string) {
  return apiClient<AdminReviewDetailDto>(
    `/api/v1/admin/reviews/${encodeURIComponent(versionId)}/clone-draft`,
    { method: "POST", body: JSON.stringify({ notes: notes || null }) }
  );
}

export function archiveAdminVersion(versionId: string, notes?: string) {
  return apiClient<AdminReviewDetailDto>(
    `/api/v1/admin/reviews/${encodeURIComponent(versionId)}/archive`,
    { method: "POST", body: JSON.stringify({ notes: notes || null }) }
  );
}

export function listScholarshipVersionHistory(scholarshipId: string) {
  return apiClient<AdminVersionHistoryItemDto[]>(
    `/api/v1/admin/reviews/scholarships/${encodeURIComponent(scholarshipId)}/versions`
  );
}

export function rollbackAdminVersion(versionId: string, notes?: string) {
  return apiClient<AdminReviewDetailDto>(
    `/api/v1/admin/reviews/${encodeURIComponent(versionId)}/rollback`,
    { method: "POST", body: JSON.stringify({ notes: notes || null }) }
  );
}

export interface AdminReviewDetailDto extends AdminReviewQueueItemDto {
  content_revision?: string | null;
  description: string | null;
  cycle_status?: string | null;
  cycle_windows?: CycleWindowDto[] | null;
  coverage_details: Record<string, unknown> | null;
  field_restrictions?: FieldRestrictionsDto | null;
  study_destinations?: string[] | null;
  approved_universities?: string[] | null;
  extraction_warnings?: ExtractionWarningDto[] | null;
  raw_extracted_data: Record<string, unknown> | null;
  retrieval_error: string | null;
  content_hash: string | null;
  cleaned_snapshot: string | null;
  source_documents?: SourceDocumentDto[];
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
  acknowledge_conflicts?: boolean;
  allow_past_deadline_publish?: boolean;
  override_reason?: string | null;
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

export type CrawlModeDto = "automated" | "manual_import_only";

export type CrawlOutcomeDto =
  | "success_with_items"
  | "success_no_change"
  | "empty_unexpected"
  | "blocked_403"
  | "timeout"
  | "parse_error"
  | "network_error";

export interface RetrievalHistoryItemDto {
  id: string;
  source_id: string;
  url: string;
  status: RetrievalStatus | string;
  outcome?: CrawlOutcomeDto | string | null;
  retrieval_origin?: string | null;
  item_count?: number | null;
  http_status_code: number | null;
  error: string | null;
  content_hash: string | null;
  cleaned_snapshot: string | null;
  retrieved_at: string;
}

export interface RetrievalSourceSummaryDto {
  source_id: string;
  portal_key?: string | null;
  source_name: string;
  base_url: string;
  seed_urls?: string[];
  spider_name?: string | null;
  crawl_mode?: CrawlModeDto;
  schedule?: string;
  is_active: boolean;
  consecutive_failures?: number;
  last_attempted_at?: string | null;
  last_successful_at?: string | null;
  last_outcome?: CrawlOutcomeDto | null;
  last_http_status?: number | null;
  last_error_summary?: string | null;
  last_item_count?: number | null;
  admin_notes?: string | null;
  is_running?: boolean;
  locked_until?: string | null;
  active_run_id?: string | null;
  total_retrievals: number;
  success_count: number;
  failed_count: number;
  latest_retrieved_at: string | null;
}

export interface AdminSourceUpdateRequestDto {
  is_active?: boolean;
  schedule?: string;
  crawl_mode?: CrawlModeDto;
  admin_notes?: string | null;
  seed_urls?: string[];
}

export interface AdminCrawlTriggerResponseDto {
  run_id: string;
  source_id: string;
  portal_key?: string | null;
  spider_name: string;
  status: string;
  started_at: string;
}

export interface AdminCrawlRunStatusDto {
  run_id: string;
  source_id: string;
  portal_key?: string | null;
  spider_name?: string | null;
  status: "running" | "completed" | "failed" | string;
  outcome?: CrawlOutcomeDto | null;
  error?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
}

export interface ManualImportResponseDto {
  retrieval_id: string;
  source_id: string;
  url: string;
  outcome: CrawlOutcomeDto | string;
  content_hash: string;
  claim_status: string;
  created_version_ids: string[];
  clarification_ids: string[];
  extracted_chars: number;
}

export async function listAdminReviews(params?: {
  status?: VersionStatus | AdminTriageStatus | string;
  provider?: string;
  source_id?: string;
  q?: string;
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
  if (params?.source_id) {
    search.set("source_id", params.source_id);
  }
  if (params?.q && params.q.trim()) {
    search.set("q", params.q.trim());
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

export async function listAdminSources(): Promise<RetrievalSourceSummaryDto[]> {
  return apiClient<RetrievalSourceSummaryDto[]>("/api/v1/admin/sources");
}

export async function syncAdminSources(): Promise<{ inserted: number; preserved: number }> {
  return apiClient<{ inserted: number; preserved: number }>("/api/v1/admin/sources/sync", {
    method: "POST",
  });
}

export async function updateAdminSource(
  sourceId: string,
  payload: AdminSourceUpdateRequestDto
): Promise<RetrievalSourceSummaryDto> {
  return apiClient<RetrievalSourceSummaryDto>(
    `/api/v1/admin/sources/${encodeURIComponent(sourceId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    }
  );
}

export async function triggerAdminSourceCrawl(
  sourceId: string
): Promise<AdminCrawlTriggerResponseDto> {
  return apiClient<AdminCrawlTriggerResponseDto>(
    `/api/v1/admin/sources/${encodeURIComponent(sourceId)}/crawl`,
    { method: "POST" }
  );
}

export async function getAdminCrawlRunStatus(
  sourceId: string,
  runId: string
): Promise<AdminCrawlRunStatusDto> {
  return apiClient<AdminCrawlRunStatusDto>(
    `/api/v1/admin/sources/${encodeURIComponent(sourceId)}/runs/${encodeURIComponent(runId)}`
  );
}

export async function manualImportUrl(
  sourceId: string,
  payload: { url: string; title?: string; application_cycle?: string }
): Promise<ManualImportResponseDto> {
  return apiClient<ManualImportResponseDto>(
    `/api/v1/admin/sources/${encodeURIComponent(sourceId)}/import/url`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function manualImportSnapshot(
  sourceId: string,
  payload: {
    url: string;
    content: string;
    content_format: "html" | "text";
    title?: string;
    application_cycle?: string;
  }
): Promise<ManualImportResponseDto> {
  return apiClient<ManualImportResponseDto>(
    `/api/v1/admin/sources/${encodeURIComponent(sourceId)}/import/snapshot`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function manualImportPdf(
  sourceId: string,
  payload: { file: File; url: string; title?: string; application_cycle?: string }
): Promise<ManualImportResponseDto> {
  const form = new FormData();
  form.append("file", payload.file);
  form.append("url", payload.url);
  if (payload.title) form.append("title", payload.title);
  if (payload.application_cycle) form.append("application_cycle", payload.application_cycle);
  return apiClient<ManualImportResponseDto>(
    `/api/v1/admin/sources/${encodeURIComponent(sourceId)}/import/pdf`,
    {
      method: "POST",
      body: form,
    }
  );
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
