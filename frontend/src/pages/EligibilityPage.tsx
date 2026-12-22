import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useInRouterContext } from "react-router-dom";
import { AlertCircle, CheckCircle2, CircleHelp, Clock3, ExternalLink, LoaderCircle, MessageSquare, RotateCcw } from "lucide-react";
import { getChatStatus } from "../api/chat";
import { ApiError } from "../api/client";
import {
  evaluateScholarshipEligibility as evaluateScholarship,
  evaluateWhatIfEligibility as evaluateWhatIf,
  getSavedEligibility,
  listPublishedScholarships,
} from "../api/eligibility";
import {
  cancelProfileChangeProposal as cancelProfileChange,
  confirmProfileChangeProposal as confirmProfileChange,
  createProfileChangeProposal,
  getMyProfile,
} from "../api/profiles";
import { Badge, Button, Card, Input } from "../components/ui";
import { formatMytDate } from "../utils/mytDate";
import { applicationKeys } from "../features/applications/hooks";
import { taskKeys } from "../features/applications/taskHooks";
import { comparisonKeys } from "../features/comparison/hooks";
import { ChatAssistantPanel } from "../features/eligibility/ChatAssistantPanel";
import { notificationKeys } from "../features/notifications/hooks";
import { eligibilityKeys, profileKeys } from "../features/profile/hooks";
import { useProposalCountdown } from "../features/profile/useProposalCountdown";
import {
  EligibilityEvaluationBatch,
  EligibilityEvaluationResult,
  EligibilityWhatIfRequest,
  EligibilityWhatIfResponse,
  OverallEligibility,
  ProfileChangeProposalResponse,
  RequirementEvaluation,
  RequirementOutcome,
  ScholarshipRead,
  SimulationOverrides,
  UnresolvedReason,
} from "../types/api";
import "./eligibility.css";

const reasonCopy = {
  missing_student_data: "Student information is missing.",
  subjective: "This requirement needs human review.",
  unsupported_requirement: "This requirement is not supported by automatic evaluation.",
  malformed_requirement: "The published requirement needs review.",
  not_comparable: "This value cannot be compared safely.",
  no_requirements: "No approved requirements are published.",
} satisfies Record<UnresolvedReason, string>;

const resultCopy: Record<OverallEligibility, string> = {
  [OverallEligibility.MEETS_RECORDED_REQUIREMENTS]: "Meets recorded requirements",
  [OverallEligibility.DOES_NOT_MEET_RECORDED_REQUIREMENTS]: "Does not meet recorded requirements",
  [OverallEligibility.NEEDS_CLARIFICATION]: "Needs clarification",
};

function ResultCard({ result }: { result: EligibilityEvaluationResult }) {
  return (
    <Card className="eligibility-result-card">
      <div className="eligibility-card-heading">
        <div>
          <p className="eligibility-eyebrow">Eligibility result</p>
          <h3>{result.scholarship_title ?? result.scholarship_id}</h3>
        </div>
        <Badge variant={result.overall_result === OverallEligibility.MEETS_RECORDED_REQUIREMENTS ? "success" : result.overall_result === OverallEligibility.DOES_NOT_MEET_RECORDED_REQUIREMENTS ? "danger" : "warning"}>
          {resultCopy[result.overall_result]}
        </Badge>
      </div>
      {result.overall_reason_code === UnresolvedReason.NO_REQUIREMENTS && (
        <p className="eligibility-note"><CircleHelp size={16} />{result.overall_reason ?? reasonCopy.no_requirements}</p>
      )}
      <ul className="requirement-list">
        {result.evaluations.map((item: RequirementEvaluation) => (
          <li key={item.requirement_id}>
            <div className="requirement-state">
              {item.state === RequirementOutcome.SATISFIED ? <CheckCircle2 aria-hidden="true" /> : item.state === RequirementOutcome.UNMET ? <AlertCircle aria-hidden="true" /> : <CircleHelp aria-hidden="true" />}
              <strong>{item.criterion_name}</strong>
              <span>{item.is_mandatory ? "Required" : "Optional"}</span>
            </div>
            <p>{item.state.replaceAll("_", " ")} · {item.student_value == null ? "Not provided" : `${item.student_value}${item.unit ? ` ${item.unit}` : ""}`}</p>
            {item.reason_code && <p className="eligibility-muted">{reasonCopy[item.reason_code]}</p>}
            {item.source_excerpt && <blockquote><b>Source text</b><br />{item.source_excerpt}</blockquote>}
          </li>
        ))}
      </ul>
      <div className="eligibility-meta">
        <span>{result.freshness ?? "Freshness unknown"}</span>
        <span>{result.last_verified_at ? `Verified ${formatMytDate(result.last_verified_at, "Not verified", { includeZone: true })}` : "Not verified"}</span>
        <span>{result.deadline ? `Deadline ${formatMytDate(result.deadline, "Unknown deadline", { includeZone: true })}` : "Unknown deadline"}</span>
      </div>
      <p className="eligibility-disclaimer">This result reflects recorded requirements and does not guarantee selection.</p>
    </Card>
  );
}

