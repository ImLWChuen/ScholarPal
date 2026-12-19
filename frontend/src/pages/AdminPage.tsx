import React, { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  FileText,
  HelpCircle,
  History,
  RefreshCw,
  XCircle,
} from "lucide-react";
import {
  AdminReviewDraftUpdateRequestDto,
  RequirementVerificationInsightDto,
  dismissAdminClarification,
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
import { AdminSupportReportsSection } from "../components/AdminSupportReportsSection";
import { JevVerdictBadge, VersionStatusBadge } from "../components/StatusBadges";
import { Badge, Button, Card } from "../components/ui";
import { eligibilityKeys } from "../features/profile/hooks";
import { FreshnessStatus, RetrievalStatus, VersionStatus } from "../types";

type QueueFilter = "reviewable" | VersionStatus | "needs_clarification" | "all";

const PAGE_SIZE = 20;
const RETRIEVAL_PAGE_SIZE = 15;

const FILTER_OPTIONS: { value: QueueFilter; label: string }[] = [
  { value: "reviewable", label: "Actionable Queue" },
  { value: VersionStatus.DRAFT, label: "Draft" },
  { value: VersionStatus.PENDING, label: "Pending" },
  { value: VersionStatus.DEFERRED, label: "Deferred" },
  { value: "needs_clarification", label: "Needs Clarification" },
  { value: VersionStatus.APPROVED, label: "Approved" },
  { value: VersionStatus.REJECTED, label: "Rejected" },
  { value: "all", label: "All Versions" },
];

function isVisibleInFilter(filter: QueueFilter, status: string): boolean {
  if (filter === "all") return true;
  if (filter === "reviewable") {
    return (
      status === VersionStatus.DRAFT ||
      status === VersionStatus.PENDING ||
      status === VersionStatus.DEFERRED ||
      status === "needs_clarification"
    );
  }
  return filter === status;
}

function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleString("en-MY", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

function formatRuleValue(value: unknown): string {
  if (Array.isArray(value)) return value.join(", ");
  if (value !== null && typeof value === "object") return JSON.stringify(value);
  return String(value);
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
      <span key={k}>{k} {insight.probabilities?.[k] == null ? "—" : `${(100 * insight.probabilities[k]).toFixed(1)}%`}　</span>)}</div>}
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
      if (!deadline) payload.clear_deadline = true;
      else if (deadline !== detail.deadline?.slice(0,10)) payload.deadline = deadline+"T23:59:59Z";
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
      <label>Deadline (UTC)<input type="date" name="deadline" defaultValue={detail.deadline?.slice(0,10)}/></label>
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

