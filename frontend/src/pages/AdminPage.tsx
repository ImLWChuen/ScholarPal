import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  ClipboardList,
  ExternalLink,
  FileText,
  Flag,
  Globe,
  HelpCircle,
  History,
  LayoutDashboard,
  RefreshCw,
  Search,
  XCircle,
} from "lucide-react";
import {
  AdminReviewDraftUpdateRequestDto,
  AdminTriageStatus,
  CrossSourceConflictDetailsDto,
  ReextractProvider,
  RequirementVerificationInsightDto,
  SourceDocumentDto,
  dismissAdminClarification,
  reextractAdminRetrieval,
  updateAdminReviewDraft,
  reverifyAdminReview,
  AdminReviewDecision,
  AdminReviewDetailDto,
  AdminReviewQueueItemDto,
  RetrievalHistoryItemDto,
  RetrievalSourceSummaryDto,
  getAdminReviewDetail,
  listAdminReviews,
  listRetrievalHistory,
  listRetrievalSources,
  submitAdminReviewDecision,
} from "../api/adminReviews";
import { ApiError } from "../api/client";
import { AdminPortalsPanel } from "../components/AdminPortalsPanel";
import {
  AdminTriageBar,
  EvidenceOverrideControl,
  PHASE5_TRIAGE_TABS,
  PastDeadlinePublishGuard,
  ReextractProviderControl,
  VersionDiffPanel,
  VersionLifecyclePanel,
} from "../components/AdminReviewControls";
import { AdminSupportReportsSection } from "../components/AdminSupportReportsSection";
import { JevVerdictBadge, VersionStatusBadge } from "../components/StatusBadges";
import { Badge, Button, Card } from "../components/ui";
import { eligibilityKeys } from "../features/profile/hooks";
import { useAdminReports } from "../features/reports/hooks";
import { FreshnessStatus, RetrievalStatus, VersionStatus } from "../types";
import { sanitizeExternalPortalUrl } from "../utils/scholarshipCoverage";

type AdminTab = "overview" | "reviews" | "retrievals" | "reports";
type QueueFilter = AdminTriageStatus | "reviewable" | VersionStatus | "needs_clarification" | "all";

const PAGE_SIZE = 20;
const RETRIEVAL_PAGE_SIZE = 15;

function isVisibleInFilter(filter: QueueFilter, status: string): boolean {
  if (filter === "all") return true;
  if (filter === "reviewable" || filter === "pending_review") {
    return (
      status === VersionStatus.DRAFT ||
      status === VersionStatus.PENDING ||
      status === VersionStatus.DEFERRED ||
      status === "needs_clarification"
    );
  }
  if (filter === "published") {
    return status === VersionStatus.APPROVED;
  }
  if (
    filter === "ai_pending" ||
    filter === "conflicts" ||
    filter === "freshness_uncertain" ||
    filter === "deadline_passed"
  ) {
    return true;
  }
  return filter === status;
}

import {
  formatMytDateTime,
  formatMytTodayLabel,
  mytDateInputToIso,
  toMytDateInputValue,
} from "../utils/mytDate";

function formatDateTime(iso: string | null | undefined): string {
  return formatMytDateTime(iso, "-");
}

