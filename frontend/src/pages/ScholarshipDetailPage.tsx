import React, { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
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
} from "lucide-react";
import { parseProfileApiError } from "../api/profiles";
import { ProposalCard } from "../components/ProposalCard";
import { ReadinessBar } from "../components/ReadinessBar";
import {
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
  useSyncChecklistRequirements,
  useUpdateChecklistItem,
} from "../features/preparation/hooks";
import {
  useCancelProfileChange,
  useConfirmProfileChange,
  useCreateProfile,
  useCreateProfileChangeProposal,
  useMyProfile,
  useScholarshipEligibility,
} from "../features/profile/hooks";
import {
  evaluateEligibility,
  getStoredScholarship,
  MockScholarship,
  MockStudentProfile,
} from "../mock/mockData";
import {
  ApplicationStage,
  StudyLevel,
} from "../types";
import type {
  DocumentChecklistItemRead,
  ProfileChangeProposalResponse,
  SimulationOverrides,
  StudentProfileRead,
} from "../types/api";

function toEvaluatorProfile(
  profile: StudentProfileRead | null | undefined,
  fullName?: string | null,
  email?: string | null
): MockStudentProfile {
  return {
    id: profile?.id ?? "guest-profile",
    user_id: profile?.user_id ?? "guest",
    full_name: fullName ?? "Student",
    email: email ?? "",
    study_level: profile?.study_level ?? StudyLevel.UNDERGRADUATE,
    nationality: profile?.nationality ?? profile?.citizenship ?? "",
    citizenship: profile?.citizenship ?? profile?.nationality ?? "",
    state_of_origin: profile?.state_of_origin ?? "",
    field_of_study: profile?.field_of_study ?? "",
    intended_field: profile?.intended_field ?? "",
    // Use NaN when CGPA is unknown so deterministic preview marks CGPA unresolved rather than 0.00
    cgpa: profile?.cgpa != null ? profile.cgpa : Number.NaN,
    household_income: profile?.household_income ?? null,
    academic_results: (profile?.academic_results as Record<string, string>) ?? {},
  };
}

