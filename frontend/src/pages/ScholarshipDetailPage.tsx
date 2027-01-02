import React, { useEffect, useMemo, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import {
  AlertTriangle,
  ArrowLeft,
  Bookmark,
  Calendar,
  CheckCircle2,
  Clock,
  ExternalLink,
  FileText,
  Info,
  PlusCircle,
  RotateCcw,
  ShieldAlert,
  Sparkles,
  Trash2,
} from "lucide-react";
import { ApiError } from "../api/client";
import { parseProfileApiError } from "../api/profiles";
import { ProposalCard } from "../components/ProposalCard";
import { ReadinessBar } from "../components/ReadinessBar";
import {
  ApplicationStatusBadge,
  CoverageTierBadge,
  FreshnessBadge,
  OverallEligibilityBadge,
  RequirementOutcomeBadge,
  StageBadge,
} from "../components/StatusBadges";
import { Badge, Button, Card, Input } from "../components/ui";
import {
  useApplications,
  useCreateApplication,
  useUpdateApplication,
} from "../features/applications/hooks";
import { useAuth } from "../features/auth/AuthContext";
import {
  useApplicationChecklist,
  useCreateChecklistItem,
  useDeleteChecklistItem,
  useSyncChecklistRequirements,
  useUpdateChecklistItem,
} from "../features/preparation/hooks";
import {
  useCancelProfileChange,
  useConfirmProfileChange,
  useCreateProfileChangeProposal,
  useMyProfile,
  usePublishedScholarship,
  usePublishedScholarships,
  useScholarshipEligibility,
  useWhatIfEligibility,
} from "../features/profile/hooks";
import { ApplicationStage, FreshnessStatus, StudyLevel } from "../types";
import type {
  DocumentChecklistItemRead,
  EligibilityWhatIfResponse,
  ProfileChangeProposalResponse,
  SimulationOverrides,
} from "../types/api";
import {
  extractSpmACountFromAcademicResults,
  formatDeadlineDisplay,
  formatFieldsOfStudy,
  formatScholarshipDate,
  formatStudyLevels,
  parseScholarshipCoverage,
  parseSpmACountInput,
  resolveEffectiveApplicationStatus,
  sanitizeExternalPortalUrl,
} from "../utils/scholarshipCoverage";

export const ScholarshipDetailPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const { hash } = useLocation();
  const navigate = useNavigate();
  const { isAuthenticated, user } = useAuth();
  const isAdmin = user?.role === "administrator";
  const isStudent = isAuthenticated && !isAdmin;

  const [activeTab, setActiveTab] = useState<"overview" | "eligibility" | "whatif" | "checklist">(
    () => {
      const normalized = hash.replace(/^#/, "").toLowerCase();
      if (normalized === "checklist" || normalized === "whatif" || normalized === "overview") {
        return normalized;
      }
      return "eligibility";
    }
  );

  useEffect(() => {
    const normalized = hash.replace(/^#/, "").toLowerCase();
    if (
      normalized === "checklist" ||
      normalized === "whatif" ||
      normalized === "overview" ||
      normalized === "eligibility"
    ) {
      setActiveTab(normalized);
    }
  }, [hash]);

  // Persisted student profile and published scholarship from live API
  const { data: savedProfile } = useMyProfile(isStudent);
  const {
    data: publishedScholarships = [],
    isLoading: isListLoading,
    isError: isListError,
    error: listError,
    refetch: refetchList,
  } = usePublishedScholarships();
  const listMatch = publishedScholarships.find((item) => item.id === id);
  const {
    data: fetchedScholarship,
    isLoading: isDetailLoading,
    isError: isDetailError,
    error: detailError,
    refetch: refetchDetail,
  } = usePublishedScholarship(id, Boolean(id) && !listMatch);
  const scholarship = listMatch ?? fetchedScholarship;
  const publishedScholarship = scholarship;
  const createProposalMutation = useCreateProfileChangeProposal();
  const confirmProposalMutation = useConfirmProfileChange();
  const cancelProposalMutation = useCancelProfileChange();
  const whatIfMutation = useWhatIfEligibility();

  // What-If Simulator Temporary State (Figure 12 Workflow)
  const [simulatedCgpaDraft, setSimulatedCgpaDraft] = useState<string>("");
  const [simulatedSpmDraft, setSimulatedSpmDraft] = useState<string>("");
  const [simulatedIncomeDraft, setSimulatedIncomeDraft] = useState<string>("");
  const [simulatedStudyLevel, setSimulatedStudyLevel] = useState<string>("");
  const [simulatedField, setSimulatedField] = useState<string>("");
  const [hasSimulated, setHasSimulated] = useState<boolean>(false);
  const [whatIfResult, setWhatIfResult] = useState<EligibilityWhatIfResponse | null>(null);
  const [whatIfProposal, setWhatIfProposal] = useState<ProfileChangeProposalResponse | null>(null);
  const [whatIfError, setWhatIfError] = useState<string | null>(null);
  const [applySuccessNotice, setApplySuccessNotice] = useState<string | null>(null);

  const [checklistError, setChecklistError] = useState<string | null>(null);
  const [editingItemId, setEditingItemId] = useState<string | null>(null);
  const [notesDraft, setNotesDraft] = useState<string>("");
  const [fileNameDraft, setFileNameDraft] = useState<string>("");

  const { data: applications = [] } = useApplications(isStudent);
  const createApplicationMutation = useCreateApplication();
  const updateApplicationMutation = useUpdateApplication();

  // Existing active application check (Rule: Withdrawn applications can be re-tracked)
  const resolvedScholarshipId = scholarship?.id ?? id;
  const existingApp = applications.find(
    (a) => a.scholarship_id === resolvedScholarshipId && a.stage !== ApplicationStage.WITHDRAWN
  );

  const {
    data: checklistData,
    isLoading: isChecklistLoading,
    isError: isChecklistError,
    error: checklistLoadError,
  } = useApplicationChecklist(existingApp?.id, isStudent && Boolean(existingApp?.id));

  const updateChecklistMutation = useUpdateChecklistItem(existingApp?.id ?? "");
  const createChecklistMutation = useCreateChecklistItem(existingApp?.id ?? "");
  const deleteChecklistMutation = useDeleteChecklistItem(existingApp?.id ?? "");
  const syncChecklistMutation = useSyncChecklistRequirements(existingApp?.id ?? "");

  // Live deterministic eligibility from backend when an approved scholarship version exists
  const {
    data: liveEligibility,
    isLoading: isEligibilityLoading,
    isError: isEligibilityError,
    error: eligibilityError,
  } = useScholarshipEligibility(
    id,
    isStudent && Boolean(savedProfile) && Boolean(publishedScholarship)
  );

  const savedSpmACount = useMemo(
    () =>
      extractSpmACountFromAcademicResults(
        savedProfile?.academic_results as Record<string, unknown> | null | undefined
      ),
    [savedProfile?.academic_results]
  );

  useEffect(() => {
    if (!hasSimulated) {
      setSimulatedCgpaDraft(savedProfile?.cgpa != null ? String(savedProfile.cgpa) : "");
      setSimulatedSpmDraft(savedSpmACount != null ? String(savedSpmACount) : "");
      setSimulatedIncomeDraft(
        savedProfile?.household_income != null ? String(savedProfile.household_income) : ""
      );
      setSimulatedStudyLevel(savedProfile?.study_level ?? "");
      setSimulatedField(savedProfile?.field_of_study ?? "");
    }
  }, [savedProfile, savedSpmACount, hasSimulated]);

  if (!scholarship && (isListLoading || isDetailLoading)) {
    return (
      <div className="not-found-container">
        <h3>Loading Scholarship…</h3>
        <p>Fetching the latest published scholarship specification.</p>
      </div>
    );
  }

  const isConfirmedNotFound =
    detailError instanceof ApiError && detailError.status === 404;
  const hasLoadError =
    !scholarship &&
    ((isDetailError && !isConfirmedNotFound) || (isListError && !isDetailError));

  if (hasLoadError) {
    const loadErrorMessage = parseProfileApiError(detailError ?? listError).message;
    return (
      <div className="not-found-container" role="alert">
        <h3>Unable to Load Scholarship</h3>
        <p>{loadErrorMessage}</p>
        <div style={{ display: "flex", gap: "0.75rem", justifyContent: "center" }}>
          <Button
            type="button"
            onClick={() => {
              void refetchList();
              void refetchDetail();
            }}
          >
            <RotateCcw size={16} style={{ marginRight: 6 }} /> Retry
          </Button>
          <Link to="/scholarships">
            <Button variant="outline">
              <ArrowLeft size={16} style={{ marginRight: 6 }} /> Back to Scholarships
            </Button>
          </Link>
        </div>
      </div>
    );
  }

  if (!scholarship) {
    return (
      <div className="not-found-container">
        <h3>Scholarship Not Found</h3>
        <p>The requested scholarship could not be found or has not been published yet.</p>
        <Link to="/scholarships">
          <Button variant="outline">
            <ArrowLeft size={16} style={{ marginRight: 6 }} /> Back to Scholarships
          </Button>
        </Link>
      </div>
    );
  }

  const coverage = parseScholarshipCoverage(scholarship.coverage_details);
  const safePortalUrl = sanitizeExternalPortalUrl(scholarship.official_portal_url);
  const scholarshipFreshness =
    (scholarship.freshness as FreshnessStatus | undefined) ?? FreshnessStatus.FRESH;

  const whatIfImpact = whatIfResult?.items.find((item) => item.scholarship_id === scholarship.id);
  const whatIfUnchanged = whatIfResult?.unchanged?.find(
    (item) => item.scholarship_id === scholarship.id
  );
  const whatIfOverall = whatIfImpact?.after.overall_result ?? whatIfUnchanged?.overall_result;

  const handleToggleChecklist = async (item: DocumentChecklistItemRead) => {
    if (!existingApp) return;
    setChecklistError(null);
    try {
      await updateChecklistMutation.mutateAsync({
        itemId: item.id,
        payload: { is_ready: !item.is_ready },
      });
    } catch (err) {
      setChecklistError(parseProfileApiError(err).message);
    }
  };

  const handleOpenItemEditor = (item: DocumentChecklistItemRead) => {
    setEditingItemId(item.id);
    setNotesDraft(item.notes ?? "");
    setFileNameDraft(item.file_name ?? "");
    setChecklistError(null);
  };

  const handleSaveItemMetadata = async (itemId: string) => {
    if (!existingApp) return;
    setChecklistError(null);
    try {
      await updateChecklistMutation.mutateAsync({
        itemId,
        payload: {
          notes: notesDraft.trim() || null,
          file_name: fileNameDraft.trim() || null,
        },
      });
      setEditingItemId(null);
    } catch (err) {
      setChecklistError(parseProfileApiError(err).message);
    }
  };

  const handleAddMissingDocument = async (requiredDocumentId: string) => {
    if (!existingApp) return;
    setChecklistError(null);
    try {
      await createChecklistMutation.mutateAsync({
        required_document_id: requiredDocumentId,
        is_ready: false,
      });
    } catch (err) {
      setChecklistError(parseProfileApiError(err).message);
    }
  };

  const handleSyncRequirements = async () => {
    if (!existingApp) return;
    setChecklistError(null);
    try {
      await syncChecklistMutation.mutateAsync();
    } catch (err) {
      setChecklistError(parseProfileApiError(err).message);
    }
  };

  const handleCreateOrSaveApplication = async (initialStage: ApplicationStage) => {
    if (!isAuthenticated) {
      navigate("/login");
      return;
    }
    if (existingApp) {
      navigate(`/applications#application-${existingApp.id}`);
      return;
    }
    setChecklistError(null);
    try {
      await createApplicationMutation.mutateAsync({
        scholarship_id: scholarship.id,
        stage: initialStage,
      });
      setActiveTab("checklist");
    } catch (err) {
      setChecklistError(parseProfileApiError(err).message);
      setActiveTab("checklist");
    }
  };

  const handleMoveSavedToPreparing = async () => {
    if (!existingApp) return;
    setChecklistError(null);
    try {
      await updateApplicationMutation.mutateAsync({
        id: existingApp.id,
        payload: { stage: ApplicationStage.PREPARING },
      });
      setActiveTab("checklist");
    } catch (err) {
      setChecklistError(parseProfileApiError(err).message);
    }
  };

  const getChangedOverrides = (): SimulationOverrides | null => {
    if (!savedProfile) {
      setWhatIfError("Create your profile before running an eligibility check.");
      return null;
    }
    let validatedCgpa: number | null = null;
    if (simulatedCgpaDraft.trim() !== "") {
      const num = Number(simulatedCgpaDraft);
      if (!Number.isFinite(num) || num < 0 || num > 4.0) {
        setWhatIfError("CGPA must be a valid number between 0.00 and 4.00.");
        return null;
      }
      validatedCgpa = Math.round(num * 100) / 100;
    }

    const spmParsed = parseSpmACountInput(simulatedSpmDraft);
    if (spmParsed.error) {
      setWhatIfError(spmParsed.error);
      return null;
    }
    const validatedSpm = spmParsed.value;

    // Rule 5: Blank household income stays null, never coerced to 0
    let validatedIncome: number | null = null;
    if (simulatedIncomeDraft.trim() !== "") {
      const num = Number(simulatedIncomeDraft);
      if (!Number.isFinite(num) || num < 0) {
        setWhatIfError("Household income cannot be negative.");
        return null;
      }
      validatedIncome = Math.round(num * 100) / 100;
    }

    const trimmedField = simulatedField.trim() || null;
    const trimmedLevel = simulatedStudyLevel || null;

    const overrides: SimulationOverrides = {};
    if (validatedCgpa !== (savedProfile?.cgpa ?? null)) {
      overrides.cgpa = validatedCgpa;
    }
    if (validatedSpm !== savedSpmACount) {
      overrides.spm_a_count = validatedSpm;
    }
    if (validatedIncome !== (savedProfile?.household_income ?? null)) {
      overrides.household_income = validatedIncome;
    }
    if (trimmedLevel !== (savedProfile?.study_level ?? null)) {
      overrides.study_level = trimmedLevel;
    }
    if (trimmedField !== (savedProfile?.field_of_study ?? null)) {
      overrides.field_of_study = trimmedField;
    }

    if (Object.keys(overrides).length === 0) {
      setWhatIfError("Change at least one value to run a hypothetical check.");
      return null;
    }
    return overrides;
  };

  const handleRunWhatIf = async () => {
    if (!isAuthenticated) {
      navigate("/login");
      return;
    }
    if (!publishedScholarship) {
      setWhatIfError("This scholarship is not currently published in the approved catalogue.");
      return;
    }
    const overrides = getChangedOverrides();
    if (!overrides) return;
    setWhatIfError(null);
    setWhatIfProposal(null);
    setWhatIfResult(null);
    setApplySuccessNotice(null);
    try {
      const result = await whatIfMutation.mutateAsync({
        scope: "named",
        scholarship_ids: [publishedScholarship.id],
        overrides,
      });
      setWhatIfResult(result);
    } catch (err) {
      setWhatIfError(parseProfileApiError(err).message);
    }
  };

  // Profile updates remain proposals until the student confirms them.
  const handleApplyWhatIfToPersistentProfile = async () => {
    if (!isAuthenticated) {
      navigate("/login");
      return;
    }
    if (!savedProfile) {
      navigate("/profile");
      return;
    }
    if (!whatIfResult) {
      setWhatIfError("Run the hypothetical check before creating a profile change proposal.");
      return;
    }
    const overrides = getChangedOverrides();
    if (!overrides) return;
    setWhatIfError(null);
    setApplySuccessNotice(null);

    try {
      const proposal = await createProposalMutation.mutateAsync(overrides);
      setWhatIfProposal(proposal);
    } catch (err) {
      setWhatIfError(parseProfileApiError(err).message);
    }
  };

  const handleConfirmWhatIfProposal = async () => {
    if (!whatIfProposal) return;
    setWhatIfError(null);
    try {
      const confirmed = await confirmProposalMutation.mutateAsync(whatIfProposal.proposal_id);
      setWhatIfProposal(null);
      setWhatIfResult(null);
      setHasSimulated(false);
      setApplySuccessNotice(
        `Applied ${confirmed.applied_changes.length} profile update(s) and reassessed ${confirmed.impact.evaluated_count} scholarship(s).`
      );
    } catch (err) {
      setWhatIfError(parseProfileApiError(err).message);
    }
  };

  const handleCancelWhatIfProposal = async () => {
    if (!whatIfProposal) return;
    setWhatIfError(null);
    try {
      await cancelProposalMutation.mutateAsync(whatIfProposal.proposal_id);
    } catch {
      // Allow dismissing UI even if already expired/cancelled
    }
    setWhatIfProposal(null);
  };

  const handleResetWhatIf = () => {
    setSimulatedCgpaDraft(savedProfile?.cgpa != null ? String(savedProfile.cgpa) : "");
    setSimulatedSpmDraft(savedSpmACount != null ? String(savedSpmACount) : "");
    setSimulatedIncomeDraft(
      savedProfile?.household_income != null ? String(savedProfile.household_income) : ""
    );
    setSimulatedStudyLevel(savedProfile?.study_level ?? StudyLevel.UNDERGRADUATE);
    setSimulatedField(savedProfile?.field_of_study ?? "");
    setHasSimulated(false);
    setWhatIfError(null);
    setWhatIfProposal(null);
    setWhatIfResult(null);
  };

  // Document Readiness comes strictly from backend calculation
  const backendReadiness = checklistData?.readiness ?? existingApp?.readiness ?? null;

  const effectiveOverallStatus = liveEligibility?.overall_result;

  return (
    <div className="page-scholarship-detail">
      {/* Back button */}
      <div className="back-nav-bar">
        <Link to="/scholarships" className="back-link">
          <ArrowLeft size={16} /> Back to Scholarship Directory
        </Link>
      </div>

      {/* Main Header Card with Rule 7 disclaimer and Crawl Timestamps */}
      <div className="detail-header-card">
        <div className="detail-header-main">
          <div className="header-badges">
            <span className="provider-pill">{scholarship.provider}</span>
            <span className="cycle-pill">
              {scholarship.application_cycle
                ? `Cycle: ${scholarship.application_cycle}`
                : "Cycle unknown"}
            </span>
            <ApplicationStatusBadge status={resolveEffectiveApplicationStatus(scholarship)} />
            <FreshnessBadge status={scholarship.freshness_status ?? scholarshipFreshness} />
            {existingApp && (
              <StageBadge
                stage={(existingApp.stage as ApplicationStage) ?? ApplicationStage.SAVED}
              />
            )}
          </div>

          <h2 className="detail-title">{scholarship.title}</h2>

          {resolveEffectiveApplicationStatus(scholarship) === "closed" && (
            <div className="alert-banner warning-banner" role="status" style={{ marginTop: "0.75rem" }}>
              <AlertTriangle size={16} aria-hidden="true" />
              <span>
                This scholarship intake is <strong>Closed</strong> (deadline passed or past cycle).
                {existingApp
                  ? " Your saved application, checklist, and notes remain preserved for reference."
                  : " Verify the official portal before preparing a new submission."}
              </span>
            </div>
          )}

          <div className="detail-header-meta">
            <div className="meta-pill">
              <Clock size={14} />
              <span>
                Last checked:{" "}
                <strong>
                  {formatScholarshipDate(
                    scholarship.last_successful_check_at ??
                      scholarship.last_checked_at ??
                      scholarship.last_verified_at
                  )}
                </strong>
              </span>
            </div>
            <div className="meta-pill">
              <Calendar size={14} />
              <span>
                Last human review:{" "}
                <strong>
                  {formatScholarshipDate(
                    scholarship.last_reviewed_at ?? scholarship.last_verified_at
                  )}
                </strong>
              </span>
            </div>
            <div className="meta-pill deadline">
              <span>
                Official Deadline:{" "}
                <strong>{formatDeadlineDisplay(scholarship)}</strong>
              </span>
            </div>
          </div>
        </div>

        <div className="header-actions-col">
          {safePortalUrl && (
            <a
              href={safePortalUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="btn-portal-official"
              style={
                resolveEffectiveApplicationStatus(scholarship) === "closed"
                  ? { opacity: 0.72 }
                  : undefined
              }
            >
              {resolveEffectiveApplicationStatus(scholarship) === "closed"
                ? "View Official Portal (Closed)"
                : "Visit Official Portal"}{" "}
              <ExternalLink size={16} style={{ marginLeft: 6 }} />
            </a>
          )}
          <div className="portal-rule-disclaimer">
            <ShieldAlert size={14} />
            <span>
              ScholarPal is an advisory tool. Official submissions must be completed directly on
              the provider&apos;s portal.
            </span>
          </div>

          {isAdmin ? (
            <Link to="/admin">
              <Button variant="outline" size="sm">
                Open Admin Review Queue
              </Button>
            </Link>
          ) : !existingApp ? (
            <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
              <Button
                variant="outline"
                size="sm"
                onClick={() => handleCreateOrSaveApplication(ApplicationStage.SAVED)}
                disabled={createApplicationMutation.isPending}
              >
                <Bookmark size={14} style={{ marginRight: 6 }} />
                {createApplicationMutation.isPending ? "Saving..." : "Save Scholarship"}
              </Button>
              <Button
                size="sm"
                onClick={() => handleCreateOrSaveApplication(ApplicationStage.PREPARING)}
                disabled={createApplicationMutation.isPending}
              >
                <PlusCircle size={14} style={{ marginRight: 6 }} />
                {createApplicationMutation.isPending ? "Starting..." : "Start Application"}
              </Button>
            </div>
          ) : (
            <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
              {existingApp.stage === ApplicationStage.SAVED && (
                <Button
                  size="sm"
                  onClick={handleMoveSavedToPreparing}
                  disabled={updateApplicationMutation.isPending}
                >
                  {updateApplicationMutation.isPending ? "Updating..." : "Begin Preparing"}
                </Button>
              )}
              <Link to={`/applications#application-${existingApp.id}`}>
                <Button variant="outline" size="sm">
                  View on Application Board
                </Button>
              </Link>
            </div>
          )}
        </div>
      </div>

      {/* Tabs Bar */}
      <div className="detail-tabs-bar">
        <button
          type="button"
          className={`detail-tab ${activeTab === "eligibility" ? "active" : ""}`}
          onClick={() => setActiveTab("eligibility")}
        >
          <CheckCircle2 size={16} />
          <span>Eligibility Explanation</span>
        </button>

        <button
          type="button"
          className={`detail-tab ${activeTab === "whatif" ? "active" : ""}`}
          onClick={() => setActiveTab("whatif")}
        >
          <Sparkles size={16} />
          <span>What-If Simulation</span>
        </button>

        <button
          type="button"
          className={`detail-tab ${activeTab === "checklist" ? "active" : ""}`}
          onClick={() => setActiveTab("checklist")}
        >
          <FileText size={16} />
          <span>Checklist &amp; Readiness Bar</span>
        </button>

        <button
          type="button"
          className={`detail-tab ${activeTab === "overview" ? "active" : ""}`}
          onClick={() => setActiveTab("overview")}
        >
          <Info size={16} />
          <span>Overview &amp; Financial Terms</span>
        </button>
      </div>

      {/* TAB CONTENT: ELIGIBILITY EXPLANATION PANEL (RULE 2) */}
      {activeTab === "eligibility" && (
        <div className="tab-pane-eligibility">
          <div className="overall-verdict-banner">
            <div className="verdict-banner-left">
              <span className="verdict-label">Deterministic Evaluation Result:</span>
              {effectiveOverallStatus ? (
                <OverallEligibilityBadge status={effectiveOverallStatus} />
              ) : (
                <span>Not evaluated</span>
              )}
            </div>
            <div className="verdict-banner-right">
              <span className="rule-compliance-tag">
                Verified via deterministic eligibility rules
              </span>
            </div>
          </div>

          {!isAuthenticated && (
            <div className="info-callout" style={{ marginBottom: "1rem" }}>
              <Info size={18} className="info-callout-icon" />
              <div>
                <strong>Guest preview mode:</strong>{" "}
                <Link to="/login" className="signin-register-link">
                  Sign in
                </Link>{" "}
                and complete your{" "}
                <Link to="/profile" className="signin-register-link">
                  student profile
                </Link>{" "}
                to evaluate against your saved academic and household records.
              </div>
            </div>
          )}

          <Card title="How you meet the requirements">
            {!isAuthenticated ? (
              <p>Sign in and complete your profile to check recorded requirements.</p>
            ) : !publishedScholarship ? (
              <p>This scholarship is not currently published in the approved catalogue.</p>
            ) : !savedProfile ? (
              <p>
                Create your student profile on the <Link to="/profile">profile page</Link> before
                checking eligibility.
              </p>
            ) : isEligibilityLoading ? (
              <p>Loading the deterministic eligibility result...</p>
            ) : isEligibilityError ? (
              <p role="alert">{parseProfileApiError(eligibilityError).message}</p>
            ) : liveEligibility ? (
              liveEligibility.evaluations.map((item) => (
                <article key={item.requirement_id} className="evidence-row">
                  <header>
                    <strong>{item.criterion_name}</strong>
                    <RequirementOutcomeBadge outcome={item.state} />
                  </header>
                  <small>{item.is_mandatory ? "Mandatory" : "Priority / optional"}</small>
                  <p>{item.reason}</p>
                  <details>
                    <summary>View evidence</summary>
                    <blockquote>{item.source_excerpt || "Source excerpt unavailable."}</blockquote>
                    {safePortalUrl && (
                      <a href={safePortalUrl} target="_blank" rel="noopener noreferrer">
                        Official provider portal
                      </a>
                    )}
                  </details>
                </article>
              ))
            ) : (
              <p>No eligibility result is available for this published scholarship.</p>
            )}
          </Card>
        </div>
      )}

      {/* TAB CONTENT: WHAT-IF FORM (FIGURE 12 WORKFLOW) */}
      {activeTab === "whatif" && (
        <div className="tab-pane-whatif">
          <div className="info-callout">
            <Sparkles size={20} className="info-callout-icon" />
            <div>
              <strong>Profile Change Reassessment &amp; What-If Simulation:</strong>
              <p>
                Simulate hypothetical changes to your CGPA, household income, or study level.
                Hypothetical changes remain isolated in this simulator unless you generate and
                confirm a 15-minute profile-change proposal to update your saved profile.
              </p>
            </div>
          </div>

          {applySuccessNotice && (
            <div className="alert-banner success-banner" role="status">
              <CheckCircle2 size={18} />
              <span>{applySuccessNotice}</span>
            </div>
          )}

          <div className="whatif-comparison-grid">
            {/* Simulation Input Controls */}
            <Card
              title="Hypothetical Proposed Values"
              subtitle="Adjust inputs to simulate revised eligibility"
            >
              {!savedProfile && (
                <p>
                  Create your student profile on the <Link to="/profile">profile page</Link> before
                  running a hypothetical check.
                </p>
              )}
              <div className="form-group">
                <label htmlFor="whatif-cgpa" className="form-label">
                  Hypothetical CGPA
                </label>
                <Input
                  id="whatif-cgpa"
                  type="number"
                  step="0.01"
                  min="0.00"
                  max="4.00"
                  placeholder="e.g. 3.85"
                  value={simulatedCgpaDraft}
                  onChange={(e) => {
                    setSimulatedCgpaDraft(e.target.value);
                    setHasSimulated(true);
                    setWhatIfResult(null);
                  }}
                />
                <span className="form-help">
                  Saved Profile:{" "}
                  {savedProfile?.cgpa != null ? savedProfile.cgpa.toFixed(2) : "Not specified"}
                </span>
              </div>

              <div className="form-group">
                <label htmlFor="whatif-spm" className="form-label">
                  Hypothetical SPM A&apos;s (0–20)
                </label>
                <Input
                  id="whatif-spm"
                  type="number"
                  step="1"
                  min="0"
                  max="20"
                  placeholder="Leave blank if not applicable"
                  value={simulatedSpmDraft}
                  onChange={(e) => {
                    setSimulatedSpmDraft(e.target.value);
                    setHasSimulated(true);
                    setWhatIfResult(null);
                  }}
                />
                <span className="form-help">
                  Saved Profile: {savedSpmACount != null ? `${savedSpmACount} As` : "Not specified"}
                </span>
              </div>

              <div className="form-group">
                <label htmlFor="whatif-income" className="form-label">
                  Hypothetical Monthly Household Income (RM)
                </label>
                <Input
                  id="whatif-income"
                  type="number"
                  step="100"
                  min="0"
                  placeholder="Leave blank if unknown"
                  value={simulatedIncomeDraft}
                  onChange={(e) => {
                    setSimulatedIncomeDraft(e.target.value);
                    setHasSimulated(true);
                    setWhatIfResult(null);
                  }}
                />
                <span className="form-help">
                  Saved Profile:{" "}
                  {savedProfile?.household_income != null
                    ? `RM ${savedProfile.household_income.toLocaleString()}`
                    : "Not disclosed (Unknown)"}
                </span>
              </div>

              <div className="form-group">
                <label htmlFor="whatif-study-level" className="form-label">
                  Study Level
                </label>
                <select
                  id="whatif-study-level"
                  className="form-select"
                  value={simulatedStudyLevel}
                  onChange={(e) => {
                    setSimulatedStudyLevel(e.target.value);
                    setHasSimulated(true);
                    setWhatIfResult(null);
                  }}
                >
                  <option value="">Not specified</option>
                  <option value={StudyLevel.UNDERGRADUATE}>Undergraduate</option>
                  <option value={StudyLevel.POSTGRADUATE}>Postgraduate</option>
                  <option value={StudyLevel.PRE_UNIVERSITY}>
                    Pre-University (Foundation / STPM)
                  </option>
                  <option value={StudyLevel.SECONDARY}>Secondary (SPM)</option>
                </select>
                <span className="form-help">
                  Saved Profile: {savedProfile?.study_level || "Not specified"}
                </span>
              </div>

              <div className="form-group">
                <label htmlFor="whatif-field" className="form-label">
                  Field of Study
                </label>
                <Input
                  id="whatif-field"
                  value={simulatedField}
                  placeholder="e.g. Computer Science"
                  onChange={(e) => {
                    setSimulatedField(e.target.value);
                    setHasSimulated(true);
                    setWhatIfResult(null);
                  }}
                />
                <span className="form-help">
                  Saved Profile: {savedProfile?.field_of_study || "Not specified"}
                </span>
              </div>

              {whatIfError && (
                <div
                  className="alert-banner danger-banner"
                  role="alert"
                  style={{ marginBottom: "0.75rem" }}
                >
                  <AlertTriangle size={16} />
                  <span>{whatIfError}</span>
                </div>
              )}

              <div className="simulation-actions">
                <Button type="button" variant="secondary" onClick={handleResetWhatIf} size="sm">
                  <RotateCcw size={14} style={{ marginRight: 4 }} /> Reset to Saved Profile
                </Button>
                <Button
                  type="button"
                  variant="primary"
                  onClick={handleRunWhatIf}
                  size="sm"
                  disabled={!hasSimulated || whatIfMutation.isPending || !publishedScholarship || !savedProfile}
                >
                  {whatIfMutation.isPending ? "Checking..." : "Run hypothetical check"}
                </Button>
              </div>

              {whatIfResult && !whatIfProposal && (
                <div className="simulation-actions">
                  <Button
                    type="button"
                    variant="primary"
                    onClick={handleApplyWhatIfToPersistentProfile}
                    size="sm"
                    disabled={createProposalMutation.isPending}
                  >
                    {createProposalMutation.isPending
                      ? "Generating proposal..."
                      : "Create profile change proposal"}
                  </Button>
                  <span>Hypothetical: nothing was saved.</span>
                </div>
              )}

              {whatIfProposal && (
                <div style={{ marginTop: "1rem" }}>
                  <ProposalCard
                    proposal={whatIfProposal}
                    onConfirm={handleConfirmWhatIfProposal}
                    onCancel={handleCancelWhatIfProposal}
                    onRegenerate={handleApplyWhatIfToPersistentProfile}
                    isConfirming={confirmProposalMutation.isPending}
                    isCancelling={cancelProposalMutation.isPending}
                    error={whatIfError ? { message: whatIfError } : null}
                  />
                </div>
              )}
            </Card>

            {/* Backend Eligibility Diff */}
            <Card
              title="Simulated Reassessment Diff"
              subtitle="Preview how changes affect your eligibility"
            >
              {!whatIfResult ? (
                <p>Run a hypothetical check to see the backend result. No profile changes are saved.</p>
              ) : (
                <>
                  <div className="diff-header-box">
                    <div className="diff-box">
                      <span className="diff-title">Current Baseline:</span>
                      {effectiveOverallStatus ? (
                        <OverallEligibilityBadge status={effectiveOverallStatus} />
                      ) : (
                        <span>Unavailable</span>
                      )}
                    </div>
                    <div className="diff-arrow" aria-hidden="true">→</div>
                    <div className="diff-box">
                      <span className="diff-title">Simulated What-If:</span>
                      {whatIfOverall ? (
                        <OverallEligibilityBadge status={whatIfOverall} />
                      ) : (
                        <span>No result returned</span>
                      )}
                    </div>
                  </div>
                  {whatIfImpact?.changed_requirements?.length ? (
                    <div className="criteria-diff-list">
                      {whatIfImpact.changed_requirements.map((change) => {
                        const matchedEval =
                          whatIfImpact.after.evaluations.find(
                            (e) => e.requirement_id === change.requirement_id
                          ) ??
                          whatIfImpact.before.evaluations.find(
                            (e) => e.requirement_id === change.requirement_id
                          );
                        const formatOutcome = (state?: string | null) =>
                          state
                            ? state.charAt(0).toUpperCase() + state.slice(1).replaceAll("_", " ")
                            : "Unknown";
                        return (
                          <div key={change.requirement_id} className="diff-item-row diff-highlight">
                            <div className="diff-item-left">
                              <strong>
                                {matchedEval?.criterion_name ?? "Requirement outcome changed"}
                              </strong>
                              {matchedEval?.source_excerpt && (
                                <p className="diff-item-reason">{matchedEval.source_excerpt}</p>
                              )}
                            </div>
                            <div className="diff-item-right">
                              <Badge variant="neutral">{formatOutcome(change.state_before)}</Badge>
                              <span aria-hidden="true"> → </span>
                              <Badge
                                variant={
                                  change.state_after === "satisfied"
                                    ? "success"
                                    : change.state_after === "unmet"
                                      ? "danger"
                                      : "warning"
                                }
                              >
                                {formatOutcome(change.state_after)}
                              </Badge>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  ) : (
                    <p>
                      {whatIfUnchanged
                        ? "The scholarship outcome is unchanged by these hypothetical values."
                        : "No requirement state changes were reported."}
                    </p>
                  )}
                </>
              )}
            </Card>
          </div>
        </div>
      )}

      {/* TAB CONTENT: CHECKLIST AND READINESS BAR */}
      {activeTab === "checklist" && (
        <div className="tab-pane-checklist">
          <Card
            title="Document Readiness Evaluation"
            subtitle="Tracks required documents ready for submission"
          >
            <ReadinessBar readiness={backendReadiness} showCounts={true} />
          </Card>

          {checklistError && (
            <div className="alert-banner danger-banner" role="alert">
              <AlertTriangle size={18} />
              <span>{checklistError}</span>
            </div>
          )}

          {isChecklistError && (
            <div className="alert-banner danger-banner" role="alert">
              <AlertTriangle size={18} />
              <span>
                Failed to load checklist: {parseProfileApiError(checklistLoadError).message}
              </span>
            </div>
          )}

          {checklistData?.has_version_updates && (
            <div className="alert-banner warning-banner" role="status">
              <AlertTriangle size={18} />
              <div style={{ flex: 1 }}>
                <strong>Scholarship requirements updated:</strong> New or revised document
                requirements were published. Your existing progress has been preserved.
              </div>
              {checklistData.missing_documents && checklistData.missing_documents.length > 0 && (
                <Button
                  type="button"
                  size="sm"
                  onClick={handleSyncRequirements}
                  disabled={syncChecklistMutation.isPending}
                >
                  {syncChecklistMutation.isPending ? "Syncing..." : "Sync New Requirements"}
                </Button>
              )}
            </div>
          )}

          <Card
            title="Document Checklist"
            subtitle="Track document readiness and preparation notes without uploading sensitive files"
          >
            {!isAuthenticated ? (
              <div className="checklist-empty-prompt">
                <p>Sign in as a student to save this scholarship and track your checklist.</p>
                <Link to="/login">
                  <Button>Sign In to Track</Button>
                </Link>
              </div>
            ) : !existingApp ? (
              <div className="checklist-empty-prompt">
                <p>You have not yet saved or started an application for this scholarship.</p>
                <div style={{ display: "flex", gap: "0.5rem", justifyContent: "center" }}>
                  <Button
                    variant="outline"
                    onClick={() => handleCreateOrSaveApplication(ApplicationStage.SAVED)}
                    disabled={createApplicationMutation.isPending}
                  >
                    <Bookmark size={16} style={{ marginRight: 6 }} />
                    Save Scholarship
                  </Button>
                  <Button
                    onClick={() => handleCreateOrSaveApplication(ApplicationStage.PREPARING)}
                    disabled={createApplicationMutation.isPending}
                  >
                    <PlusCircle size={16} style={{ marginRight: 6 }} />
                    {createApplicationMutation.isPending
                      ? "Starting..."
                      : "Start Preparing Application"}
                  </Button>
                </div>
              </div>
            ) : isChecklistLoading ? (
              <p className="form-help">Loading your checklist...</p>
            ) : (
              <>
                {(!checklistData?.items || checklistData.items.length === 0) &&
                (!checklistData?.missing_documents ||
                  checklistData.missing_documents.length === 0) ? (
                  <p className="form-help">
                    No document requirements have been recorded for an approved version of this
                    scholarship yet. Readiness is N/A.
                  </p>
                ) : (
                  <div className="checklist-items-table">
                    {checklistData.items.map((item) => {
                      const isOptional = item.is_mandatory === false;
                      const isRowEditing = editingItemId === item.id;

                      return (
                        <div
                          key={item.id}
                          className="checklist-row"
                          style={{ alignItems: "flex-start" }}
                        >
                          <div className="checklist-checkbox-col">
                            <input
                              type="checkbox"
                              id={`chk-${item.id}`}
                              checked={Boolean(item.is_ready)}
                              onChange={() => handleToggleChecklist(item)}
                              disabled={updateChecklistMutation.isPending}
                              className="checklist-checkbox"
                            />
                          </div>
                          <div className="checklist-info-col" style={{ flex: 1 }}>
                            <div
                              style={{
                                display: "flex",
                                alignItems: "center",
                                gap: "0.5rem",
                                flexWrap: "wrap",
                              }}
                            >
                              <label
                                htmlFor={`chk-${item.id}`}
                                className={`doc-title ${item.is_ready ? "ready-text" : ""}`}
                              >
                                {item.document_name || item.required_document_id}
                              </label>
                              <Badge variant={isOptional ? "neutral" : "info"}>
                                {isOptional ? "Optional" : "Required"}
                              </Badge>
                              {item.is_current_version === false && (
                                <Badge variant="warning">Previous Version</Badge>
                              )}
                            </div>

                            {item.document_description && (
                              <span className="doc-instructions">{item.document_description}</span>
                            )}
                            {item.format_instructions && (
                              <span className="doc-instructions">
                                Instructions: {item.format_instructions}
                              </span>
                            )}

                            {!isRowEditing ? (
                              <div
                                style={{
                                  marginTop: "0.35rem",
                                  fontSize: "0.85rem",
                                  color: "#4E493F",
                                }}
                              >
                                {item.file_name && (
                                  <div>
                                    File ref: <code>{item.file_name}</code>
                                  </div>
                                )}
                                {item.notes && <div>Notes: {item.notes}</div>}
                                <div style={{ display: "flex", gap: "0.75rem", alignItems: "center", marginTop: "0.25rem" }}>
                                  <button
                                    type="button"
                                    className="signin-register-link"
                                    style={{ fontSize: "0.82rem" }}
                                    onClick={() => handleOpenItemEditor(item)}
                                  >
                                    {item.notes || item.file_name
                                      ? "Edit notes / file ref"
                                      : "Add notes / file ref"}
                                  </button>
                                  {(item.is_current_version === false ||
                                    item.is_mandatory === false) &&
                                    existingApp && (
                                    <button
                                      type="button"
                                      className="signin-register-link"
                                      style={{ fontSize: "0.82rem", color: "#b91c1c" }}
                                      disabled={deleteChecklistMutation.isPending}
                                      onClick={() =>
                                        deleteChecklistMutation.mutate(item.id, {
                                          onError: (err) =>
                                            setChecklistError(parseProfileApiError(err).message),
                                        })
                                      }
                                    >
                                      <Trash2 size={12} style={{ verticalAlign: "-2px", marginRight: 3 }} />
                                      Delete item
                                    </button>
                                  )}
                                </div>
                              </div>
                            ) : (
                              <div
                                style={{
                                  marginTop: "0.5rem",
                                  display: "flex",
                                  flexDirection: "column",
                                  gap: "0.45rem",
                                }}
                              >
                                <Input
                                  placeholder="File reference name (e.g. transcript_2026.pdf)"
                                  aria-label="File reference name"
                                  value={fileNameDraft}
                                  onChange={(e) => setFileNameDraft(e.target.value)}
                                />
                                <Input
                                  placeholder="Preparation notes (e.g. Certified by registrar)"
                                  aria-label="Checklist notes"
                                  value={notesDraft}
                                  onChange={(e) => setNotesDraft(e.target.value)}
                                />
                                <div style={{ display: "flex", gap: "0.5rem" }}>
                                  <Button
                                    type="button"
                                    size="sm"
                                    onClick={() => handleSaveItemMetadata(item.id)}
                                    disabled={updateChecklistMutation.isPending}
                                  >
                                    Save
                                  </Button>
                                  <Button
                                    type="button"
                                    variant="outline"
                                    size="sm"
                                    onClick={() => setEditingItemId(null)}
                                  >
                                    Cancel
                                  </Button>
                                </div>
                              </div>
                            )}
                          </div>
                          <div className="checklist-status-col">
                            {item.is_ready ? (
                              <Badge variant="success">Ready ✓</Badge>
                            ) : (
                              <Badge variant="warning">Not Ready</Badge>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}

                {checklistData?.missing_documents && checklistData.missing_documents.length > 0 && (
                  <div
                    style={{
                      marginTop: "1.25rem",
                      paddingTop: "1rem",
                      borderTop: "1px solid #EBE3D5",
                    }}
                  >
                    <h4 style={{ margin: "0 0 0.6rem", fontSize: "0.95rem" }}>
                      Missing / Newly Added Requirements ({checklistData.missing_documents.length})
                    </h4>
                    <div className="checklist-items-table">
                      {checklistData.missing_documents.map((doc) => (
                        <div key={doc.required_document_id} className="checklist-row">
                          <div className="checklist-info-col" style={{ flex: 1 }}>
                            <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
                              <span className="doc-title">{doc.name}</span>
                              <Badge variant={doc.is_mandatory ? "info" : "neutral"}>
                                {doc.is_mandatory ? "Required" : "Optional"}
                              </Badge>
                            </div>
                            {doc.format_instructions && (
                              <span className="doc-instructions">
                                Instructions: {doc.format_instructions}
                              </span>
                            )}
                          </div>
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            onClick={() => handleAddMissingDocument(doc.required_document_id)}
                            disabled={createChecklistMutation.isPending}
                          >
                            Add to Checklist
                          </Button>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </>
            )}
          </Card>
        </div>
      )}

      {/* TAB CONTENT: OVERVIEW & FINANCIAL TERMS */}
      {activeTab === "overview" && (
        <div className="tab-pane-overview">
          <div className="overview-grid">
            <Card
              title="Financial Coverage & Allowances"
              subtitle="Sponsorship package terms from published source record"
            >
              <div className="spec-item">
                <span className="spec-label">Coverage Type:</span>
                <span className="spec-val">
                  <CoverageTierBadge tier={coverage.coverageTier} fallback="Not specified" />
                </span>
              </div>
              <div className="spec-item">
                <span className="spec-label">Tuition Fees:</span>
                <span className="spec-val">
                  {coverage.tuitionIsFull === true ? (
                    <Badge variant="success">{coverage.tuitionLabel ?? "Full Tuition Covered"}</Badge>
                  ) : coverage.tuitionLabel ? (
                    coverage.tuitionLabel
                  ) : (
                    "Not specified"
                  )}
                </span>
              </div>
              <div className="spec-item">
                <span className="spec-label">Monthly Living Allowance:</span>
                <span className="spec-val">
                  {coverage.monthlyAllowanceLabel ?? "Not specified"}
                </span>
              </div>
              {(!coverage.sourceExcerpt ||
                (coverage.coverageSummary &&
                  coverage.coverageSummary !== coverage.sourceExcerpt)) && (
                <div className="spec-item">
                  <span className="spec-label">Coverage Summary:</span>
                  <span className="spec-val">{coverage.coverageSummary ?? "Not specified"}</span>
                </div>
              )}
              {coverage.otherBenefits.length > 0 && (
                <div className="spec-item">
                  <span className="spec-label">Additional Benefits:</span>
                  <span className="spec-val">{coverage.otherBenefits.join(", ")}</span>
                </div>
              )}
              {coverage.sourceExcerpt && (
                <div className="spec-item">
                  <span className="spec-label">
                    {scholarship.approved_version_id
                      ? "Source Quote (Official Portal):"
                      : "Portal Excerpt (Unverified Crawl):"}
                  </span>
                  <span className="spec-val">
                    <blockquote
                      style={{
                        margin: 0,
                        padding: "0.45rem 0.7rem",
                        borderLeft: "3px solid var(--sp-outline)",
                        background: "var(--sp-shell-bg)",
                        fontSize: "0.875rem",
                      }}
                    >
                      &ldquo;{coverage.sourceExcerpt}&rdquo;
                    </blockquote>
                  </span>
                </div>
              )}
              {scholarship.description && (
                <div className="spec-item">
                  <span className="spec-label">Programme Overview:</span>
                  <span className="spec-val">{scholarship.description}</span>
                </div>
              )}
            </Card>

            <Card
              title="Obligations & Programme Scope"
              subtitle="Post-graduation service bonds and verified eligibility scope"
            >
              <div className="spec-item">
                <span className="spec-label">Service Bond:</span>
                <span className="spec-val">
                  {coverage.bondStatus === "clarification" ? (
                    <Badge variant="info">{coverage.bondLabel}</Badge>
                  ) : coverage.bondStatus === "bond_free" ? (
                    <Badge variant="success">{coverage.bondLabel}</Badge>
                  ) : coverage.bondStatus === "required" &&
                    coverage.bondYears !== null &&
                    coverage.bondYears > 0 ? (
                    <strong>{coverage.bondLabel}</strong>
                  ) : coverage.bondStatus === "required" ? (
                    <Badge variant="warning">{coverage.bondLabel}</Badge>
                  ) : (
                    coverage.bondLabel
                  )}
                </span>
              </div>
              <div className="spec-item">
                <span className="spec-label">Service Obligation &amp; Notes:</span>
                <span className="spec-val">
                  {[coverage.bondSummary, coverage.notes].filter(Boolean).join(" · ") ||
                    "Not specified in published record"}
                </span>
              </div>
              <div className="spec-item">
                <span className="spec-label">Study Level:</span>
                <span className="spec-val">{formatStudyLevels(scholarship)}</span>
              </div>
              <div className="spec-item">
                <span className="spec-label">Target Fields:</span>
                <span className="spec-val">{formatFieldsOfStudy(scholarship)}</span>
              </div>
            </Card>
          </div>
        </div>
      )}
    </div>
  );
};