function ImpactView({ response }: { response: EligibilityWhatIfResponse }) {
  return (
    <section className="eligibility-results" aria-label="What-if results">
      <p className="simulation-banner">Hypothetical: nothing was saved.</p>
      {response.items.map((item) => <div key={item.scholarship_id}>
        <p className="eligibility-change-title">{item.scholarship_title ?? item.scholarship_id}: {resultCopy[item.before.overall_result]} → {resultCopy[item.after.overall_result]}</p>
        <ResultCard result={item.after} />
      </div>)}
      {(response.unchanged ?? []).map((item) => <p className="eligibility-unchanged" key={item.scholarship_id}>{item.scholarship_title ?? item.scholarship_id} is unaffected and remains {resultCopy[item.overall_result]}.</p>)}
      {response.evaluated_count === 0 && <p>No scholarships were evaluated for this scope.</p>}
      {response.truncated && <p className="eligibility-muted">Some results are not shown because the scope reached its result limit.</p>}
    </section>
  );
}

function ProposalPreview({ proposal, busy, onConfirm, onCancel }: {
  proposal: ProfileChangeProposalResponse;
  busy: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const remaining = useProposalCountdown(proposal.expires_at, proposal.server_now);
  const expired = remaining === 0;
  return <Card className="proposal-preview">
    <div className="eligibility-card-heading"><div><p className="eligibility-eyebrow">Profile change proposal</p><h3>Review before saving</h3></div><span className="eligibility-countdown"><Clock3 size={15} /> {expired ? "Expired, start again" : `Expires in ${Math.floor(remaining / 60)}:${String(remaining % 60).padStart(2, "0")}`}</span></div>
    {proposal.changes.map((change) => <p key={change.field}><strong>{change.label}:</strong> {change.before ?? "Not provided"} → {change.after ?? "Not provided"}{change.unit ? ` ${change.unit}` : ""}</p>)}
    <ImpactView response={proposal.impact} />
    <div className="eligibility-actions"><Button disabled={busy || expired} onClick={onConfirm}>Confirm change</Button><Button variant="outline" disabled={busy} onClick={onCancel}>Cancel</Button></div>
  </Card>;
}

export function EligibilityPage() {
  const client = useQueryClient();
  const inRouter = useInRouterContext();
  const chatStatus = useQuery({
    queryKey: ["chat", "status"],
    queryFn: getChatStatus,
    retry: false,
    staleTime: 60_000,
    refetchInterval: (query) => query.state.data?.warming_up ? 4_000 : false,
  });
  const [scholarshipId, setScholarshipId] = useState("");
  const [scope, setScope] = useState<"named" | "saved" | "all">("named");
  const [cgpa, setCgpa] = useState("");
  const [spmACount, setSpmACount] = useState("");
  const [income, setIncome] = useState("");
  const [incomeUnknown, setIncomeUnknown] = useState(false);
  const [field, setField] = useState("");
  const [studyLevel, setStudyLevel] = useState("");
  const [proposal, setProposal] = useState<ProfileChangeProposalResponse | null>(null);
  const [confirmationMessage, setConfirmationMessage] = useState("");
  const scholarships = useQuery({
    queryKey: eligibilityKeys.publishedList(),
    queryFn: () => listPublishedScholarships(),
  });
  const profile = useQuery({ queryKey: profileKeys.me(), queryFn: getMyProfile, retry: false });
  const profileMissing =
    (profile.isSuccess && profile.data === null) ||
    (profile.isError && profile.error instanceof ApiError && profile.error.status === 404);
  const saved = useQuery({
    queryKey: eligibilityKeys.savedBatch(),
    queryFn: getSavedEligibility,
    enabled: profile.isSuccess && profile.data !== null,
  });
  const evaluation = useMutation({ mutationFn: evaluateScholarship });
  const whatIf = useMutation({ mutationFn: evaluateWhatIf });
  const makeProposal = useMutation({ mutationFn: createProfileChangeProposal, onSuccess: (value) => setProposal(value) });
  const confirm = useMutation({ mutationFn: confirmProfileChange, onSuccess: async (value) => {
    setProposal(null); setConfirmationMessage(`${value.tasks_created} preparation task${value.tasks_created === 1 ? "" : "s"} created.`);
    await Promise.all([
      client.invalidateQueries({ queryKey: profileKeys.all }),
      client.invalidateQueries({ queryKey: eligibilityKeys.all }),
      client.invalidateQueries({ queryKey: applicationKeys.all }),
      client.invalidateQueries({ queryKey: notificationKeys.all }),
      client.invalidateQueries({ queryKey: taskKeys.all }),
      client.invalidateQueries({ queryKey: comparisonKeys.all }),
    ]);
  }});
  const cancel = useMutation({ mutationFn: cancelProfileChange, onSuccess: () => setProposal(null) });
  const selected = useMemo(() => (scholarships.data ?? []).find((item: ScholarshipRead) => item.id === scholarshipId), [scholarships.data, scholarshipId]);
  const errorText = (error: unknown) => error instanceof ApiError ? error.message : "The request failed. Please try again.";
  const overrides = (): SimulationOverrides => {
    const value: SimulationOverrides = {};
    if (cgpa.trim()) value.cgpa = Number(cgpa);
    if (spmACount.trim()) value.spm_a_count = Number(spmACount);
    if (incomeUnknown) value.household_income = null;
    else if (income.trim()) value.household_income = Number(income);
    if (field.trim()) value.intended_field = field.trim();
    if (studyLevel) value.study_level = studyLevel;
    return value;
  };
  const handleWhatIf = (event: React.FormEvent) => {
    event.preventDefault();
    const data = overrides();
    const request: EligibilityWhatIfRequest = { scope, overrides: data };
    if (scope === "named") request.scholarship_ids = [scholarshipId];
    whatIf.mutate(request);
  };
  const handleProposal = () => makeProposal.mutate(overrides());
  const hasEvaluationState = Boolean(scholarshipId || evaluation.data || evaluation.isError);
  const handleResetEvaluation = () => {
    setScholarshipId("");
    evaluation.reset();
  };
  const hasWhatIfState = Boolean(
    cgpa.trim() ||
      spmACount.trim() ||
      income.trim() ||
      incomeUnknown ||
      field.trim() ||
      studyLevel ||
      scope !== "named" ||
      whatIf.data ||
      whatIf.isError ||
      makeProposal.isError ||
      proposal ||
      confirm.isError ||
      cancel.isError ||
      confirmationMessage
  );
  const handleResetWhatIf = () => {
    setScope("named");
    setCgpa("");
    setSpmACount("");
    setIncome("");
    setIncomeUnknown(false);
    setField("");
    setStudyLevel("");
    setProposal(null);
    setConfirmationMessage("");
    whatIf.reset();
    makeProposal.reset();
    confirm.reset();
    cancel.reset();
  };

  return <div className="eligibility-page">
    <header className="eligibility-page-header">
      <p className="eligibility-eyebrow">ScholarPal · Student workspace</p>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "1rem", flexWrap: "wrap" }}>
        <div>
          <h1>Eligibility &amp; What-If Simulator</h1>
          <p>Check published requirements, explore hypothetical profile changes, and confirm updates before saving.</p>
        </div>
        <div className="eligibility-actions">
          {chatStatus.data?.enabled && (
            <Button type="button" size="sm" onClick={() => {
              document.getElementById("scholarpal-chat")?.scrollIntoView?.({ block: "center" });
              document.getElementById("scholarpal-message")?.focus({ preventScroll: true });
            }}>
              <MessageSquare size={16} aria-hidden="true" /> Ask ScholarPal
            </Button>
          )}
          {inRouter && (
            <Link className="btn btn-outline btn-sm" to="/profile/changes">
              Full Profile-Change Editor
            </Link>
          )}
        </div>
      </div>
    </header>
    {profileMissing && <Card><h2>Create your student profile</h2><p>Add your profile details to evaluate eligibility. Profile creation saves the initial profile; later changes use a proposal and confirmation.</p>{inRouter ? <Link className="btn btn-primary btn-md" to="/profile">Open profile</Link> : <a className="btn btn-primary btn-md" href="/profile">Open profile</a>}</Card>}
    {profile.isError && !profileMissing && <p role="alert">Could not load your profile: {errorText(profile.error)}</p>}
    {scholarships.isError && <p role="alert">Could not load published scholarships: {errorText(scholarships.error)}</p>}
    {confirmationMessage && <p className="eligibility-success" role="status">{confirmationMessage}</p>}
    <div className="eligibility-grid">
      <section className="eligibility-column">
        <Card>
          <p className="eligibility-eyebrow">Current profile</p>
          <h2>Check a scholarship</h2>
          <label className="eligibility-label" htmlFor="scholarship-select">Published scholarship</label>
          <select id="scholarship-select" className="eligibility-select" value={scholarshipId} onChange={(e) => setScholarshipId(e.target.value)}>
            <option value="">Choose a scholarship</option>
            {(scholarships.data ?? []).map((item) => <option key={item.id} value={item.id}>{item.title} · {item.provider}</option>)}
          </select>
          <div className="eligibility-actions">
            <Button disabled={!scholarshipId || evaluation.isPending || profileMissing || profile.isError} onClick={() => evaluation.mutate(scholarshipId)}>Evaluate eligibility</Button>
            {hasEvaluationState && (
              <Button type="button" variant="outline" disabled={evaluation.isPending} onClick={handleResetEvaluation}>
                <RotateCcw size={14} aria-hidden="true" /> Reset
              </Button>
            )}
          </div>
          {evaluation.isError && <p role="alert">{errorText(evaluation.error)}</p>}
          {evaluation.data && <ResultCard result={evaluation.data} />}
        </Card>
        <Card><p className="eligibility-eyebrow">Saved applications</p><h2>Your saved results</h2>{saved.isLoading && <LoaderCircle className="eligibility-spinner" aria-label="Loading" />}{saved.isError && <p role="alert">{errorText(saved.error)}</p>}{(saved.data?.items ?? []).map((item) => <div className="saved-result-row" key={item.scholarship_id}>{inRouter ? <Link to={`/scholarships/${item.scholarship_id}`} className="portal-link">{item.scholarship_title ?? item.scholarship_id}</Link> : <span>{item.scholarship_title ?? item.scholarship_id}</span>}<Badge variant={item.overall_result === OverallEligibility.MEETS_RECORDED_REQUIREMENTS ? "success" : item.overall_result === OverallEligibility.DOES_NOT_MEET_RECORDED_REQUIREMENTS ? "danger" : "warning"}>{resultCopy[item.overall_result]}</Badge></div>)}{saved.data?.items.length === 0 && <p>No saved scholarship applications yet.</p>}</Card>
      </section>
      <section className="eligibility-column">
        <Card><p className="eligibility-eyebrow">Scenario builder</p><h2>What if your profile changed?</h2><form className="whatif-form" onSubmit={handleWhatIf}>
          <label className="eligibility-label" htmlFor="whatif-scope">Apply scenario to</label><select id="whatif-scope" className="eligibility-select" value={scope} onChange={(e) => setScope(e.target.value as typeof scope)}><option value="named">This scholarship</option><option value="saved">My saved applications</option><option value="all">All published scholarships</option></select>
          {scope === "named" && <select className="eligibility-select" aria-label="Scholarship for scenario" value={scholarshipId} onChange={(e) => setScholarshipId(e.target.value)}><option value="">Choose a scholarship</option>{(scholarships.data ?? []).map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}</select>}
          <Input label="CGPA (0–4)" type="number" min="0" max="4" step="0.01" value={cgpa} onChange={(e) => setCgpa(e.target.value)} />
          <Input label="SPM A's (0–20)" type="number" min="0" max="20" step="1" placeholder="Optional for SPM leavers" value={spmACount} onChange={(e) => setSpmACount(e.target.value)} />
          <Input label="Household income (RM/month)" type="number" min="0" step="0.01" value={income} disabled={incomeUnknown} onChange={(e) => setIncome(e.target.value)} />
          <label className="eligibility-checkbox"><input type="checkbox" checked={incomeUnknown} onChange={(e) => { setIncomeUnknown(e.target.checked); if (e.target.checked) setIncome(""); }} /> I don't know my income</label>
          <Input label="Field of study" value={field} onChange={(e) => setField(e.target.value)} />
          <label className="eligibility-label" htmlFor="study-level">Study level</label><select id="study-level" className="eligibility-select" value={studyLevel} onChange={(e) => setStudyLevel(e.target.value)}><option value="">No change</option>{["Secondary", "Pre-University", "Undergraduate", "Postgraduate"].map((level) => <option key={level}>{level}</option>)}</select>
          <div className="eligibility-actions">
            <Button type="submit" disabled={whatIf.isPending || profileMissing || profile.isError || (scope === "named" && !scholarshipId)}>Preview what-if</Button>
            <Button type="button" variant="outline" disabled={makeProposal.isPending || profileMissing || profile.isError || !Object.keys(overrides()).length} onClick={handleProposal}>Apply to my profile</Button>
            {hasWhatIfState && (
              <Button
                type="button"
                variant="outline"
                disabled={whatIf.isPending || makeProposal.isPending || confirm.isPending || cancel.isPending}
                onClick={handleResetWhatIf}
              >
                <RotateCcw size={14} aria-hidden="true" /> Reset
              </Button>
            )}
          </div>
        </form>
        {whatIf.isError && <p role="alert">{errorText(whatIf.error)}</p>}{whatIf.data && <ImpactView response={whatIf.data} />}{whatIf.data?.items.length === 0 && <Button type="button" disabled={makeProposal.isPending || profileMissing || profile.isError || !Object.keys(overrides()).length} onClick={handleProposal}>Create a profile-change proposal</Button>}
        {makeProposal.isError && <p role="alert">{errorText(makeProposal.error)}</p>}
        {proposal && <ProposalPreview proposal={proposal} busy={confirm.isPending || cancel.isPending} onConfirm={() => confirm.mutate(proposal.proposal_id)} onCancel={() => cancel.mutate(proposal.proposal_id)} />}
        {confirm.isError && <p role="alert">{errorText(confirm.error)}</p>}{cancel.isError && <p role="alert">{errorText(cancel.error)}</p>}
        {selected?.deadline && new Date(selected.deadline).getTime() < Date.now() && <p className="eligibility-deadline"><ExternalLink size={16} /> Deadline passed; listing may be outdated. Check the official portal.</p>}
        </Card>
      </section>
    </div>
    {chatStatus.data?.enabled && (
      <div style={{ marginTop: "1.25rem" }}>
        <ChatAssistantPanel profileMissing={profileMissing} status={chatStatus.data} />
      </div>
    )}
    {chatStatus.isError && !chatStatus.data && (
      <Button type="button" size="sm" variant="outline" onClick={() => void chatStatus.refetch()}>
        Retry chat connection
      </Button>
    )}
  </div>;
}