export const ScholarshipDetailPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const { user, isAuthenticated } = useAuth();

  const [scholarship, setScholarship] = useState<MockScholarship | undefined>(() =>
    id ? getStoredScholarship(id) : undefined
  );
  const [activeTab, setActiveTab] = useState<"overview" | "eligibility" | "whatif" | "checklist">(
    "eligibility"
  );

  // Persisted student profile from live API
  const { data: savedProfile } = useMyProfile(isAuthenticated);
  const createProfileMutation = useCreateProfile();
  const createProposalMutation = useCreateProfileChangeProposal();
  const confirmProposalMutation = useConfirmProfileChange();
  const cancelProposalMutation = useCancelProfileChange();

  // What-If Simulator Temporary State (Figure 12 Workflow)
  const [simulatedCgpaDraft, setSimulatedCgpaDraft] = useState<string>("");
  const [simulatedIncomeDraft, setSimulatedIncomeDraft] = useState<string>("");
  const [simulatedStudyLevel, setSimulatedStudyLevel] = useState<string>(StudyLevel.UNDERGRADUATE);
  const [simulatedField, setSimulatedField] = useState<string>("");
  const [hasSimulated, setHasSimulated] = useState<boolean>(false);
  const [whatIfProposal, setWhatIfProposal] = useState<ProfileChangeProposalResponse | null>(null);
  const [whatIfError, setWhatIfError] = useState<string | null>(null);
  const [applySuccessNotice, setApplySuccessNotice] = useState<string | null>(null);

  const [checklistError, setChecklistError] = useState<string | null>(null);
  const [editingItemId, setEditingItemId] = useState<string | null>(null);
  const [notesDraft, setNotesDraft] = useState<string>("");
  const [fileNameDraft, setFileNameDraft] = useState<string>("");

  const { data: applications = [] } = useApplications(isAuthenticated);
  const createApplicationMutation = useCreateApplication();
  const updateApplicationMutation = useUpdateApplication();

  // Live deterministic eligibility from backend when an approved scholarship version exists
  const { data: liveEligibility } = useScholarshipEligibility(
    id,
    isAuthenticated && Boolean(savedProfile)
  );

  useEffect(() => {
    if (id) {
      setScholarship(getStoredScholarship(id));
    }
  }, [id]);

  useEffect(() => {
    if (!hasSimulated) {
      setSimulatedCgpaDraft(savedProfile?.cgpa != null ? String(savedProfile.cgpa) : "");
      setSimulatedIncomeDraft(
        savedProfile?.household_income != null ? String(savedProfile.household_income) : ""
      );
      setSimulatedStudyLevel(savedProfile?.study_level ?? StudyLevel.UNDERGRADUATE);
      setSimulatedField(savedProfile?.field_of_study ?? "");
    }
  }, [savedProfile, hasSimulated]);

  const basePreviewProfile = useMemo(
    () => toEvaluatorProfile(savedProfile, user?.full_name, user?.email),
    [savedProfile, user?.full_name, user?.email]
  );

  if (!scholarship) {
    return (
      <div className="not-found-container">
        <h3>Scholarship Not Found</h3>
        <p>The requested scholarship could not be found or has been archived.</p>
        <Link to="/scholarships">
          <Button variant="outline">
            <ArrowLeft size={16} style={{ marginRight: 6 }} /> Back to Scholarships
          </Button>
        </Link>
      </div>
    );
  }

  // Baseline evaluation (prefer live backend evaluation when available)
  const fallbackBaselineEval = evaluateEligibility(scholarship, basePreviewProfile);

  const parsedSimCgpa =
    simulatedCgpaDraft.trim() === "" ? Number.NaN : Number(simulatedCgpaDraft);
  const parsedSimIncome =
    simulatedIncomeDraft.trim() === "" ? null : Number(simulatedIncomeDraft);

  const simulatedPreviewProfile: MockStudentProfile = {
    ...basePreviewProfile,
    cgpa: Number.isFinite(parsedSimCgpa) ? parsedSimCgpa : Number.NaN,
    household_income:
      parsedSimIncome !== null && Number.isFinite(parsedSimIncome) ? parsedSimIncome : null,
    study_level: simulatedStudyLevel,
    field_of_study: simulatedField,
  };
  const simulatedEval = evaluateEligibility(scholarship, simulatedPreviewProfile);

  // Existing active application check (Rule: Withdrawn applications can be re-tracked)
  const existingApp = applications.find(
    (a) => a.scholarship_id === scholarship.id && a.stage !== ApplicationStage.WITHDRAWN
  );

  const {
    data: checklistData,
    isLoading: isChecklistLoading,
    isError: isChecklistError,
    error: checklistLoadError,
  } = useApplicationChecklist(existingApp?.id, isAuthenticated && Boolean(existingApp?.id));

  const updateChecklistMutation = useUpdateChecklistItem(existingApp?.id ?? "");
  const createChecklistMutation = useCreateChecklistItem(existingApp?.id ?? "");
  const syncChecklistMutation = useSyncChecklistRequirements(existingApp?.id ?? "");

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

  // Preview & Propose What-If values via the persistent proposal/confirmation workflow
  const handleApplyWhatIfToPersistentProfile = async () => {
    if (!isAuthenticated) {
      navigate("/login");
      return;
    }

    setWhatIfError(null);
    setApplySuccessNotice(null);

    let validatedCgpa: number | null = null;
    if (simulatedCgpaDraft.trim() !== "") {
      const num = Number(simulatedCgpaDraft);
      if (!Number.isFinite(num) || num < 0 || num > 4.0) {
        setWhatIfError("CGPA must be a valid number between 0.00 and 4.00.");
        return;
      }
      validatedCgpa = Math.round(num * 100) / 100;
    }

    // Rule 5: Blank household income stays null, never coerced to 0
    let validatedIncome: number | null = null;
    if (simulatedIncomeDraft.trim() !== "") {
      const num = Number(simulatedIncomeDraft);
      if (!Number.isFinite(num) || num < 0) {
        setWhatIfError("Household income cannot be negative.");
        return;
      }
      validatedIncome = Math.round(num * 100) / 100;
    }

    const trimmedField = simulatedField.trim() || null;
    const trimmedLevel = simulatedStudyLevel || null;

    // If no profile row exists yet, create initial profile directly
    if (savedProfile === null) {
      try {
        await createProfileMutation.mutateAsync({
          cgpa: validatedCgpa,
          household_income: validatedIncome,
          study_level: trimmedLevel,
          field_of_study: trimmedField,
        });
        setHasSimulated(false);
        setApplySuccessNotice(
          "Your student profile has been created with these simulated values."
        );
      } catch (err) {
        setWhatIfError(parseProfileApiError(err).message);
      }
      return;
    }

    const overrides: SimulationOverrides = {};
    if (validatedCgpa !== (savedProfile?.cgpa ?? null)) {
      overrides.cgpa = validatedCgpa;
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
      setWhatIfError("No changes detected compared to your saved student profile.");
      return;
    }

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
    setSimulatedIncomeDraft(
      savedProfile?.household_income != null ? String(savedProfile.household_income) : ""
    );
    setSimulatedStudyLevel(savedProfile?.study_level ?? StudyLevel.UNDERGRADUATE);
    setSimulatedField(savedProfile?.field_of_study ?? "");
    setHasSimulated(false);
    setWhatIfError(null);
    setWhatIfProposal(null);
  };

  // Document Readiness comes strictly from backend calculation
  const backendReadiness = checklistData?.readiness ?? existingApp?.readiness ?? null;

  const effectiveOverallStatus = liveEligibility
    ? liveEligibility.overall_result
    : fallbackBaselineEval.overall;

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
            <span className="cycle-pill">Cycle: {scholarship.application_cycle}</span>
            <FreshnessBadge status={scholarship.freshness} />
            {existingApp && (
              <StageBadge
                stage={(existingApp.stage as ApplicationStage) ?? ApplicationStage.SAVED}
              />
            )}
          </div>

          <h2 className="detail-title">{scholarship.title}</h2>

          <div className="detail-header-meta">
            <div className="meta-pill">
              <Clock size={14} />
              <span>
                Last checked: <strong>{scholarship.last_successful_check}</strong>
              </span>
            </div>
            <div className="meta-pill">
              <Calendar size={14} />
              <span>
                Last human review: <strong>{scholarship.last_review_at}</strong>
              </span>
            </div>
            <div className="meta-pill deadline">
              <span>
                Official Deadline:{" "}
                <strong>
                  {scholarship.deadline
                    ? new Date(scholarship.deadline).toLocaleDateString("en-GB", {
                        day: "numeric",
                        month: "short",
                        year: "numeric",
                      })
                    : "TBA"}
                </strong>
              </span>
            </div>
          </div>
        </div>

        <div className="header-actions-col">
          <a
            href={scholarship.official_portal_url}
            target="_blank"
            rel="noopener noreferrer"
            className="btn-portal-official"
          >
            Visit Official Portal <ExternalLink size={16} style={{ marginLeft: 6 }} />
          </a>
          <div className="portal-rule-disclaimer">
            <ShieldAlert size={14} />
            <span>
              Rule 7: ScholarPal is an advisory tool. Official submissions must be completed
              directly on the provider&apos;s portal.
            </span>
          </div>

          {!existingApp ? (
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
          <span>Eligibility Explanation Panel (Rule 2)</span>
        </button>

        <button
          type="button"
          className={`detail-tab ${activeTab === "whatif" ? "active" : ""}`}
          onClick={() => setActiveTab("whatif")}
        >
          <Sparkles size={16} />
          <span>What-If Simulation (Figure 12)</span>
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
              <OverallEligibilityBadge status={effectiveOverallStatus} />
            </div>
            <div className="verdict-banner-right">
              <span className="rule-compliance-tag">
                Complies with Non-Negotiable Rule 2 (No LLM hallucinations)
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
            {liveEligibility ? (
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
                    <a
                      href={scholarship.official_portal_url}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      Official provider portal ↗
                    </a>
                  </details>
                </article>
              ))
            ) : (
              fallbackBaselineEval.evaluations.map((item) => (
                <article key={item.requirement_id} className="evidence-row">
                  <header>
                    <strong>{item.description}</strong>
                    <RequirementOutcomeBadge outcome={item.outcome} />
                  </header>
                  <small>{item.is_mandatory ? "Mandatory" : "Priority / optional"}</small>
                  <p>{item.reason}</p>
                  <details>
                    <summary>View evidence</summary>
                    <blockquote>{item.source_excerpt || "Source excerpt unavailable."}</blockquote>
                    <a
                      href={scholarship.official_portal_url}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      Official provider portal ↗
                    </a>
                  </details>
                </article>
              ))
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
                  }}
                />
                <span className="form-help">
                  Saved Profile:{" "}
                  {savedProfile?.cgpa != null ? savedProfile.cgpa.toFixed(2) : "Not specified"}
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
                  placeholder="Leave blank if unknown (Rule 5)"
                  value={simulatedIncomeDraft}
                  onChange={(e) => {
                    setSimulatedIncomeDraft(e.target.value);
                    setHasSimulated(true);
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
                  }}
                >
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
                  onClick={handleApplyWhatIfToPersistentProfile}
                  size="sm"
                  disabled={
                    !hasSimulated ||
                    createProposalMutation.isPending ||
                    createProfileMutation.isPending
                  }
                >
                  {createProposalMutation.isPending || createProfileMutation.isPending
                    ? "Generating Proposal..."
                    : "Preview & Apply to Saved Profile"}
                </Button>
              </div>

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

            {/* Live Eligibility Diff */}
            <Card
              title="Simulated Reassessment Diff"
              subtitle="Comparison between baseline saved profile and proposed what-if values"
            >
              <div className="diff-header-box">
                <div className="diff-box">
                  <span className="diff-title">Current Baseline:</span>
                  <OverallEligibilityBadge status={effectiveOverallStatus} />
                </div>
                <div className="diff-arrow" aria-hidden="true">
                  ➔
                </div>
                <div className="diff-box">
                  <span className="diff-title">Simulated What-If:</span>
                  <OverallEligibilityBadge status={simulatedEval.overall} />
                </div>
              </div>

              <div className="criteria-diff-list">
                {simulatedEval.evaluations.map((simReq) => {
                  const baseReq = fallbackBaselineEval.evaluations.find(
                    (b) => b.requirement_id === simReq.requirement_id
                  );
                  const changed = baseReq?.outcome !== simReq.outcome;

                  return (
                    <div
                      key={simReq.requirement_id}
                      className={`diff-item-row ${changed ? "diff-highlight" : ""}`}
                    >
                      <div className="diff-item-left">
                        <strong>{simReq.description}</strong>
                        <p className="diff-item-reason">{simReq.reason}</p>
                      </div>
                      <div className="diff-item-right">
                        {changed && baseReq ? (
                          <div className="diff-badge-transition">
                            <span className="old-state">{baseReq.outcome}</span>
                            <span aria-hidden="true">➔</span>
                            <RequirementOutcomeBadge outcome={simReq.outcome} />
                          </div>
                        ) : (
                          <RequirementOutcomeBadge outcome={simReq.outcome} />
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </Card>
          </div>
        </div>
      )}

      {/* TAB CONTENT: CHECKLIST AND READINESS BAR */}
      {activeTab === "checklist" && (
        <div className="tab-pane-checklist">
          <Card
            title="Document Readiness Evaluation"
            subtitle="Backend-calculated readiness percentage"
          >
            <ReadinessBar readiness={backendReadiness} showCounts={true} />

            <div className="formula-explanation">
              <code>
                Document Readiness = (Known Required Documents Ready / Total Known Required
                Documents) * 100%
              </code>
              <p>
                Optional documents do not affect readiness. If no required documents are specified
                by an approved version of the scholarship, readiness displays{" "}
                <strong>N/A (Not Available)</strong> rather than 100%.
              </p>
            </div>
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
                                <button
                                  type="button"
                                  className="signin-register-link"
                                  style={{ marginTop: "0.25rem", fontSize: "0.82rem" }}
                                  onClick={() => handleOpenItemEditor(item)}
                                >
                                  {item.notes || item.file_name
                                    ? "Edit notes / file ref"
                                    : "Add notes / file ref"}
                                </button>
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
            <Card title="Financial Coverage & Allowances" subtitle="Sponsorship package terms">
              <div className="spec-item">
                <span className="spec-label">Tuition Fees:</span>
                <span className="spec-val">
                  {scholarship.tuition_covered ? (
                    <Badge variant="success">100% Fully Covered</Badge>
                  ) : (
                    "Partial"
                  )}
                </span>
              </div>
              <div className="spec-item">
                <span className="spec-label">Monthly Living Allowance:</span>
                <span className="spec-val">
                  RM {scholarship.monthly_allowance.toLocaleString()} / month
                </span>
              </div>
              <div className="spec-item">
                <span className="spec-label">Coverage Summary:</span>
                <span className="spec-val">{scholarship.coverage_summary}</span>
              </div>
              <div className="spec-item">
                <span className="spec-label">Estimated Annual Cost:</span>
                <span className="spec-val">
                  RM {scholarship.estimated_annual_cost.toLocaleString()}
                </span>
              </div>
            </Card>

            <Card
              title="Obligations & Governance"
              subtitle="Post-graduation service bonds and academic conditions"
            >
              <div className="spec-item">
                <span className="spec-label">Service Bond Duration:</span>
                <span className="spec-val">
                  {scholarship.bond_duration_years > 0 ? (
                    <strong>{scholarship.bond_duration_years} Years Obligation</strong>
                  ) : (
                    <Badge variant="success">Bond-Free</Badge>
                  )}
                </span>
              </div>
              <div className="spec-item">
                <span className="spec-label">Service Obligation Details:</span>
                <span className="spec-val">{scholarship.service_obligation_notes}</span>
              </div>
              <div className="spec-item">
                <span className="spec-label">Renewal Conditions:</span>
                <span className="spec-val">{scholarship.renewal_conditions}</span>
              </div>
            </Card>
          </div>
        </div>
      )}
    </div>
  );
};