function formatRuleValue(value: unknown): string {
  if (Array.isArray(value)) return value.join(", ");
  if (value !== null && typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function formatSourceTypeLabel(sourceType?: string | null): string {
  switch (sourceType) {
    case "main_html":
      return "Main Page";
    case "faq_html":
      return "FAQ";
    case "tc_html":
      return "T&C";
    case "pdf_attachment":
      return "PDF";
    case "guideline_html":
      return "Guide";
    default:
      return sourceType ? sourceType.replace(/_/g, " ") : "Source";
  }
}

function ProvenancePill({
  sourceType,
  sourceUrl,
  sourceDocHash,
}: {
  sourceType?: string | null;
  sourceUrl?: string | null;
  sourceDocHash?: string | null;
}) {
  if (!sourceType && !sourceUrl && !sourceDocHash) return null;
  const label = formatSourceTypeLabel(sourceType);
  const shortHash = sourceDocHash ? sourceDocHash.slice(0, 8) : null;
  const text = shortHash ? `${label} · ${shortHash}` : label;
  const typeClass = sourceType ? `is-${sourceType}` : "";
  const safeSourceUrl = sanitizeExternalPortalUrl(sourceUrl);
  if (safeSourceUrl) {
    return (
      <a
        href={safeSourceUrl}
        target="_blank"
        rel="noopener noreferrer"
        className={`sp-prov-pill ${typeClass}`}
        title={`${label}: ${safeSourceUrl}`}
      >
        <span>{text}</span>
        <ExternalLink size={10} aria-hidden="true" />
      </a>
    );
  }
  return <span className={`sp-prov-pill ${typeClass}`}>{text}</span>;
}

function isConflictDetails(
  details: unknown
): details is CrossSourceConflictDetailsDto {
  return (
    Boolean(details) &&
    typeof details === "object" &&
    ("higher_precedence" in (details as Record<string, unknown>) ||
      "lower_precedence" in (details as Record<string, unknown>))
  );
}

function getSelectedSnapshotSlice(
  snapshot: string | null,
  sourceDocs: SourceDocumentDto[] | undefined,
  selectedDocId: string
): string {
  if (!snapshot) return "No cleaned source snapshot linked.";
  if (!sourceDocs || sourceDocs.length === 0 || selectedDocId === "all") {
    return snapshot;
  }
  const target = sourceDocs.find((d) => d.doc_id === selectedDocId);
  if (
    target &&
    typeof target.char_start === "number" &&
    typeof target.char_end === "number" &&
    target.char_end > target.char_start
  ) {
    // Crawler offsets are Python code-point indices; slice by code points so emoji never shift spans.
    const codePoints = Array.from(snapshot);
    return codePoints.slice(target.char_start, target.char_end).join("");
  }
  return snapshot;
}

function omitKey<T>(record: Record<string, T>, key: string): Record<string, T> {
  const next = { ...record };
  delete next[key];
  return next;
}

function VerificationEvidence({ insight }: { insight?: RequirementVerificationInsightDto }) {
  if (!insight) return null;
  const loc = insight.excerpt_location;
  const numeric = insight.numeric_precheck;
  return <section className="review-insight" aria-label="Verification evidence">
    <strong>Source match</strong>
    {loc && <><span className="cycle-badge">{loc.status.replaceAll("_", " ")}
      {loc.match_type && ` · ${loc.match_type.replaceAll("_", " ")}`}
      {loc.score != null && ` · ${loc.score.toFixed(1)}%`}</span>
      {loc.matched_text && <blockquote>{loc.matched_text}</blockquote>}
      {loc.context && <details><summary>Snapshot context</summary><p>{loc.context}</p></details>}
      {loc.warnings.map(w => <small key={w}>{w.replaceAll("_", " ")}</small>)}</>}
    {numeric && <><strong>Numeric check · {numeric.verdict ?? "Undetermined"}</strong>
      <span>{numeric.reason_code.replaceAll("_", " ")}. {numeric.explanation}</span>
      {numeric.qualifiers.map(q => <span className="review-qualifier" key={q}>Qualifier warning · {q}</span>)}</>}
    <strong>Evidence verdict · {insight.jev_label ?? "Awaiting verification"}</strong>
    {insight.confidence != null && <span>Confidence {(100 * insight.confidence).toFixed(1)}%</span>}
    {insight.probabilities && <div>{["supported","contradicted","unclear"].map(k =>
      <span key={k}>{k} {insight.probabilities?.[k] == null ? "-" : `${(100 * insight.probabilities[k]).toFixed(1)}%`}　</span>)}</div>}
  </section>;
}

const ruleTypes = ["academic_cgpa","academic_spm","academic_cgpa_or_spm","household_income",
  "household_income_max","nationality","study_level","state_of_origin","field_of_study",
  "stem_field","age_max","work_experience_years","leadership_assessment","subjective_requirement"];
const ruleOperators = ["eq","gte","lte","lt","gt","in","contains"];

function DraftEditor({detail,busy,cancel,save}: {
  detail: AdminReviewDetailDto; busy: boolean; cancel: () => void;
  save: (payload: AdminReviewDraftUpdateRequestDto, verify: boolean) => void;
}) {
  const [rules,setRules] = useState(() => detail.requirements.map(r => ({key:r.id, row:r} as
    {key:string;row?:AdminReviewDetailDto["requirements"][number]})));
  const [docs,setDocs] = useState(() => detail.required_documents.map(d => ({key:d.id,row:d} as
    {key:string;row?:AdminReviewDetailDto["required_documents"][number]})));
  const [error,setError] = useState("");
  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const read = (name:string) => String(data.get(name) ?? "").trim();
    try {
      const deadline = read("deadline");
      const requirements = rules.map(({key,row}) => {
        const raw = read(key+"-value");
        let value: unknown = raw;
        if (!(row && typeof row.value === "string" && raw === row.value)) {
          try { value = JSON.parse(raw); } catch {
            if (/^[\[{"\]]/.test(raw)) throw new Error("Enter valid JSON for the requirement value.");
          }
        }
        return {id:row?.id,type:read(key+"-type"),operator:read(key+"-operator"),value,
          is_mandatory:data.has(key+"-mandatory"),is_subjective:data.has(key+"-subjective"),
          source_excerpt:read(key+"-excerpt") || null};
      });
      const payload: AdminReviewDraftUpdateRequestDto = {
        title:read("title"),application_cycle:read("cycle"),description:read("description"),
        expected_revision: detail.content_revision ?? undefined,
        expected_status:detail.review_status as VersionStatus,notes:read("notes") || undefined,
        requirements,required_documents:docs.map(({key,row}) => ({
          id:row?.id,name:read(key+"-name"),is_mandatory:data.has(key+"-mandatory"),
          description:read(key+"-description") || null,format_instructions:read(key+"-format") || null
        }))
      };
      const initialMytDate = toMytDateInputValue(detail.deadline);
      if (!deadline) payload.clear_deadline = true;
      else if (deadline !== initialMytDate) payload.deadline = mytDateInputToIso(deadline);
      setError("");
      const button = (event.nativeEvent as SubmitEvent).submitter as HTMLButtonElement | null;
      save(payload, button?.value === "verify");
    } catch (err) { setError(err instanceof Error ? err.message : "Invalid draft values."); }
  }
  return <form className="review-editor" onSubmit={submit}><fieldset disabled={busy}>
    <legend>Edit draft</legend>
    <div className="review-editor-grid">
      <label>Title<input required maxLength={255} name="title" defaultValue={detail.title}/></label>
      <label>Application cycle<input required maxLength={64} name="cycle" defaultValue={detail.application_cycle ?? ""}/></label>
      <label>Deadline (MYT)<input type="date" name="deadline" defaultValue={toMytDateInputValue(detail.deadline)}/></label>
      <label>Description<textarea name="description" maxLength={10000} defaultValue={detail.description ?? ""}/></label>
    </div>
    <h4>Requirements</h4>
    {rules.map(({key,row},i) => {
      const typeOptions = row?.type && !ruleTypes.includes(row.type) ? [row.type, ...ruleTypes] : ruleTypes;
      const opOptions = row?.operator && !ruleOperators.includes(row.operator) ? [row.operator, ...ruleOperators] : ruleOperators;
      const valueDefault =
        row?.value === undefined || row?.value === null
          ? ""
          : typeof row.value === "string"
            ? row.value
            : JSON.stringify(row.value);
      return <fieldset key={key} className="review-editor-grid"><legend>Requirement {i+1}</legend>
      <label>Type<select className="input-field" name={key+"-type"} defaultValue={row?.type}>{typeOptions.map(t=><option key={t}>{t}</option>)}</select></label>
      <label>Operator<select className="input-field" name={key+"-operator"} defaultValue={row?.operator}>{opOptions.map(o=><option key={o}>{o}</option>)}</select></label>
      <label>Value (text or JSON)<input className="input-field" required name={key+"-value"} defaultValue={valueDefault}/></label>
      <label>Source excerpt<textarea className="input-field" name={key+"-excerpt"} defaultValue={row?.source_excerpt ?? ""}/></label>
      <label><input type="checkbox" name={key+"-mandatory"} defaultChecked={row?.is_mandatory ?? true}/> Mandatory</label>
      <label><input type="checkbox" name={key+"-subjective"} defaultChecked={row?.is_subjective}/> Subjective</label>
      <Button type="button" size="sm" variant="danger" onClick={()=>setRules(r=>r.filter(x=>x.key!==key))}>Remove requirement</Button>
    </fieldset>;
    })}
    <Button type="button" size="sm" variant="outline" onClick={()=>setRules(r=>[...r,{key:crypto.randomUUID()}])}>Add requirement</Button>
    <h4>Required documents</h4>
    {docs.map(({key,row},i)=><fieldset key={key} className="review-editor-grid"><legend>Document {i+1}</legend>
      <label>Name<input className="input-field" required maxLength={255} name={key+"-name"} defaultValue={row?.name}/></label>
      <label>Description<textarea className="input-field" name={key+"-description"} defaultValue={row?.description ?? ""}/></label>
      <label>Format instructions<textarea className="input-field" name={key+"-format"} defaultValue={row?.format_instructions ?? ""}/></label>
      <label><input type="checkbox" name={key+"-mandatory"} defaultChecked={row?.is_mandatory ?? true}/> Mandatory</label>
      <Button type="button" size="sm" variant="danger" onClick={()=>setDocs(d=>d.filter(x=>x.key!==key))}>Remove document</Button>
    </fieldset>)}
    <Button type="button" size="sm" variant="outline" onClick={()=>setDocs(d=>[...d,{key:crypto.randomUUID()}])}>Add document</Button>
    <label>Revision notes<textarea className="input-field" name="notes" maxLength={2000}/></label>
    {error && <p role="alert">{error}</p>}
    <p>Publication requires a separate approval.</p>
    <div className="review-edit-actions" style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
      <Button type="submit" size="sm" variant="primary">Save Draft</Button>
      <Button type="submit" size="sm" variant="secondary" value="verify">Save &amp; Re-verify</Button>
      <Button type="button" size="sm" variant="outline" onClick={cancel}>Cancel</Button>
    </div>
  </fieldset></form>;
}


interface PaginationControlsProps {
  page: number;
  totalPages?: number;
  canNext: boolean;
  loading: boolean;
  onPageChange: (nextPage: number) => void;
}

const PaginationControls: React.FC<PaginationControlsProps> = ({
  page,
  totalPages,
  canNext,
  loading,
  onPageChange,
}) => (
  <div
    style={{
      display: "flex",
      justifyContent: "space-between",
      alignItems: "center",
      marginTop: "1rem",
    }}
  >
    <span className="text-sm text-muted">
      Page {page + 1}
      {totalPages !== undefined ? ` of ${Math.max(1, totalPages)}` : ""}
    </span>
    <div style={{ display: "flex", gap: "0.5rem" }}>
      <Button
        variant="secondary"
        size="sm"
        onClick={() => onPageChange(Math.max(0, page - 1))}
        disabled={loading || page === 0}
      >
        Previous
      </Button>
      <Button
        variant="secondary"
        size="sm"
        onClick={() => onPageChange(page + 1)}
        disabled={loading || !canNext}
      >
        Next
      </Button>
    </div>
  </div>
);

const STUDY_LEVEL_GROUP_ORDER = [
  "All Levels",
  "Pre-University",
  "Undergraduate",
  "Postgraduate",
];

function getScopeLabel(scope?: string[] | null): string {
  if (!scope || scope.length === 0) return "All Levels";
  return scope.join(" / ");
}

function groupByStudyLevel<T extends { study_level_scope?: string[] | null }>(
  items: T[]
): Array<{ label: string; items: T[] }> {
  const buckets = new Map<string, T[]>();
  for (const item of items) {
    const label = getScopeLabel(item.study_level_scope);
    const list = buckets.get(label) ?? [];
    list.push(item);
    buckets.set(label, list);
  }
  const orderedLabels = [
    ...STUDY_LEVEL_GROUP_ORDER.filter((lbl) => buckets.has(lbl)),
    ...Array.from(buckets.keys()).filter((lbl) => !STUDY_LEVEL_GROUP_ORDER.includes(lbl)),
  ];
  return orderedLabels.map((label) => ({ label, items: buckets.get(label) ?? [] }));
}

export const AdminPage: React.FC = () => {
  const [activeTab, setActiveTab] = useState<AdminTab>("overview");
  const [statusFilter, setStatusFilter] = useState<QueueFilter>("pending_review");
  const [page, setPage] = useState<number>(0);
  const [reviews, setReviews] = useState<AdminReviewQueueItemDto[]>([]);
  const [overviewReviews, setOverviewReviews] = useState<AdminReviewQueueItemDto[]>([]);
  const [retrievalSearch, setRetrievalSearch] = useState<string>("");
  const [retrievalSources, setRetrievalSources] = useState<RetrievalSourceSummaryDto[]>([]);
  const [selectedSourceId, setSelectedSourceId] = useState<string | null>(null);
  const queryClient = useQueryClient();
  const { data: adminReports = [] } = useAdminReports("all", true);
  const [providerFilter, setProviderFilter] = useState<string>("");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [sourceFilterId, setSourceFilterId] = useState<string>("");
  const [hasMoreReviews, setHasMoreReviews] = useState<boolean>(false);
  const [retrievalPage, setRetrievalPage] = useState<number>(0);
  const [retrievals, setRetrievals] = useState<RetrievalHistoryItemDto[]>([]);
  const [detailsById, setDetailsById] = useState<Record<string, AdminReviewDetailDto>>({});
  const [editingId, setEditingId] = useState<string | null>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [detailLoadingIds, setDetailLoadingIds] = useState<Record<string, boolean>>({});
  const [notesById, setNotesById] = useState<Record<string, string>>({});
  const [ackConflictsById, setAckConflictsById] = useState<Record<string, boolean>>({});
  const [allowPastById, setAllowPastById] = useState<Record<string, boolean>>({});
  const [pastOverrideReasonById, setPastOverrideReasonById] = useState<Record<string, string>>({});
  const [selectedSnapshotDocById, setSelectedSnapshotDocById] = useState<Record<string, string>>({});
  const [submittingIds, setSubmittingIds] = useState<Record<string, boolean>>({});
  const [reextractingIds, setReextractingIds] = useState<Record<string, boolean>>({});
  const [loadingReviews, setLoadingReviews] = useState<boolean>(true);
  const [loadingSources, setLoadingSources] = useState<boolean>(true);
  const [loadingRetrievals, setLoadingRetrievals] = useState<boolean>(false);
  const [reviewsError, setReviewsError] = useState<string | null>(null);
  const [sourcesError, setSourcesError] = useState<string | null>(null);
  const [retrievalsError, setRetrievalsError] = useState<string | null>(null);
  const [banner, setBanner] = useState<{ kind: "success" | "danger"; message: string } | null>(
    null
  );
  const [refreshWarning, setRefreshWarning] = useState<string | null>(null);

  const statusFilterRef = useRef<QueueFilter>(statusFilter);
  statusFilterRef.current = statusFilter;
  const pageRef = useRef<number>(page);
  pageRef.current = page;
  const providerFilterRef = useRef<string>(providerFilter);
  providerFilterRef.current = providerFilter;
  const searchQueryRef = useRef<string>(searchQuery);
  searchQueryRef.current = searchQuery;
  const sourceFilterIdRef = useRef<string>(sourceFilterId);
  sourceFilterIdRef.current = sourceFilterId;
  const selectedSourceIdRef = useRef<string | null>(selectedSourceId);
  selectedSourceIdRef.current = selectedSourceId;
  const retrievalPageRef = useRef<number>(retrievalPage);
  retrievalPageRef.current = retrievalPage;

  const queueReqIdRef = useRef(0);
  const sourcesReqIdRef = useRef(0);
  const retrievalReqIdRef = useRef(0);
  const cacheGenRef = useRef(0);
  const detailReqByIdRef = useRef<Record<string, number>>({});
  const pendingExpandIdRef = useRef<string | null>(null);

  const openReviewDetail = useCallback(async (itemId: string) => {
    setExpandedId(itemId);
    const gen = cacheGenRef.current;
    const reqId = (detailReqByIdRef.current[itemId] ?? 0) + 1;
    detailReqByIdRef.current[itemId] = reqId;
    setDetailLoadingIds((prev) => ({ ...prev, [itemId]: true }));
    try {
      const detail = await getAdminReviewDetail(itemId);
      if (cacheGenRef.current === gen && detailReqByIdRef.current[itemId] === reqId) {
        setDetailsById((prev) => ({ ...prev, [itemId]: detail }));
      }
    } catch (err) {
      if (cacheGenRef.current === gen && detailReqByIdRef.current[itemId] === reqId) {
        const msg = err instanceof ApiError ? err.message : "Failed to load review details.";
        setBanner({ kind: "danger", message: msg });
      }
    } finally {
      if (detailReqByIdRef.current[itemId] === reqId) {
        setDetailLoadingIds((prev) => omitKey(prev, itemId));
      }
    }
  }, []);

  const loadQueue = useCallback(
    async (
      filter: QueueFilter,
      targetPage: number,
      provider?: string,
      q?: string,
      sourceId?: string
    ) => {
      const reqId = ++queueReqIdRef.current;
      setLoadingReviews(true);
      setReviewsError(null);
      try {
        const apiStatus = filter === "reviewable" ? "pending_review" : filter;
        const queueItems = await listAdminReviews({
          status: apiStatus,
          provider: provider?.trim() || undefined,
          q: q?.trim() || undefined,
          source_id: sourceId?.trim() || undefined,
          skip: targetPage * PAGE_SIZE,
          limit: PAGE_SIZE + 1,
        });
      if (queueReqIdRef.current !== reqId) return;
      cacheGenRef.current += 1;
      const visible = queueItems.slice(0, PAGE_SIZE);
      setHasMoreReviews(queueItems.length > PAGE_SIZE);
      setReviews(visible);
      setDetailsById({});
      setEditingId(null);
      setExpandedId(null);
      const pendingId = pendingExpandIdRef.current;
      if (pendingId && visible.some((row) => row.id === pendingId)) {
        pendingExpandIdRef.current = null;
        void openReviewDetail(pendingId);
      } else if (pendingId) {
        pendingExpandIdRef.current = null;
      }
    } catch (err) {
      if (queueReqIdRef.current !== reqId) return;
      const msg = err instanceof ApiError ? err.message : "Failed to load admin review queue.";
      setReviewsError(msg);
      throw err;
    } finally {
      if (queueReqIdRef.current === reqId) {
        setLoadingReviews(false);
      }
    }
  }, [openReviewDetail]);

  const loadRetrievals = useCallback(async (sourceId: string | null, targetPage: number) => {
    if (!sourceId) {
      retrievalReqIdRef.current += 1;
      setRetrievals([]);
      setLoadingRetrievals(false);
      setRetrievalsError(null);
      return;
    }
    const reqId = ++retrievalReqIdRef.current;
    setLoadingRetrievals(true);
    setRetrievalsError(null);
    try {
      const retrievalItems = await listRetrievalHistory({
        source_id: sourceId,
        skip: targetPage * RETRIEVAL_PAGE_SIZE,
        limit: RETRIEVAL_PAGE_SIZE,
      });
      if (retrievalReqIdRef.current !== reqId) return;
      setRetrievals(retrievalItems);
    } catch (err) {
      if (retrievalReqIdRef.current !== reqId) return;
      const msg = err instanceof ApiError ? err.message : "Failed to load retrieval history.";
      setRetrievalsError(msg);
    } finally {
      if (retrievalReqIdRef.current === reqId) {
        setLoadingRetrievals(false);
      }
    }
  }, []);

  const loadRetrievalSources = useCallback(
    async (refreshActiveRetrievals = false) => {
      const reqId = ++sourcesReqIdRef.current;
      setLoadingSources(true);
      setSourcesError(null);
      try {
        const sources = await listRetrievalSources();
        if (sourcesReqIdRef.current !== reqId) return;
        setRetrievalSources(sources);
        const currentSelected = selectedSourceIdRef.current;
        const stillExists = currentSelected
          ? sources.some((src) => src.source_id === currentSelected)
          : false;
        if (!stillExists) {
          const defaultSource =
            sources.find((src) => src.total_retrievals > 0) ?? sources[0] ?? null;
          setSelectedSourceId(defaultSource ? defaultSource.source_id : null);
          setRetrievalPage(0);
        } else if (refreshActiveRetrievals && currentSelected) {
          void loadRetrievals(currentSelected, retrievalPageRef.current);
        }
      } catch (err) {
        if (sourcesReqIdRef.current !== reqId) return;
        const msg = err instanceof ApiError ? err.message : "Failed to load retrieval sources.";
        setSourcesError(msg);
        if (refreshActiveRetrievals && selectedSourceIdRef.current) {
          void loadRetrievals(selectedSourceIdRef.current, retrievalPageRef.current);
        }
      } finally {
        if (sourcesReqIdRef.current === reqId) {
          setLoadingSources(false);
        }
      }
    },
    [loadRetrievals]
  );

  const loadOverviewSummary = useCallback(async () => {
    try {
      const allItems: AdminReviewQueueItemDto[] = [];
      const pageLimit = 100;
      const maxPages = 10;
      for (let pageIdx = 0; pageIdx < maxPages; pageIdx += 1) {
        const batch = await listAdminReviews({
          status: "all",
          skip: pageIdx * pageLimit,
          limit: pageLimit,
        });
        allItems.push(...batch);
        if (batch.length < pageLimit) break;
      }
      setOverviewReviews(allItems);
    } catch {
      // Keep previous summary if transient error occurs
    }
  }, []);

  useEffect(() => {
    void loadQueue(statusFilter, page, providerFilter, searchQuery, sourceFilterId).catch(
      () => undefined
    );
  }, [statusFilter, page, providerFilter, searchQuery, sourceFilterId, loadQueue]);

  useEffect(() => {
    void loadOverviewSummary();
  }, [loadOverviewSummary]);

  useEffect(() => {
    void loadRetrievalSources();
  }, [loadRetrievalSources]);

  useEffect(() => {
    void loadRetrievals(selectedSourceId, retrievalPage);
  }, [selectedSourceId, retrievalPage, loadRetrievals]);

  const handleRefreshAll = () => {
    setRefreshWarning(null);
    void loadQueue(
      statusFilterRef.current,
      pageRef.current,
      providerFilterRef.current,
      searchQueryRef.current,
      sourceFilterIdRef.current
    ).catch(() => undefined);
    void loadOverviewSummary();
    void loadRetrievalSources(true);
  };

  const handleDismissClarification = async (clarificationId: string) => {
    setSubmittingIds((prev) => ({ ...prev, [clarificationId]: true }));
    setBanner(null);
    setRefreshWarning(null);
    try {
      const res = await dismissAdminClarification(
        clarificationId,
        notesById[clarificationId]?.trim() || undefined
      );
      setBanner({
        kind: "success",
        message: `Clarification dismissed (${res.review_status}, audit: ${res.audit_log_id}).`,
      });
      setNotesById((prev) => omitKey(prev, clarificationId));
      void loadOverviewSummary();
      try {
        await loadQueue(statusFilterRef.current, pageRef.current, providerFilterRef.current);
      } catch (refreshErr) {
        const warnMsg =
          refreshErr instanceof ApiError
            ? refreshErr.message
            : "Clarification dismissed, but refreshing the queue failed.";
        setRefreshWarning(warnMsg);
      }
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "Failed to dismiss clarification.";
      setBanner({ kind: "danger", message: msg });
    } finally {
      setSubmittingIds((prev) => omitKey(prev, clarificationId));
    }
  };

  const handleSelectSource = (sourceId: string) => {
    if (selectedSourceId === sourceId) return;
    setSelectedSourceId(sourceId);
    setRetrievalPage(0);
  };

  const handleFilterChange = (nextFilter: QueueFilter) => {
    setStatusFilter(nextFilter);
    setPage(0);
    setRefreshWarning(null);
  };

  const handleToggleDetail = async (itemId: string) => {
    if (expandedId === itemId) {
      setExpandedId(null);
      return;
    }
    setExpandedId(itemId);
    if (detailsById[itemId]) {
      return;
    }
    const gen = cacheGenRef.current;
    const reqId = (detailReqByIdRef.current[itemId] ?? 0) + 1;
    detailReqByIdRef.current[itemId] = reqId;
    setDetailLoadingIds((prev) => ({ ...prev, [itemId]: true }));
    try {
      const detail = await getAdminReviewDetail(itemId);
      if (cacheGenRef.current === gen && detailReqByIdRef.current[itemId] === reqId) {
        setDetailsById((prev) => ({ ...prev, [itemId]: detail }));
      }
    } catch (err) {
      if (cacheGenRef.current === gen && detailReqByIdRef.current[itemId] === reqId) {
        const msg = err instanceof ApiError ? err.message : "Failed to load review details.";
        setBanner({ kind: "danger", message: msg });
      }
    } finally {
      if (detailReqByIdRef.current[itemId] === reqId) {
        setDetailLoadingIds((prev) => omitKey(prev, itemId));
      }
    }
  };

  const handleDecision = async (
    item: AdminReviewQueueItemDto,
    decision: AdminReviewDecision
  ) => {
    if (!item.version_id) {
      return;
    }
    const versionId = item.version_id;
    const wasExpanded = expandedId === item.id;
    setSubmittingIds((prev) => ({ ...prev, [versionId]: true }));
    setBanner(null);
    setRefreshWarning(null);

    try {
      const res = await submitAdminReviewDecision(versionId, {
        decision,
        notes: notesById[versionId]?.trim() || null,
        acknowledge_conflicts: Boolean(ackConflictsById[versionId]),
        allow_past_deadline_publish:
          decision === "approve" ? Boolean(allowPastById[versionId]) : false,
        override_reason:
          decision === "approve" && allowPastById[versionId]
            ? pastOverrideReasonById[versionId]?.trim() || null
            : null,
        expected_revision: detailsById[versionId]?.content_revision ?? undefined,
        expected_status: item.review_status as VersionStatus,
      });
      setBanner({
        kind: "success",
        message: `Version v${item.version_number ?? "?"} (${item.title}) transitioned to "${res.review_status}" (audit: ${res.audit_log_id}).`,
      });
      setNotesById((prev) => omitKey(prev, versionId));
      setAckConflictsById((prev) => omitKey(prev, versionId));
      setAllowPastById((prev) => omitKey(prev, versionId));
      setPastOverrideReasonById((prev) => omitKey(prev, versionId));
      void loadOverviewSummary();
      if (res.review_status === VersionStatus.APPROVED) {
        void queryClient.invalidateQueries({ queryKey: eligibilityKeys.publishedList() });
      }

      const currentFilter = statusFilterRef.current;
      const currentPage = pageRef.current;
      try {
        await loadQueue(
          currentFilter,
          currentPage,
          providerFilterRef.current,
          searchQueryRef.current,
          sourceFilterIdRef.current
        );
        if (wasExpanded && isVisibleInFilter(currentFilter, res.review_status)) {
          const refreshed = await getAdminReviewDetail(versionId);
          setExpandedId(versionId);
          setDetailsById({ [versionId]: refreshed });
        }
      } catch (refreshErr) {
        const warnMsg =
          refreshErr instanceof ApiError
            ? refreshErr.message
            : "Decision saved, but refreshing the queue failed.";
        setRefreshWarning(warnMsg);
      }
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : "Could not apply review decision. Please refresh and try again.";
      setBanner({ kind: "danger", message: msg });
      if (err instanceof ApiError && err.status === 409) {
        void loadQueue(statusFilterRef.current, pageRef.current, providerFilterRef.current).catch(
          () => undefined
        );
      }
    } finally {
      setSubmittingIds((prev) => omitKey(prev, versionId));
    }
  };

  async function changeDraft(id: string, verify: boolean, payload?: AdminReviewDraftUpdateRequestDto) {
    setSubmittingIds(prev => ({...prev,[id]:true}));
    setBanner(null);
    setRefreshWarning(null);
    let updated: AdminReviewDetailDto | undefined;
    try {
      if (payload) {
        updated = await updateAdminReviewDraft(id,payload);
        setEditingId(null);
      }
      if (verify) updated = await reverifyAdminReview(id);
      setBanner({kind:"success",message:payload
        ? (verify ? "Draft saved and evidence re-verified." : "Draft saved.")
        : "Evidence re-verified."});
    } catch (err) {
      const message = err instanceof Error ? err.message : "Request failed.";
      setBanner({kind:"danger",message:(updated ? "Draft saved. Re-verification failed. " : "") + message});
      if (err instanceof ApiError && err.status===409) {
        setEditingId(null);
        await loadQueue(statusFilterRef.current,pageRef.current,providerFilterRef.current).catch(()=>undefined);
      }
    } finally {
      if (updated) {
        const filter = statusFilterRef.current;
        const pageNumber = pageRef.current;
        try { await loadQueue(filter,pageNumber,providerFilterRef.current); }
        catch { setRefreshWarning("The change was saved. Refresh to update the queue."); }
        if (filter===statusFilterRef.current && pageNumber===pageRef.current) {
          setDetailsById(prev => ({...prev,[id]:updated!}));
          setExpandedId(id);
        }
      }
      setSubmittingIds(prev => omitKey(prev,id));
    }
  }

  const handleReextract = async (
    retrievalId: string,
    itemId: string,
    provider: ReextractProvider = "auto"
  ) => {
    setReextractingIds((prev) => ({ ...prev, [itemId]: true }));
    setBanner(null);
    setRefreshWarning(null);
    let res;
    try {
      res = await reextractAdminRetrieval(retrievalId, true, provider);
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : "Could not re-extract snapshot. Please try again.";
      setBanner({ kind: "danger", message: msg });
      setReextractingIds((prev) => omitKey(prev, itemId));
      return;
    }

    setBanner({
      kind: "success",
      message:
        res.version_id !== null
          ? `Re-extracted draft via ${provider} (${res.requirements_count} criteria, ${res.required_documents_count} documents, ${res.supported_checks_count}/${res.evidence_checks_count} verified checks).`
          : "Re-extraction completed and routed to clarification.",
    });
    void loadOverviewSummary();

    try {
      const targetFilter =
        res.version_id !== null && !isVisibleInFilter(statusFilterRef.current, VersionStatus.DRAFT)
          ? "pending_review"
          : statusFilterRef.current;
      const filterChanged = targetFilter !== statusFilterRef.current || pageRef.current !== 0;
      if (filterChanged) {
        pendingExpandIdRef.current = res.version_id;
        setStatusFilter(targetFilter);
        setPage(0);
      } else {
        await loadQueue(
          targetFilter,
          0,
          providerFilterRef.current,
          searchQueryRef.current,
          sourceFilterIdRef.current
        );
        if (res.version_id) {
          await openReviewDetail(res.version_id);
        }
      }
    } catch (refreshErr) {
      const warnMsg =
        refreshErr instanceof ApiError
          ? refreshErr.message
          : "Re-extraction succeeded, but refreshing the queue failed. Click Refresh to inspect the new draft.";
      setRefreshWarning(warnMsg);
    } finally {
      setReextractingIds((prev) => omitKey(prev, itemId));
    }
  };

  const selectedSource =
    retrievalSources.find((src) => src.source_id === selectedSourceId) ?? null;

  const dashboardStats = useMemo(() => {
    const totalRetrievals = retrievalSources.reduce((acc, s) => acc + s.total_retrievals, 0);
    const totalSuccess = retrievalSources.reduce((acc, s) => acc + s.success_count, 0);
    const totalFailed = retrievalSources.reduce((acc, s) => acc + s.failed_count, 0);
    const successRate =
      totalRetrievals > 0 ? Math.round((totalSuccess / totalRetrievals) * 100) : null;

    const sourceList = overviewReviews.length > 0 ? overviewReviews : reviews;
    let approved = 0;
    let draftPending = 0;
    let clarification = 0;
    let deferred = 0;
    let rejected = 0;
    for (const item of sourceList) {
      if (item.review_status === VersionStatus.APPROVED) approved += 1;
      else if (item.review_status === VersionStatus.REJECTED) rejected += 1;
      else if (item.review_status === VersionStatus.DEFERRED) deferred += 1;
      else if (item.review_status === "needs_clarification") clarification += 1;
      else if (
        item.review_status === VersionStatus.DRAFT ||
        item.review_status === VersionStatus.PENDING
      ) {
        draftPending += 1;
      }
    }
    const actionable = draftPending + clarification + deferred;
    const openReports = adminReports.filter(
      (r) => r.status === "open" || r.status === "in_review"
    ).length;

    const maxSourceCount = Math.max(
      1,
      ...retrievalSources.map((s) => Math.max(s.success_count, s.failed_count))
    );

    const donutSegments = [
      { key: "approved", label: "Approved", count: approved, color: "#15803d" },
      { key: "pending", label: "Draft / Pending", count: draftPending, color: "#fdc408" },
      { key: "clarify", label: "Clarification", count: clarification, color: "#d97706" },
      { key: "deferred", label: "Deferred", count: deferred, color: "#787166" },
      { key: "rejected", label: "Rejected", count: rejected, color: "#dc2626" },
    ];
    const totalVersions = approved + draftPending + clarification + deferred + rejected;

    return {
      totalRetrievals,
      totalSuccess,
      totalFailed,
      successRate,
      approved,
      draftPending,
      clarification,
      deferred,
      rejected,
      actionable,
      openReports,
      maxSourceCount,
      donutSegments,
      totalVersions,
      recentActionable: sourceList
        .filter((item) => isVisibleInFilter("reviewable", item.review_status))
        .slice(0, 5),
    };
  }, [retrievalSources, overviewReviews, reviews, adminReports]);

  const filteredRetrievals = useMemo(() => {
    const q = retrievalSearch.trim().toLowerCase();
    if (!q) return retrievals;
    return retrievals.filter(
      (ret) =>
        ret.url.toLowerCase().includes(q) ||
        ret.status.toLowerCase().includes(q) ||
        (ret.error ?? "").toLowerCase().includes(q)
    );
  }, [retrievals, retrievalSearch]);

  const jumpToReviewItem = (item: AdminReviewQueueItemDto) => {
    const needsReload =
      statusFilterRef.current !== "reviewable" ||
      pageRef.current !== 0 ||
      providerFilterRef.current.trim() !== "";
    setActiveTab("reviews");
    if (needsReload) {
      pendingExpandIdRef.current = item.id;
      setProviderFilter("");
      handleFilterChange("reviewable");
    } else {
      void openReviewDetail(item.id);
    }
  };

  const todayLabel = useMemo(() => formatMytTodayLabel(), []);

  // Donut geometry
  const donutRadius = 56;
  const donutCircumference = 2 * Math.PI * donutRadius;
  let donutRunningOffset = 0;

  return (
    <div className="page-admin sp-admin-shell">
      {/* Top Executive Header */}
      <div className="sp-admin-header">
        <div>
          <h2 className="sp-admin-title">Admin Console</h2>
          <p className="sp-admin-date">
            {todayLabel} · {retrievalSources.length} portals monitored ·{" "}
            {dashboardStats.actionable} awaiting review
          </p>
        </div>

        <div className="sp-admin-header-right">
          <div className="sp-admin-tabs" role="tablist" aria-label="Admin console sections">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "overview"}
              className={`sp-admin-tab ${activeTab === "overview" ? "is-active" : ""}`}
              onClick={() => setActiveTab("overview")}
            >
              <LayoutDashboard size={14} aria-hidden="true" />
              <span>Overview</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "reviews"}
              className={`sp-admin-tab ${activeTab === "reviews" ? "is-active" : ""}`}
              onClick={() => setActiveTab("reviews")}
            >
              <ClipboardList size={14} aria-hidden="true" />
              <span>Review Queue</span>
              {dashboardStats.actionable > 0 && (
                <span className="sp-admin-tab-pill">{dashboardStats.actionable}</span>
              )}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "retrievals"}
              className={`sp-admin-tab ${activeTab === "retrievals" ? "is-active" : ""}`}
              onClick={() => setActiveTab("retrievals")}
            >
              <Globe size={14} aria-hidden="true" />
              <span>Portals</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "reports"}
              className={`sp-admin-tab ${activeTab === "reports" ? "is-active" : ""}`}
              onClick={() => setActiveTab("reports")}
            >
              <Flag size={14} aria-hidden="true" />
              <span>Reports</span>
              {dashboardStats.openReports > 0 && (
                <span className="sp-admin-tab-pill">{dashboardStats.openReports}</span>
              )}
            </button>
          </div>

          <button
            type="button"
            className="sp-admin-refresh-btn"
            onClick={handleRefreshAll}
            disabled={loadingReviews || loadingSources || loadingRetrievals}
          >
            <RefreshCw
              size={14}
              className={loadingReviews || loadingSources ? "sp-spin" : ""}
              aria-hidden="true"
            />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {banner && (
        <div
          className={`alert-banner ${banner.kind === "danger" ? "danger-banner" : "success-banner"}`}
        >
          {banner.kind === "danger" ? <AlertCircle size={18} /> : <CheckCircle2 size={18} />}
          <span>{banner.message}</span>
        </div>
      )}

      {refreshWarning && (
        <div className="alert-banner warning-banner">
          <AlertCircle size={18} />
          <span>{refreshWarning}</span>
        </div>
      )}

      {activeTab === "overview" && (
        <>
          {/* Row 1: 5 Soft-Tinted KPI Tiles + Quick Action Card */}
          <div className="sp-admin-kpi-grid">
            <button
              type="button"
              className="sp-admin-kpi-tile is-amber"
              onClick={() => setActiveTab("retrievals")}
            >
              <span className="sp-admin-kpi-icon is-amber">
                <Globe size={18} aria-hidden="true" />
              </span>
              <strong className="sp-admin-kpi-num">{retrievalSources.length}</strong>
              <span className="sp-admin-kpi-label">Monitored Portals</span>
              <span className="sp-admin-kpi-sub">{dashboardStats.totalRetrievals} total crawls</span>
            </button>

            <button
              type="button"
              className="sp-admin-kpi-tile is-gold"
              onClick={() => {
                handleFilterChange("reviewable");
                setActiveTab("reviews");
              }}
            >
              <span className="sp-admin-kpi-icon is-gold">
                <ClipboardList size={18} aria-hidden="true" />
              </span>
              <strong className="sp-admin-kpi-num">{dashboardStats.actionable}</strong>
              <span className="sp-admin-kpi-label">Actionable Queue</span>
              <span className="sp-admin-kpi-sub">
                {dashboardStats.clarification} clarifications
              </span>
            </button>

            <button
              type="button"
              className="sp-admin-kpi-tile is-green"
              onClick={() => {
                handleFilterChange(VersionStatus.APPROVED);
                setActiveTab("reviews");
              }}
            >
              <span className="sp-admin-kpi-icon is-green">
                <CheckCircle2 size={18} aria-hidden="true" />
              </span>
              <strong className="sp-admin-kpi-num">{dashboardStats.approved}</strong>
              <span className="sp-admin-kpi-label">Approved Versions</span>
              <span className="sp-admin-kpi-sub">Published to students</span>
            </button>

            <button
              type="button"
              className="sp-admin-kpi-tile is-neutral"
              onClick={() => setActiveTab("retrievals")}
            >
              <span className="sp-admin-kpi-icon is-neutral">
                <Activity size={18} aria-hidden="true" />
              </span>
              <strong className="sp-admin-kpi-num">
                {dashboardStats.successRate !== null ? `${dashboardStats.successRate}%` : "-"}
              </strong>
              <span className="sp-admin-kpi-label">Crawl Health</span>
              <span className="sp-admin-kpi-sub">
                {dashboardStats.totalSuccess} ok · {dashboardStats.totalFailed} failed
              </span>
            </button>

            <button
              type="button"
              className="sp-admin-kpi-tile is-rose"
              onClick={() => setActiveTab("reports")}
            >
              <span className="sp-admin-kpi-icon is-rose">
                <Flag size={18} aria-hidden="true" />
              </span>
              <strong className="sp-admin-kpi-num">{dashboardStats.openReports}</strong>
              <span className="sp-admin-kpi-label">Open Reports</span>
              <span className="sp-admin-kpi-sub">{adminReports.length} submitted total</span>
            </button>

            <div className="sp-admin-cta-tile">
              <div className="sp-admin-cta-copy">
                <h3>Review Pending Drafts</h3>
                <p>Verify extracted rules against official snapshots before publishing.</p>
              </div>
              <button
                type="button"
                className="sp-admin-cta-btn"
                onClick={() => {
                  handleFilterChange("reviewable");
                  setActiveTab("reviews");
                }}
              >
                <span>Open Queue</span>
                <ArrowRight size={14} aria-hidden="true" />
              </button>
            </div>
          </div>

          {/* Row 2: Analytics — Grouped Bar Chart + Segmented Donut Chart */}
          <div className="sp-admin-charts-grid">
            <section className="sp-admin-panel" aria-label="Portal crawl activity">
              <div className="sp-admin-panel-head">
                <div>
                  <h3 className="sp-admin-panel-title">Portal Crawl Activity</h3>
                  <p className="sp-admin-panel-sub">Succeeded vs. failed retrievals per sponsor</p>
                </div>
                <button
                  type="button"
                  className="sp-admin-link-btn"
                  onClick={() => setActiveTab("retrievals")}
                >
                  Inspect Portals
                </button>
              </div>

              {retrievalSources.length === 0 ? (
                <p className="text-sm text-muted">No scholarship portals configured yet.</p>
              ) : (
                <>
                  <div className="sp-admin-barchart">
                    {retrievalSources.map((src) => {
                      const okPct = Math.round(
                        (src.success_count / dashboardStats.maxSourceCount) * 100
                      );
                      const failPct = Math.round(
                        (src.failed_count / dashboardStats.maxSourceCount) * 100
                      );
                      const shortName =
                        src.source_name.length > 14
                          ? `${src.source_name.slice(0, 13)}…`
                          : src.source_name;
                      return (
                        <button
                          key={src.source_id}
                          type="button"
                          className={`sp-admin-bar-col ${selectedSourceId === src.source_id ? "is-selected" : ""}`}
                          onClick={() => {
                            handleSelectSource(src.source_id);
                            setActiveTab("retrievals");
                          }}
                          title={`${src.source_name}: ${src.success_count} succeeded, ${src.failed_count} failed`}
                        >
                          <div className="sp-admin-bar-pair">
                            <div className="sp-admin-bar-track">
                              <span
                                className="sp-admin-bar-fill is-ok"
                                style={{ height: `${Math.max(okPct, src.success_count > 0 ? 8 : 0)}%` }}
                              />
                            </div>
                            <div className="sp-admin-bar-track">
                              <span
                                className="sp-admin-bar-fill is-fail"
                                style={{ height: `${Math.max(failPct, src.failed_count > 0 ? 8 : 0)}%` }}
                              />
                            </div>
                          </div>
                          <span className="sp-admin-bar-val">{src.total_retrievals}</span>
                          <span className="sp-admin-bar-name">{shortName}</span>
                        </button>
                      );
                    })}
                  </div>
                  <div className="sp-admin-chart-legend">
                    <span>
                      <i className="sp-legend-dot is-ok" /> Succeeded ({dashboardStats.totalSuccess})
                    </span>
                    <span>
                      <i className="sp-legend-dot is-fail" /> Failed ({dashboardStats.totalFailed})
                    </span>
                  </div>
                </>
              )}
            </section>

            <section className="sp-admin-panel" aria-label="Review queue breakdown">
              <div className="sp-admin-panel-head">
                <div>
                  <h3 className="sp-admin-panel-title">Review Breakdown</h3>
                  <p className="sp-admin-panel-sub">Distribution across candidate versions</p>
                </div>
                <span className="sp-admin-pill-muted">Live</span>
              </div>

              <div className="sp-admin-donut-wrap">
                <div className="sp-admin-donut-svg-box">
                  <svg viewBox="0 0 144 144" className="sp-admin-donut-svg" aria-hidden="true">
                    <circle
                      cx="72"
                      cy="72"
                      r={donutRadius}
                      fill="none"
                      stroke="rgba(12, 11, 8, 0.08)"
                      strokeWidth="14"
                    />
                    {dashboardStats.totalVersions > 0 &&
                      dashboardStats.donutSegments.map((seg) => {
                        if (seg.count === 0) return null;
                        const fraction = seg.count / dashboardStats.totalVersions;
                        const segLen = Math.max(fraction * donutCircumference - 3, 2);
                        const dashOffset = -donutRunningOffset;
                        donutRunningOffset += fraction * donutCircumference;
                        return (
                          <circle
                            key={seg.key}
                            cx="72"
                            cy="72"
                            r={donutRadius}
                            fill="none"
                            stroke={seg.color}
                            strokeWidth="14"
                            strokeLinecap="round"
                            strokeDasharray={`${segLen} ${donutCircumference}`}
                            strokeDashoffset={dashOffset}
                            transform="rotate(-90 72 72)"
                          />
                        );
                      })}
                  </svg>
                  <div className="sp-admin-donut-center">
                    <strong>{dashboardStats.totalVersions}</strong>
                    <span>Total Items</span>
                  </div>
                </div>

                <ul className="sp-admin-donut-legend">
                  {dashboardStats.donutSegments.map((seg) => {
                    const pct =
                      dashboardStats.totalVersions > 0
                        ? Math.round((seg.count / dashboardStats.totalVersions) * 100)
                        : 0;
                    return (
                      <li key={seg.key}>
                        <span className="sp-donut-swatch" style={{ backgroundColor: seg.color }} />
                        <span className="sp-donut-pct">{pct}%</span>
                        <span className="sp-donut-name">{seg.label}</span>
                        <span className="sp-donut-count">{seg.count}</span>
                      </li>
                    );
                  })}
                </ul>
              </div>

              <div className="sp-admin-panel-foot">
                <span className="text-sm text-muted">
                  Rule 3: All versions require human sign-off
                </span>
                <button
                  type="button"
                  className="sp-admin-cta-btn is-sm"
                  onClick={() => setActiveTab("reviews")}
                >
                  <span>Manage Queue</span>
                  <ArrowRight size={13} aria-hidden="true" />
                </button>
              </div>
            </section>
          </div>

          {/* Row 3: Pending Review List (Left) + Recent Portal Retrievals Table (Right) */}
          <div className="sp-admin-bottom-grid">
            <section className="sp-admin-panel" aria-label="Recent actionable review items">
              <div className="sp-admin-panel-head">
                <h3 className="sp-admin-panel-title">Pending Reviews</h3>
                <button
                  type="button"
                  className="sp-admin-link-btn"
                  onClick={() => {
                    handleFilterChange("reviewable");
                    setActiveTab("reviews");
                  }}
                >
                  View All
                </button>
              </div>

              {loadingReviews && dashboardStats.recentActionable.length === 0 ? (
                <p className="text-sm text-muted">Loading queue...</p>
              ) : dashboardStats.recentActionable.length === 0 ? (
                <p className="text-sm text-muted">All caught up! No pending reviews right now.</p>
              ) : (
                <div className="sp-admin-mini-list">
                  {dashboardStats.recentActionable.map((item) => {
                    const initials = item.provider
                      .split(/\s+/)
                      .slice(0, 2)
                      .map((w) => w[0])
                      .join("")
                      .toUpperCase();
                    return (
                      <button
                        key={item.id}
                        type="button"
                        className="sp-admin-mini-row"
                        onClick={() => jumpToReviewItem(item)}
                      >
                        <span className="sp-admin-mini-avatar" aria-hidden="true">
                          {initials || "SP"}
                        </span>
                        <span className="sp-admin-mini-copy">
                          <strong className="line-clamp-1">{item.title}</strong>
                          <small>{item.provider}</small>
                        </span>
                        <VersionStatusBadge status={item.review_status} />
                      </button>
                    );
                  })}
                </div>
              )}
            </section>

            <section className="sp-admin-panel" aria-label="Recent portal retrievals">
              <div className="sp-admin-panel-head">
                <div>
                  <h3 className="sp-admin-panel-title">
                    Recent Retrievals{selectedSource ? ` · ${selectedSource.source_name}` : ""}
                  </h3>
                </div>
                <div className="sp-admin-table-tools">
                  <div className="sp-admin-search-mini">
                    <Search size={14} aria-hidden="true" />
                    <input
                      type="text"
                      placeholder="Search URL or status…"
                      value={retrievalSearch}
                      onChange={(e) => setRetrievalSearch(e.target.value)}
                      aria-label="Filter recent retrievals"
                    />
                  </div>
                  <button
                    type="button"
                    className="sp-admin-link-btn"
                    onClick={() => setActiveTab("retrievals")}
                  >
                    All Portals
                  </button>
                </div>
              </div>

              {loadingRetrievals ? (
                <p className="text-sm text-muted">Loading retrieval history...</p>
              ) : filteredRetrievals.length === 0 ? (
                <p className="text-sm text-muted">
                  No retrievals match for {selectedSource?.source_name ?? "this portal"}.
                </p>
              ) : (
                <div className="sp-admin-table-wrap">
                  <table className="sp-admin-table">
                    <thead>
                      <tr>
                        <th>Target URL</th>
                        <th>HTTP</th>
                        <th>Retrieved</th>
                        <th>Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {filteredRetrievals.slice(0, 6).map((ret) => {
                        const safeRetUrl = sanitizeExternalPortalUrl(ret.url);
                        return (
                        <tr key={ret.id}>
                          <td>
                            {safeRetUrl ? (
                              <a
                                href={safeRetUrl}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="sp-admin-url-cell"
                                title={safeRetUrl}
                              >
                                {safeRetUrl.replace(/^https?:\/\/(www\.)?/, "")}
                                <ExternalLink size={11} aria-hidden="true" />
                              </a>
                            ) : (
                              <span className="sp-admin-url-cell text-muted">{ret.url}</span>
                            )}
                          </td>
                          <td className="font-mono">{ret.http_status_code ?? "-"}</td>
                          <td>{formatDateTime(ret.retrieved_at)}</td>
                          <td>
                            {ret.status === RetrievalStatus.SUCCESS ? (
                              <Badge variant="success">Success</Badge>
                            ) : ret.status === RetrievalStatus.FAILED ? (
                              <Badge variant="danger">Failed</Badge>
                            ) : (
                              <Badge variant="warning">{ret.status}</Badge>
                            )}
                          </td>
                        </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </div>
        </>
      )}

      {/* Tab 2: Portals & Source Health */}
      {activeTab === "retrievals" && (
        <>
          <AdminPortalsPanel
            sources={retrievalSources}
            selectedSourceId={selectedSourceId}
            retrievals={retrievals}
            loadingSources={loadingSources}
            loadingRetrievals={loadingRetrievals}
            sourcesError={sourcesError}
            retrievalsError={retrievalsError}
            onSelectSource={handleSelectSource}
            onRefreshAll={async () => {
              await loadRetrievalSources();
              if (selectedSourceId) {
                await loadRetrievals(selectedSourceId, retrievalPage);
              }
            }}
            onRefreshReviews={async () => {
              await loadQueue(
                statusFilterRef.current,
                pageRef.current,
                providerFilterRef.current
              );
            }}
          />
          {(retrievalPage > 0 ||
            (selectedSource !== null &&
              (retrievalPage + 1) * RETRIEVAL_PAGE_SIZE < selectedSource.total_retrievals)) && (
            <PaginationControls
              page={retrievalPage}
              totalPages={
                selectedSource
                  ? Math.ceil(selectedSource.total_retrievals / RETRIEVAL_PAGE_SIZE)
                  : undefined
              }
              canNext={
                selectedSource === null ||
                (retrievalPage + 1) * RETRIEVAL_PAGE_SIZE < selectedSource.total_retrievals
              }
              loading={loadingRetrievals}
              onPageChange={setRetrievalPage}
            />
          )}
        </>
      )}

      {/* Tab 3: Full Scholarship Version Review Queue */}
      {activeTab === "reviews" && (
      <Card
        title="Scholarship Version Review Queue"
        subtitle="Compare extracted draft fields against captured snapshots and record auditable sign-offs"
      >
        <AdminTriageBar
          activeStatus={statusFilter}
          searchQuery={searchQuery}
          selectedSourceId={sourceFilterId}
          sources={retrievalSources}
          onStatusChange={(next) => handleFilterChange(next)}
          onSearchChange={(q) => {
            setSearchQuery(q);
            setPage(0);
          }}
          onSourceChange={(srcId) => {
            setSourceFilterId(srcId);
            setPage(0);
          }}
        />

        {reviewsError ? (
          <div className="alert-banner danger-banner">
            <AlertCircle size={18} />
            <span>{reviewsError}</span>
          </div>
        ) : loadingReviews ? (
          <p className="text-sm text-muted">Loading candidate versions...</p>
        ) : reviews.length === 0 ? (
          <p className="text-sm text-muted">
            No scholarship versions match the "
            {PHASE5_TRIAGE_TABS.find((o) => o.value === statusFilter)?.label ?? statusFilter}" filter.
          </p>
        ) : (
          <div className="review-queue-list">
            {reviews.map((rev) => {
              const itemId = rev.id;
              const detail = detailsById[itemId];
              const isExpanded = expandedId === itemId;
              const isClarificationOnly = rev.version_id === null;
              const isTerminal =
                rev.review_status === VersionStatus.APPROVED ||
                rev.review_status === VersionStatus.REJECTED ||
                rev.review_status === VersionStatus.ARCHIVED;
              const isSubmitting = Boolean(submittingIds[rev.version_id ?? itemId]);
              const isReextracting = Boolean(reextractingIds[itemId]);
              const versionKey = rev.version_id ?? itemId;
              const pastDeadlineRequiresOverride = Boolean(rev.deadline_passed || rev.is_past_cycle);
              const pastOverrideReady =
                !pastDeadlineRequiresOverride ||
                (Boolean(allowPastById[versionKey]) &&
                  (pastOverrideReasonById[versionKey] ?? "").trim().length > 0);
              const conflictWarnings = (detail?.extraction_warnings ?? []).filter(
                (w) => w.code === "CROSS_SOURCE_CONFLICT"
              );
              const standardWarnings = (detail?.extraction_warnings ?? []).filter(
                (w) => w.code !== "CROSS_SOURCE_CONFLICT"
              );
              const hasCrossSourceConflict = conflictWarnings.length > 0;
              const selectedSnapDoc = selectedSnapshotDocById[itemId] ?? "all";

              return (
                <div key={itemId} className="review-card">
                  <div className="review-card-header">
                    <div>
                      <div className="review-meta-line">
                        <span className="provider-name">{rev.provider}</span>
                        <span className="cycle-badge">
                          {rev.application_cycle && rev.version_number !== null
                            ? `Cycle: ${rev.application_cycle} (v${rev.version_number})`
                            : "Cycle: Unspecified (Clarification)"}
                        </span>
                        <VersionStatusBadge status={rev.review_status} />
                        {rev.ai_verification_status === "ai_pending" && (
                          <Badge variant="warning">AI Unavailable / Manual Review</Badge>
                        )}
                        {rev.has_conflicts && (
                          <Badge variant="danger">Conflicts Flagged</Badge>
                        )}
                        {rev.deadline_passed && (
                          <Badge variant="danger">DEADLINE PASSED</Badge>
                        )}
                        {!rev.deadline_passed && rev.is_past_cycle && (
                          <Badge variant="danger">PAST CYCLE</Badge>
                        )}
                        {rev.deadline_missing && (
                          <Badge variant="warning">Deadline Missing</Badge>
                        )}
                        {rev.freshness === FreshnessStatus.UNCERTAIN ? (
                          <Badge variant="warning">Freshness uncertain</Badge>
                        ) : (
                          <Badge variant="success">Verified</Badge>
                        )}
                      </div>
                      <h3 className="review-title">{rev.title}</h3>
                      <div className="review-submeta">
                        {(() => {
                          const safePortalUrl = sanitizeExternalPortalUrl(rev.official_portal_url);
                          return safePortalUrl ? (
                            <a
                              href={safePortalUrl}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="source-url-link"
                            >
                              Source URL: {safePortalUrl} <ExternalLink size={12} />
                            </a>
                          ) : (
                            <span className="source-url-link text-muted">
                              Source URL: {rev.official_portal_url}
                            </span>
                          );
                        })()}
                        <span>Deadline: {formatDateTime(rev.deadline)}</span>
                        <span>Retrieved: {formatDateTime(rev.retrieved_at)}</span>
                      </div>
                    </div>

                    <div className="jev-score-box">
                      <span className="jev-box-label">Evidence Verification Summary:</span>
                      {rev.latest_jev_verdict ? (
                        <JevVerdictBadge verdict={rev.latest_jev_verdict} />
                      ) : (
                        <Badge variant="neutral">Awaiting Verification</Badge>
                      )}
                      <div className="jev-confidence-score">
                        Linked checks: <strong>{rev.evidence_check_count}</strong>
                      </div>
                      <div className="sp-review-header-btns">
                        {rev.retrieval_id && !isTerminal && (
                          <ReextractProviderControl
                            retrievalId={rev.retrieval_id}
                            busy={isReextracting || isSubmitting}
                            onReextract={(retId, provider) =>
                              void handleReextract(retId, itemId, provider)
                            }
                          />
                        )}
                        <Button
                          variant="secondary"
                          size="sm"
                          onClick={() => void handleToggleDetail(itemId)}
                        >
                          {isExpanded ? (
                            <>
                              Hide Details <ChevronUp size={14} style={{ marginLeft: 4 }} />
                            </>
                          ) : (
                            <>
                              {isClarificationOnly
                                ? "Inspect Clarification & Snapshot"
                                : "Inspect Draft & Snapshot"}{" "}
                              <ChevronDown size={14} style={{ marginLeft: 4 }} />
                            </>
                          )}
                        </Button>
                      </div>
                    </div>
                  </div>

                  {isExpanded && (
                    <div className="review-detail-panel">
                      {detailLoadingIds[itemId] && !detail ? (
                        <p className="text-sm text-muted">
                          Loading captured snapshot and details...
                        </p>
                      ) : detail ? (
                        <>
                          {detail.description && (
                            <p className="review-detail-description">{detail.description}</p>
                          )}

                          {conflictWarnings.length > 0 && (
                            <div className="sp-conflict-stack" role="alert" aria-label="Cross-source conflicts">
                              {conflictWarnings.map((w, idx) => {
                                const parsed = isConflictDetails(w.details) ? w.details : null;
                                const higher = parsed?.higher_precedence ?? null;
                                const lower = parsed?.lower_precedence ?? null;
                                return (
                                  <div key={`conflict-${idx}`} className="sp-conflict-card">
                                    <div className="sp-conflict-head">
                                      <AlertCircle size={15} aria-hidden="true" />
                                      <strong>
                                        Cross-Source Conflict
                                        {w.field ? `: ${w.field}` : ""}
                                        {parsed?.study_level_scope && parsed.study_level_scope.length > 0
                                          ? ` (${parsed.study_level_scope.join(", ")})`
                                          : ""}
                                      </strong>
                                      <span className="sp-conflict-blocker-tag">
                                        Publish Blocker
                                      </span>
                                    </div>
                                    {higher && lower ? (
                                      <div className="sp-conflict-compare-grid">
                                        <div className="sp-conflict-side is-retained">
                                          <div className="sp-conflict-side-head">
                                            <span className="sp-conflict-rank">
                                              Retained (Higher Precedence)
                                            </span>
                                            <ProvenancePill
                                              sourceType={higher.source_type}
                                              sourceUrl={higher.url}
                                              sourceDocHash={higher.content_hash}
                                            />
                                          </div>
                                          <code className="sp-conflict-val">
                                            {higher.operator} {formatRuleValue(higher.value)}
                                          </code>
                                          {higher.source_excerpt && (
                                            <blockquote className="crit-excerpt">
                                              "{higher.source_excerpt}"
                                            </blockquote>
                                          )}
                                        </div>
                                        <div className="sp-conflict-side is-competing">
                                          <div className="sp-conflict-side-head">
                                            <span className="sp-conflict-rank">
                                              Competing Source
                                            </span>
                                            <ProvenancePill
                                              sourceType={lower.source_type}
                                              sourceUrl={lower.url}
                                              sourceDocHash={lower.content_hash}
                                            />
                                          </div>
                                          <code className="sp-conflict-val">
                                            {lower.operator} {formatRuleValue(lower.value)}
                                          </code>
                                          {lower.source_excerpt && (
                                            <blockquote className="crit-excerpt">
                                              "{lower.source_excerpt}"
                                            </blockquote>
                                          )}
                                        </div>
                                      </div>
                                    ) : (
                                      <p className="sp-conflict-fallback">{w.message}</p>
                                    )}
                                  </div>
                                );
                              })}
                            </div>
                          )}

                          {standardWarnings.length > 0 && (
                            <div className="sp-review-warnings" role="status" aria-label="Extraction warnings">
                              {standardWarnings.map((w, idx) => (
                                <span
                                  key={`${w.code}-${idx}`}
                                  className={`sp-warning-pill is-${w.severity || "warning"}`}
                                  title={w.code}
                                >
                                  <AlertCircle size={13} aria-hidden="true" />
                                  <span>
                                    <strong>{w.code.replace(/_/g, " ")}:</strong> {w.message}
                                  </span>
                                </span>
                              ))}
                            </div>
                          )}

                          {detail.clarification_notes.length > 0 && (
                            <div className="alert-banner warning-banner">
                              <HelpCircle size={18} />
                              <div>
                                <strong>Clarification Notes:</strong>{" "}
                                {detail.clarification_notes.join(" | ")}
                              </div>
                            </div>
                          )}

                          {(detail.field_restrictions ||
                            (detail.study_destinations && detail.study_destinations.length > 0) ||
                            Boolean(detail.coverage_details?.bond_summary)) && (
                            <div className="sp-field-restrictions-box">
                              {detail.field_restrictions?.excluded_fields &&
                                detail.field_restrictions.excluded_fields.length > 0 && (
                                  <div className="sp-fr-row">
                                    <span className="sp-fr-label">
                                      Excluded Fields
                                      {detail.field_restrictions.excluded_applies_to_levels &&
                                      detail.field_restrictions.excluded_applies_to_levels.length > 0
                                        ? ` (${detail.field_restrictions.excluded_applies_to_levels.join(", ")})`
                                        : ""}
                                      :
                                    </span>
                                    <div className="sp-fr-chips">
                                      {detail.field_restrictions.excluded_fields.map((field) => (
                                        <span key={field} className="sp-excl-chip">
                                          {field}
                                        </span>
                                      ))}
                                    </div>
                                    {detail.field_restrictions.exception_note && (
                                      <span className="sp-fr-note">
                                        {detail.field_restrictions.exception_note}
                                      </span>
                                    )}
                                  </div>
                                )}

                              {detail.field_restrictions?.eligible_fields &&
                                detail.field_restrictions.eligible_fields.length > 0 && (
                                  <div className="sp-fr-row">
                                    <span className="sp-fr-label">
                                      Eligible Fields ({detail.field_restrictions.eligible_fields.length}):
                                    </span>
                                    <div className="sp-fr-chips">
                                      {detail.field_restrictions.eligible_fields
                                        .slice(0, 12)
                                        .map((field) => (
                                          <span key={field} className="sp-elig-chip">
                                            {field}
                                          </span>
                                        ))}
                                      {detail.field_restrictions.eligible_fields.length > 12 && (
                                        <span className="sp-fr-note">
                                          +{detail.field_restrictions.eligible_fields.length - 12} more
                                        </span>
                                      )}
                                    </div>
                                  </div>
                                )}

                              {detail.study_destinations && detail.study_destinations.length > 0 && (
                                <div className="sp-fr-row">
                                  <span className="sp-fr-label">Study Destinations:</span>
                                  <span className="sp-fr-text">
                                    {detail.study_destinations.join(", ")}
                                  </span>
                                </div>
                              )}

                              {typeof detail.coverage_details?.bond_summary === "string" &&
                                detail.coverage_details.bond_summary.trim() !== "" && (
                                  <div className="sp-fr-row">
                                    <span className="sp-fr-label">Service Bond:</span>
                                    <span className="sp-fr-text">
                                      {detail.coverage_details.bond_summary}
                                    </span>
                                  </div>
                                )}
                            </div>
                          )}

                          {detail.version_id && (
                            <>
                              <VersionDiffPanel versionId={detail.version_id} />
                              <VersionLifecyclePanel
                                scholarshipId={detail.scholarship_id}
                                currentVersionId={detail.version_id}
                                currentStatus={String(detail.review_status)}
                                onVersionChanged={(updatedDetail) => {
                                  setDetailsById((prev) => ({
                                    ...prev,
                                    [updatedDetail.id]: updatedDetail,
                                  }));
                                  void loadQueue(
                                    statusFilterRef.current,
                                    pageRef.current,
                                    providerFilterRef.current,
                                    searchQueryRef.current,
                                    sourceFilterIdRef.current
                                  );
                                  void loadOverviewSummary();
                                }}
                              />
                            </>
                          )}

                          {detail.version_id && !isTerminal && (editingId===itemId
                            ? <DraftEditor key={itemId} detail={detail} busy={isSubmitting}
                                cancel={()=>setEditingId(null)}
                                save={(payload,verify)=>void changeDraft(itemId,verify,payload)}/>
                            : <div className="review-edit-actions">
                                <Button size="sm" disabled={isSubmitting || isReextracting} onClick={()=>setEditingId(itemId)}>Edit Draft</Button>
                                <Button size="sm" disabled={isSubmitting || isReextracting} onClick={()=>void changeDraft(itemId,true)}>Re-verify Evidence</Button>
                                {detail.retrieval_id && (
                                  <ReextractProviderControl
                                    retrievalId={detail.retrieval_id}
                                    busy={isSubmitting || isReextracting}
                                    onReextract={(retId, provider) =>
                                      void handleReextract(retId, itemId, provider)
                                    }
                                  />
                                )}
                              </div>)}

                          <div className="review-detail-grid">
                            <div className="extracted-criteria-box">
                              <span className="box-title">
                                Extracted Criteria ({detail.requirements.length})
                              </span>
                              {detail.requirements.length === 0 ? (
                                <p className="text-sm text-muted">
                                  No structured requirements attached.
                                </p>
                              ) : (
                                <div className="sp-tier-groups">
                                  {groupByStudyLevel(detail.requirements).map((group) => (
                                    <div key={group.label} className="sp-tier-group">
                                      <div className="sp-tier-group-head">
                                        <span className="sp-tier-badge">{group.label}</span>
                                        <span className="sp-tier-count">
                                          {group.items.length} rule{group.items.length === 1 ? "" : "s"}
                                        </span>
                                      </div>
                                      <div className="extracted-criteria-list">
                                        {group.items.map((req) => {
                                          const insight = detail.requirement_verifications?.find(
                                            (v) => v.requirement_id === req.id
                                          );
                                          return (
                                            <div key={req.id} className="extracted-crit-item">
                                              <div className="crit-item-head">
                                                <div className="sp-crit-head-left">
                                                  <strong>
                                                    {req.type}{" "}
                                                    {req.is_mandatory ? "(Mandatory)" : "(Optional)"}
                                                    {req.is_subjective ? " · Subjective" : ""}
                                                  </strong>
                                                  <ProvenancePill
                                                    sourceType={insight?.source_type}
                                                    sourceUrl={insight?.source_url}
                                                    sourceDocHash={insight?.source_doc_hash}
                                                  />
                                                </div>
                                                <code>
                                                  {req.operator} {formatRuleValue(req.value)}
                                                </code>
                                              </div>
                                              {req.uncertainty_note && (
                                                <p className="sp-crit-uncertainty">
                                                  {req.uncertainty_note}
                                                </p>
                                              )}
                                              <VerificationEvidence insight={insight} />
                                              {detail.version_id && insight && (
                                                <EvidenceOverrideControl
                                                  versionId={detail.version_id}
                                                  insight={insight}
                                                  editable={!isTerminal}
                                                  onUpdated={(updatedDetail) => {
                                                    setDetailsById((prev) => ({
                                                      ...prev,
                                                      [itemId]: updatedDetail,
                                                    }));
                                                    setBanner({
                                                      kind: "success",
                                                      message: "Evidence check override saved and logged.",
                                                    });
                                                  }}
                                                />
                                              )}
                                              {req.source_excerpt && (
                                                <blockquote className="crit-excerpt">
                                                  "{req.source_excerpt}"
                                                </blockquote>
                                              )}
                                            </div>
                                          );
                                        })}
                                      </div>
                                    </div>
                                  ))}
                                </div>
                              )}

                              <span className="box-title" style={{ marginTop: "1rem" }}>
                                Required Documents ({detail.required_documents.length})
                              </span>
                              {detail.required_documents.length === 0 ? (
                                <p className="text-sm text-muted">
                                  No required documents attached.
                                </p>
                              ) : (
                                <ul className="review-doc-list">
                                  {detail.required_documents.map((doc) => (
                                    <li key={doc.id} className="sp-review-doc-row">
                                      <div>
                                        <span className="sp-tier-badge is-inline">
                                          {getScopeLabel(doc.study_level_scope)}
                                        </span>{" "}
                                        <strong>{doc.name}</strong>{" "}
                                        {doc.is_mandatory ? "(Mandatory)" : "(Optional)"}
                                        {doc.format_instructions
                                          ? `: ${doc.format_instructions}`
                                          : ""}
                                      </div>
                                      <ProvenancePill
                                        sourceType={doc.source_type}
                                        sourceUrl={doc.source_url}
                                        sourceDocHash={doc.source_doc_hash}
                                      />
                                    </li>
                                  ))}
                                </ul>
                              )}
                            </div>

                            <div className="extracted-criteria-box">
                              <span className="box-title">
                                <FileText size={13} style={{ marginRight: 4 }} />
                                Captured Cleaned Source Snapshot
                              </span>
                              {detail.content_hash && (
                                <div className="text-sm font-mono" style={{ marginBottom: "0.4rem" }}>
                                  Bundle Hash: {detail.content_hash}
                                </div>
                              )}
                              {detail.source_documents && detail.source_documents.length > 0 && (
                                <div
                                  className="sp-source-docs-bar"
                                  role="group"
                                  aria-label="Crawled source documents"
                                >
                                  {detail.source_documents.length > 1 && (
                                    <button
                                      type="button"
                                      className={`sp-source-doc-chip ${selectedSnapDoc === "all" ? "is-active" : ""}`}
                                      onClick={() =>
                                        setSelectedSnapshotDocById((prev) => ({
                                          ...prev,
                                          [itemId]: "all",
                                        }))
                                      }
                                    >
                                      All Docs ({detail.source_documents.length})
                                    </button>
                                  )}
                                  {detail.source_documents.map((sdoc) => {
                                    const active =
                                      selectedSnapDoc === sdoc.doc_id ||
                                      (detail.source_documents!.length === 1 &&
                                        selectedSnapDoc === "all");
                                    return (
                                      <div
                                        key={sdoc.doc_id}
                                        className={`sp-source-doc-chip-wrap ${active ? "is-active" : ""}`}
                                      >
                                        <button
                                          type="button"
                                          className={`sp-source-doc-chip ${active ? "is-active" : ""}`}
                                          onClick={() =>
                                            setSelectedSnapshotDocById((prev) => ({
                                              ...prev,
                                              [itemId]: sdoc.doc_id,
                                            }))
                                          }
                                          title={sdoc.title || sdoc.url}
                                        >
                                          <span>{formatSourceTypeLabel(sdoc.source_type)}</span>
                                          {sdoc.content_hash && (
                                            <code>{sdoc.content_hash.slice(0, 8)}</code>
                                          )}
                                        </button>
                                        {(() => {
                                          const safeDocUrl = sanitizeExternalPortalUrl(sdoc.url);
                                          return safeDocUrl ? (
                                            <a
                                              href={safeDocUrl}
                                              target="_blank"
                                              rel="noopener noreferrer"
                                              className="sp-source-doc-ext"
                                              aria-label={`Open ${formatSourceTypeLabel(sdoc.source_type)} source URL`}
                                              title={safeDocUrl}
                                            >
                                              <ExternalLink size={11} aria-hidden="true" />
                                            </a>
                                          ) : null;
                                        })()}
                                      </div>
                                    );
                                  })}
                                </div>
                              )}
                              <pre className="snapshot-preview-box">
                                {getSelectedSnapshotSlice(
                                  detail.cleaned_snapshot,
                                  detail.source_documents,
                                  selectedSnapDoc
                                )}
                              </pre>

                              {detail.evidence_checks.length > 0 && (
                                <>
                                  <span className="box-title" style={{ marginTop: "1rem" }}>
                                    Jev Evidence Checks ({detail.evidence_checks.length})
                                  </span>
                                  <div className="extracted-criteria-list">
                                    {detail.evidence_checks.map((ev) => (
                                      <div key={ev.id} className="extracted-crit-item">
                                        <div className="crit-item-head">
                                          <div className="sp-crit-head-left">
                                            <JevVerdictBadge verdict={ev.jev_label} />
                                            <ProvenancePill
                                              sourceType={ev.source_type}
                                              sourceUrl={ev.source_url}
                                              sourceDocHash={ev.source_doc_hash}
                                            />
                                          </div>
                                          <span className="text-sm">
                                            Confidence: {(ev.confidence * 100).toFixed(0)}%
                                          </span>
                                        </div>
                                        {ev.evidence_excerpt && (
                                          <blockquote className="crit-excerpt">
                                            "{ev.evidence_excerpt}"
                                          </blockquote>
                                        )}
                                      </div>
                                    ))}
                                  </div>
                                </>
                              )}
                            </div>
                          </div>

                          {detail.audit_history.length > 0 && (
                            <div className="review-audit-box">
                              <span className="box-title">
                                <History size={13} style={{ marginRight: 4 }} />
                                Audit Decision Trail
                              </span>
                              <ul className="review-audit-list">
                                {detail.audit_history.map((entry) => (
                                  <li key={entry.id}>
                                    <strong>{entry.action === "version_corrected" ? "Draft corrected" :
                                      entry.action === "evidence_reverified" ? "Evidence re-verified" : entry.action}</strong> by{" "}
                                    <code>{entry.actor_id ?? "system"}</code> at{" "}
                                    {formatDateTime(entry.timestamp)}
                                    {typeof entry.changes?.notes === "string" &&
                                    entry.changes.notes
                                      ? `: "${entry.changes.notes}"`
                                      : ""}
                                  </li>
                                ))}
                              </ul>
                            </div>
                          )}
                        </>
                      ) : null}
                    </div>
                  )}

                  {/* Administrator Sign-off Actions */}
                  {isClarificationOnly ? (
                    <div className="review-actions-bar" style={{ justifyContent: "space-between", gap: "0.75rem" }}>
                      <span className="text-sm text-muted">
                        Missing application cycle: re-extract with an open cycle before publishing,
                        or dismiss this clarification if no longer active.
                      </span>
                      <div style={{ display: "flex", gap: "0.5rem", alignItems: "center", flexWrap: "wrap" }}>
                        <input
                          type="text"
                          className="review-notes-input"
                          style={{ maxWidth: 240 }}
                          placeholder="Dismissal reason (optional)…"
                          value={notesById[itemId] ?? ""}
                          onChange={(e) =>
                            setNotesById((prev) => ({ ...prev, [itemId]: e.target.value }))
                          }
                          disabled={isSubmitting}
                        />
                        <Button
                          variant="danger"
                          size="sm"
                          disabled={isSubmitting}
                          onClick={() => void handleDismissClarification(itemId)}
                        >
                          <XCircle size={14} style={{ marginRight: 4 }} /> Dismiss Clarification
                        </Button>
                      </div>
                    </div>
                  ) : (
                    <>
                      {!isTerminal && pastDeadlineRequiresOverride && (
                        <PastDeadlinePublishGuard
                          deadlinePassed={Boolean(rev.deadline_passed)}
                          isPastCycle={Boolean(rev.is_past_cycle)}
                          allowOverride={Boolean(allowPastById[versionKey])}
                          overrideReason={pastOverrideReasonById[versionKey] ?? ""}
                          onAllowOverrideChange={(checked) =>
                            setAllowPastById((prev) => ({ ...prev, [versionKey]: checked }))
                          }
                          onOverrideReasonChange={(reason) =>
                            setPastOverrideReasonById((prev) => ({
                              ...prev,
                              [versionKey]: reason,
                            }))
                          }
                        />
                      )}
                      <div className="review-actions-bar">
                        <div className="review-notes-input-wrap">
                          <label htmlFor={`notes-${itemId}`} className="action-prompt">
                            Reviewer Notes:
                          </label>
                          <input
                            id={`notes-${itemId}`}
                            type="text"
                            className="review-notes-input"
                            placeholder={
                              isTerminal
                                ? `Finalized (${rev.review_status})`
                                : "Optional sign-off or deferral reason..."
                            }
                            value={notesById[itemId] ?? ""}
                            onChange={(e) =>
                              setNotesById((prev) => ({
                                ...prev,
                                [itemId]: e.target.value,
                              }))
                            }
                            disabled={isTerminal || isSubmitting}
                          />
                          {hasCrossSourceConflict && !isTerminal && (
                            <label className="sp-conflict-ack-label">
                              <input
                                type="checkbox"
                                checked={Boolean(ackConflictsById[rev.version_id ?? itemId])}
                                onChange={(e) => {
                                  const key = rev.version_id ?? itemId;
                                  setAckConflictsById((prev) => ({
                                    ...prev,
                                    [key]: e.target.checked,
                                  }));
                                }}
                                disabled={isSubmitting}
                              />
                              <span>
                                Acknowledge cross-source conflict(s) and publish higher-precedence values (notes required)
                              </span>
                            </label>
                          )}
                        </div>
                        <div className="action-buttons-group">
                          <Button
                            variant="primary"
                            size="sm"
                            onClick={() => void handleDecision(rev, "approve")}
                            disabled={isTerminal || isSubmitting || !pastOverrideReady}
                          >
                            <CheckCircle2 size={14} style={{ marginRight: 4 }} /> Approve Version
                          </Button>

                          <Button
                            variant="secondary"
                            size="sm"
                            onClick={() => void handleDecision(rev, "defer")}
                            disabled={
                              isTerminal ||
                              isSubmitting ||
                              rev.review_status === VersionStatus.DEFERRED
                            }
                          >
                            <HelpCircle size={14} style={{ marginRight: 4 }} /> Defer
                          </Button>

                          <Button
                            variant="danger"
                            size="sm"
                            onClick={() => void handleDecision(rev, "reject")}
                            disabled={isTerminal || isSubmitting}
                          >
                            <XCircle size={14} style={{ marginRight: 4 }} /> Reject
                          </Button>
                        </div>
                      </div>
                    </>
                  )}
                </div>
              );
            })}
          </div>
        )}

        {(page > 0 || hasMoreReviews) && (
          <PaginationControls
            page={page}
            canNext={hasMoreReviews}
            loading={loadingReviews}
            onPageChange={setPage}
          />
        )}
      </Card>
      )}

      {/* Tab 4: Student Support Reports */}
      {activeTab === "reports" && <AdminSupportReportsSection />}
    </div>
  );
};