export const AdminPage: React.FC = () => {
  const [statusFilter, setStatusFilter] = useState<QueueFilter>("reviewable");
  const [page, setPage] = useState<number>(0);
  const [reviews, setReviews] = useState<AdminReviewQueueItemDto[]>([]);
  const [retrievalSources, setRetrievalSources] = useState<RetrievalSourceSummaryDto[]>([]);
  const [selectedSourceId, setSelectedSourceId] = useState<string | null>(null);
  const queryClient = useQueryClient();
  const [providerFilter, setProviderFilter] = useState<string>("");
  const [hasMoreReviews, setHasMoreReviews] = useState<boolean>(false);
  const [retrievalPage, setRetrievalPage] = useState<number>(0);
  const [retrievals, setRetrievals] = useState<RetrievalHistoryItemDto[]>([]);
  const [detailsById, setDetailsById] = useState<Record<string, AdminReviewDetailDto>>({});
  const [editingId, setEditingId] = useState<string | null>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [detailLoadingIds, setDetailLoadingIds] = useState<Record<string, boolean>>({});
  const [notesById, setNotesById] = useState<Record<string, string>>({});
  const [submittingIds, setSubmittingIds] = useState<Record<string, boolean>>({});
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
  const selectedSourceIdRef = useRef<string | null>(selectedSourceId);
  selectedSourceIdRef.current = selectedSourceId;
  const retrievalPageRef = useRef<number>(retrievalPage);
  retrievalPageRef.current = retrievalPage;

  const queueReqIdRef = useRef(0);
  const sourcesReqIdRef = useRef(0);
  const retrievalReqIdRef = useRef(0);
  const cacheGenRef = useRef(0);
  const detailReqByIdRef = useRef<Record<string, number>>({});

  const loadQueue = useCallback(async (filter: QueueFilter, targetPage: number, provider?: string) => {
    const reqId = ++queueReqIdRef.current;
    setLoadingReviews(true);
    setReviewsError(null);
    try {
      const apiStatus = filter === "reviewable" ? undefined : filter;
      const queueItems = await listAdminReviews({
        status: apiStatus,
        provider: provider?.trim() || undefined,
        skip: targetPage * PAGE_SIZE,
        limit: PAGE_SIZE + 1,
      });
      if (queueReqIdRef.current !== reqId) return;
      cacheGenRef.current += 1;
      setHasMoreReviews(queueItems.length > PAGE_SIZE);
      setReviews(queueItems.slice(0, PAGE_SIZE));
      setDetailsById({});
      setEditingId(null);
      setExpandedId(null);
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
  }, []);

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

  useEffect(() => {
    void loadQueue(statusFilter, page, providerFilter).catch(() => undefined);
  }, [statusFilter, page, providerFilter, loadQueue]);

  useEffect(() => {
    void loadRetrievalSources();
  }, [loadRetrievalSources]);

  useEffect(() => {
    void loadRetrievals(selectedSourceId, retrievalPage);
  }, [selectedSourceId, retrievalPage, loadRetrievals]);

  const handleRefreshAll = () => {
    setRefreshWarning(null);
    void loadQueue(statusFilterRef.current, pageRef.current, providerFilterRef.current).catch(
      () => undefined
    );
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
        expected_revision: detailsById[versionId]?.content_revision ?? undefined,
        expected_status: item.review_status as VersionStatus,
      });
      setBanner({
        kind: "success",
        message: `Version v${item.version_number ?? "?"} (${item.title}) transitioned to "${res.review_status}" (audit: ${res.audit_log_id}).`,
      });
      setNotesById((prev) => omitKey(prev, versionId));
      if (res.review_status === VersionStatus.APPROVED) {
        void queryClient.invalidateQueries({ queryKey: eligibilityKeys.publishedList() });
      }

      const currentFilter = statusFilterRef.current;
      const currentPage = pageRef.current;
      try {
        await loadQueue(currentFilter, currentPage, providerFilterRef.current);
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

  const selectedSource =
    retrievalSources.find((src) => src.source_id === selectedSourceId) ?? null;

  return (
    <div className="page-admin">
      <div className="page-header-row">
        <div>
          <h2>Administrator Review Console</h2>
          <p className="page-subtitle">
            Inspect live source retrievals, LLM-extracted draft criteria, and Jev evidence before
            publishing versions for student discovery.
          </p>
        </div>
        <div className="admin-header-actions">
          <Button
            variant="secondary"
            size="sm"
            onClick={handleRefreshAll}
            disabled={loadingReviews || loadingSources || loadingRetrievals}
          >
            <RefreshCw size={14} style={{ marginRight: 6 }} />
            Refresh
          </Button>
          <Badge variant="neutral">Admin Role: Authorized</Badge>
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

      {/* Section 1: Recent Ingestion Retrieval History */}
      <Card
        title="Portal Retrieval History"
        subtitle="Select a scholarship portal below to inspect its dedicated crawl history"
      >
        {retrievalSources.length > 0 && (
          <div className="review-filter-bar" role="group" aria-label="Scholarship source filter">
            {retrievalSources.map((src) => (
              <button
                key={src.source_id}
                type="button"
                aria-pressed={selectedSourceId === src.source_id}
                className={`review-filter-pill ${selectedSourceId === src.source_id ? "active" : ""}`}
                onClick={() => handleSelectSource(src.source_id)}
              >
                {src.source_name} ({src.total_retrievals})
              </button>
            ))}
          </div>
        )}

        {selectedSource && (
          <div className="review-submeta" style={{ marginBottom: "0.75rem" }}>
            <span>
              Portal:{" "}
              <a
                href={selectedSource.base_url}
                target="_blank"
                rel="noreferrer"
                className="text-link text-sm"
              >
                {selectedSource.source_name} <ExternalLink size={12} />
              </a>
            </span>
            <span>Succeeded: {selectedSource.success_count}</span>
            <span>Failed: {selectedSource.failed_count}</span>
            <span>Last Retrieved: {formatDateTime(selectedSource.latest_retrieved_at)}</span>
          </div>
        )}

        {sourcesError && (
          <div className="alert-banner warning-banner" style={{ marginBottom: "0.75rem" }}>
            <AlertCircle size={18} />
            <span>{sourcesError}</span>
          </div>
        )}

        {retrievalsError ? (
          <div className="alert-banner danger-banner">
            <AlertCircle size={18} />
            <span>{retrievalsError}</span>
          </div>
        ) : loadingSources && retrievalSources.length === 0 ? (
          <p className="text-sm text-muted">Loading retrieval history...</p>
        ) : loadingRetrievals ? (
          <p className="text-sm text-muted">Loading retrieval history...</p>
        ) : retrievalSources.length === 0 ? (
          sourcesError ? null : (
            <p className="text-sm text-muted">No scholarship sources configured yet.</p>
          )
        ) : retrievals.length === 0 ? (
          <p className="text-sm text-muted">
            No crawl retrievals recorded yet for {selectedSource?.source_name ?? "this portal"}.
          </p>
        ) : (
          <>
            <div className="sources-table-container">
              <table className="sources-table">
                <thead>
                  <tr>
                    <th>Target URL</th>
                    <th>Outcome</th>
                    <th>HTTP</th>
                    <th>Retrieved At</th>
                    <th>Details</th>
                  </tr>
                </thead>
                <tbody>
                  {retrievals.map((ret) => (
                    <tr key={ret.id}>
                      <td>
                        <a
                          href={ret.url}
                          target="_blank"
                          rel="noreferrer"
                          className="text-link text-sm"
                        >
                          {ret.url} <ExternalLink size={12} />
                        </a>
                      </td>
                      <td>
                        {ret.status === RetrievalStatus.SUCCESS ? (
                          <Badge variant="success">Success</Badge>
                        ) : ret.status === RetrievalStatus.FAILED ? (
                          <Badge variant="danger">Failed</Badge>
                        ) : (
                          <Badge variant="warning">{ret.status}</Badge>
                        )}
                      </td>
                      <td>
                        <span className="text-sm font-mono">{ret.http_status_code ?? "—"}</span>
                      </td>
                      <td>
                        <span className="text-sm">{formatDateTime(ret.retrieved_at)}</span>
                      </td>
                      <td>
                        <span className="text-sm font-mono">
                          {ret.error
                            ? ret.error
                            : ret.content_hash
                              ? `sha256:${ret.content_hash.slice(0, 12)}...`
                              : "—"}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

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
      </Card>

      {/* Section 2: Version Review Queue */}
      <Card
        title="Scholarship Version Review Queue"
        subtitle="Compare extracted draft fields against captured snapshots and record auditable sign-offs"
      >
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "0.75rem",
            marginBottom: "1rem",
          }}
        >
          <div className="review-filter-bar" role="group" aria-label="Review status filter" style={{ marginBottom: 0 }}>
            {FILTER_OPTIONS.map((opt) => (
              <button
                key={opt.value}
                type="button"
                aria-pressed={statusFilter === opt.value}
                className={`review-filter-pill ${statusFilter === opt.value ? "active" : ""}`}
                onClick={() => handleFilterChange(opt.value)}
              >
                {opt.label}
              </button>
            ))}
          </div>
          <input
            type="search"
            className="input-field"
            style={{ width: 220, height: 36 }}
            placeholder="Filter by provider…"
            aria-label="Filter review queue by provider"
            value={providerFilter}
            onChange={(e) => {
              setProviderFilter(e.target.value);
              setPage(0);
            }}
          />
        </div>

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
            {FILTER_OPTIONS.find((o) => o.value === statusFilter)?.label}" filter.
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
                rev.review_status === VersionStatus.REJECTED;
              const isSubmitting = Boolean(submittingIds[rev.version_id ?? itemId]);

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
                        {rev.freshness === FreshnessStatus.UNCERTAIN ? (
                          <Badge variant="warning">Uncertain Freshness</Badge>
                        ) : (
                          <Badge variant="success">Fresh</Badge>
                        )}
                      </div>
                      <h3 className="review-title">{rev.title}</h3>
                      <div className="review-submeta">
                        <a
                          href={rev.official_portal_url}
                          target="_blank"
                          rel="noreferrer"
                          className="source-url-link"
                        >
                          Source URL: {rev.official_portal_url} <ExternalLink size={12} />
                        </a>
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

                          {detail.clarification_notes.length > 0 && (
                            <div className="alert-banner warning-banner">
                              <HelpCircle size={18} />
                              <div>
                                <strong>Clarification Notes:</strong>{" "}
                                {detail.clarification_notes.join(" | ")}
                              </div>
                            </div>
                          )}

                          {detail.version_id && !isTerminal && (editingId===itemId
                            ? <DraftEditor key={itemId} detail={detail} busy={isSubmitting}
                                cancel={()=>setEditingId(null)}
                                save={(payload,verify)=>void changeDraft(itemId,verify,payload)}/>
                            : <div className="review-edit-actions">
                                <Button size="sm" disabled={isSubmitting} onClick={()=>setEditingId(itemId)}>Edit Draft</Button>
                                <Button size="sm" disabled={isSubmitting} onClick={()=>void changeDraft(itemId,true)}>Re-verify Evidence</Button>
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
                                <div className="extracted-criteria-list">
                                  {detail.requirements.map((req) => (
                                    <div key={req.id} className="extracted-crit-item">
                                      <div className="crit-item-head">
                                        <strong>
                                          {req.type}{" "}
                                          {req.is_mandatory ? "(Mandatory)" : "(Optional)"}
                                          {req.is_subjective ? " • Subjective" : ""}
                                        </strong>
                                        <code>
                                          {req.operator} {formatRuleValue(req.value)}
                                        </code>
                                      </div>
                                      <VerificationEvidence insight={detail.requirement_verifications?.find(v=>v.requirement_id===req.id)}/>
                                      {req.source_excerpt && (
                                        <blockquote className="crit-excerpt">
                                          "{req.source_excerpt}"
                                        </blockquote>
                                      )}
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
                                    <li key={doc.id}>
                                      <strong>{doc.name}</strong>{" "}
                                      {doc.is_mandatory ? "(Mandatory)" : "(Optional)"}
                                      {doc.format_instructions
                                        ? ` — ${doc.format_instructions}`
                                        : ""}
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
                                  Hash: {detail.content_hash}
                                </div>
                              )}
                              <pre className="snapshot-preview-box">
                                {detail.cleaned_snapshot || "No cleaned source snapshot linked."}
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
                                          <JevVerdictBadge verdict={ev.jev_label} />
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
                                      ? ` — "${entry.changes.notes}"`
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
                        Missing application cycle — re-extract with an open cycle before publishing,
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
                      </div>
                      <div className="action-buttons-group">
                        <Button
                          variant="primary"
                          size="sm"
                          onClick={() => void handleDecision(rev, "approve")}
                          disabled={isTerminal || isSubmitting}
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

      <AdminSupportReportsSection />
    </div>
  );
};
