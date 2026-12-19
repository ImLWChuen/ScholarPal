import { FormEvent, useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError } from "../api/client";
import {
  cancelProfileChangeProposal as cancelProfileChange,
  confirmProfileChangeProposal as confirmProfileChange,
  createMyProfile,
  createProfileChangeProposal,
  getMyProfile,
} from "../api/profiles";
import { Button, Card, Input } from "../components/ui";
import { applicationKeys } from "../features/applications/hooks";
import { taskKeys } from "../features/applications/taskHooks";
import { comparisonKeys } from "../features/comparison/hooks";
import { notificationKeys } from "../features/notifications/hooks";
import { eligibilityKeys, profileKeys } from "../features/profile/hooks";
import { useProposalCountdown } from "../features/profile/useProposalCountdown";
import {
  OverallEligibility,
  type ProfileChangeProposalResponse,
  type SimulationOverrides,
  type StudentProfileCreateRequest,
} from "../types/api";
import "./eligibility.css";

const VERDICT_LABELS: Record<string, string> = {
  [OverallEligibility.MEETS_RECORDED_REQUIREMENTS]: "Meets recorded requirements",
  [OverallEligibility.DOES_NOT_MEET_RECORDED_REQUIREMENTS]: "Does not meet recorded requirements",
  [OverallEligibility.NEEDS_CLARIFICATION]: "Needs clarification",
};

type Draft = {
  cgpa: string;
  household_income: string;
  intended_field: string;
  study_level: string;
  nationality: string;
  citizenship: string;
  state_of_origin: string;
  academic_results: string;
};
const emptyDraft: Draft = {
  cgpa: "", household_income: "", intended_field: "", study_level: "",
  nationality: "", citizenship: "", state_of_origin: "", academic_results: "{}",
};

const MAX_ACADEMIC_RESULTS_BYTES = 8192;
const MAX_ACADEMIC_RESULTS_DEPTH = 4;

function validateAcademicResultsJson(raw: string): Record<string, unknown> | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw || "{}");
  } catch {
    throw new Error("Enter academic results as valid JSON with an exam, subjects, and grades.");
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error("Academic results must be a JSON object.");
  }
  const results = parsed as Record<string, unknown>;
  if (new TextEncoder().encode(JSON.stringify(results)).length > MAX_ACADEMIC_RESULTS_BYTES) {
    throw new Error("Academic results are too large; the limit is 8 KB.");
  }

  let entryCount = 0;
  const checkDepth = (value: unknown, depth: number): void => {
    if (depth > MAX_ACADEMIC_RESULTS_DEPTH) {
      throw new Error("Academic results are nested too deeply; use at most 4 levels.");
    }
    if (Array.isArray(value)) {
      entryCount += value.length;
      value.forEach((item) => checkDepth(item, depth + 1));
    } else if (value && typeof value === "object") {
      const entries = Object.entries(value);
      entryCount += entries.length;
      entries.forEach(([, item]) => checkDepth(item, depth + 1));
    }
    if (entryCount > 100) {
      throw new Error("Academic results contain too many entries; the limit is 100.");
    }
  };
  checkDepth(results, 1);

  if ("exam" in results || "subjects" in results) {
    if (
      Object.keys(results).some((key) => key !== "exam" && key !== "subjects") ||
      typeof results.exam !== "string" ||
      !results.exam.trim() ||
      results.exam.trim().length > 50 ||
      !Array.isArray(results.subjects) ||
      results.subjects.length < 1 ||
      results.subjects.length > 50
    ) {
      throw new Error("Use an exam name and a list of 1–50 subjects with a name and grade.");
    }
    for (const subject of results.subjects) {
      const fields = subject && typeof subject === "object" && !Array.isArray(subject)
        ? (subject as Record<string, unknown>)
        : null;
      if (
        !fields ||
        Object.keys(fields).some((key) => key !== "name" && key !== "grade") ||
        typeof fields.name !== "string" ||
        !fields.name.trim() ||
        fields.name.trim().length > 100 ||
        !["string", "number"].includes(typeof fields.grade)
      ) {
        throw new Error("Each subject needs a name and a recognized grade.");
      }
    }
  }
  return results;
}

export function ProfileChangePage() {
  const queryClient = useQueryClient();
  const profile = useQuery({ queryKey: profileKeys.me(), queryFn: getMyProfile, retry: false });
  const [draft, setDraft] = useState(emptyDraft);
  const [proposal, setProposal] = useState<ProfileChangeProposalResponse | null>(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const proposalSecondsRemaining = useProposalCountdown(
    proposal?.expires_at ?? "",
    proposal?.server_now ?? "",
  );

  useEffect(() => {
    if (profile.data) setDraft({
      cgpa: profile.data.cgpa == null ? "" : String(profile.data.cgpa),
      household_income: profile.data.household_income == null ? "" : String(profile.data.household_income),
      intended_field: profile.data.intended_field ?? profile.data.field_of_study ?? "",
      study_level: profile.data.study_level ?? "",
      nationality: profile.data.nationality ?? "",
      citizenship: profile.data.citizenship ?? "",
      state_of_origin: profile.data.state_of_origin ?? "",
      academic_results: JSON.stringify(profile.data.academic_results ?? {}, null, 2),
    });
  }, [profile.data]);

  const create = useMutation({ mutationFn: createMyProfile, onSuccess: async () => {
    setMessage("Profile created."); setError("");
    await queryClient.invalidateQueries({ queryKey: profileKeys.all });
    await queryClient.invalidateQueries({ queryKey: eligibilityKeys.all });
  }});
  const propose = useMutation({ mutationFn: createProfileChangeProposal, onSuccess: (data) => { setProposal(data); setMessage(""); setError(""); } });
  const confirm = useMutation({ mutationFn: confirmProfileChange, onSuccess: async (data) => {
    setProposal(null); setMessage(`${data.tasks_created} preparation task${data.tasks_created === 1 ? "" : "s"} created.`);
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: profileKeys.all }),
      queryClient.invalidateQueries({ queryKey: eligibilityKeys.all }),
      queryClient.invalidateQueries({ queryKey: applicationKeys.all }),
      queryClient.invalidateQueries({ queryKey: notificationKeys.all }),
      queryClient.invalidateQueries({ queryKey: taskKeys.all }),
      queryClient.invalidateQueries({ queryKey: comparisonKeys.all }),
    ]);
  }});
  const cancel = useMutation({ mutationFn: cancelProfileChange, onSuccess: () => setProposal(null) });
  const loading = create.isPending || propose.isPending || confirm.isPending || cancel.isPending;
  const showError = (value: unknown) => {
    if (!(value instanceof ApiError)) { setError("The request failed. Please try again."); return; }
    const detail = (value.details as { detail?: { code?: string; message?: string } } | undefined)?.detail;
    const messages: Record<string, string> = {
      proposal_expired: "This proposal expired. Review your profile and create a new proposal.",
      profile_changed: "Your saved profile changed. Reload it and review a new proposal.",
      proposal_cancelled: "This proposal was cancelled. Create a new one to continue.",
      no_changes: "These values already match your profile; there is nothing to confirm.",
    };
    setError((detail?.code && messages[detail.code]) || detail?.message || value.message);
  };

  const isCreate =
    (profile.isSuccess && profile.data === null) ||
    (profile.isError && profile.error instanceof ApiError && profile.error.status === 404);

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault(); setError(""); setMessage("");
    if (isCreate) {
      let academicResults: Record<string, unknown>;
      try {
        academicResults = validateAcademicResultsJson(draft.academic_results) ?? {};
      } catch (validationError) {
        setError(validationError instanceof Error ? validationError.message : "Academic results are invalid.");
        return;
      }
      const payload: StudentProfileCreateRequest = {
        cgpa: draft.cgpa === "" ? null : Number(draft.cgpa),
        household_income: draft.household_income === "" ? null : Number(draft.household_income),
        intended_field: draft.intended_field || null,
        study_level: draft.study_level || null,
        nationality: draft.nationality || null,
        citizenship: draft.citizenship || null,
        state_of_origin: draft.state_of_origin || null,
        academic_results: academicResults,
      };
      create.mutate(payload, { onError: showError });
      return;
    }
    const changes: SimulationOverrides = {};
    if (draft.cgpa !== (profile.data?.cgpa == null ? "" : String(profile.data.cgpa))) changes.cgpa = draft.cgpa === "" ? null : Number(draft.cgpa);
    if (draft.household_income !== (profile.data?.household_income == null ? "" : String(profile.data.household_income))) changes.household_income = draft.household_income === "" ? null : Number(draft.household_income);
    if (draft.intended_field !== (profile.data?.intended_field ?? profile.data?.field_of_study ?? "")) changes.intended_field = draft.intended_field || null;
    if (draft.study_level !== (profile.data?.study_level ?? "")) changes.study_level = draft.study_level || null;
    if (draft.nationality !== (profile.data?.nationality ?? "")) changes.nationality = draft.nationality || null;
    if (draft.citizenship !== (profile.data?.citizenship ?? "")) changes.citizenship = draft.citizenship || null;
    if (draft.state_of_origin !== (profile.data?.state_of_origin ?? "")) changes.state_of_origin = draft.state_of_origin || null;
    if (draft.academic_results !== JSON.stringify(profile.data?.academic_results ?? {}, null, 2)) {
      try {
        changes.academic_results = validateAcademicResultsJson(draft.academic_results) ?? {};
      } catch (validationError) {
        setError(validationError instanceof Error ? validationError.message : "Academic results are invalid.");
        return;
      }
    }
    if (!Object.keys(changes).length) { setMessage("Your profile already has these values."); return; }
    propose.mutate(changes, { onError: showError });
  };

  return <div className="eligibility-page">
    <header className="eligibility-page-header"><p className="eligibility-eyebrow">Student workspace</p><h1>{isCreate ? "Create your profile" : "Profile details"}</h1><p>{isCreate ? "Add your starting information for eligibility checks." : "Review proposed changes before they update your saved profile."}</p></header>
    {profile.isLoading && <p role="status">Loading profile…</p>}
    {profile.isError && !isCreate && <p role="alert">{error || "Could not load your profile."}</p>}
    {(!profile.isError || isCreate) && <Card>
      <form className="whatif-form" onSubmit={handleSubmit}>
        <Input label="CGPA (0–4)" type="number" min="0" max="4" step="0.01" value={draft.cgpa} onChange={(e) => setDraft({ ...draft, cgpa: e.target.value })} />
        <Input label="Household income (RM/month)" type="number" min="0" step="0.01" value={draft.household_income} onChange={(e) => setDraft({ ...draft, household_income: e.target.value })} />
        <Input label="Intended field of study" value={draft.intended_field} onChange={(e) => setDraft({ ...draft, intended_field: e.target.value })} />
        <label className="eligibility-label" htmlFor="profile-study-level">Study level</label>
        <select id="profile-study-level" className="eligibility-select" value={draft.study_level} onChange={(e) => setDraft({ ...draft, study_level: e.target.value })}><option value="">Not provided</option>{["Secondary", "Pre-University", "Undergraduate", "Postgraduate"].map((level) => <option key={level}>{level}</option>)}</select>
        <Input label="Nationality" value={draft.nationality} onChange={(e) => setDraft({ ...draft, nationality: e.target.value })} />
        <Input label="Citizenship" value={draft.citizenship} onChange={(e) => setDraft({ ...draft, citizenship: e.target.value })} />
        <Input label="State of origin" value={draft.state_of_origin} onChange={(e) => setDraft({ ...draft, state_of_origin: e.target.value })} />
        <label className="eligibility-label" htmlFor="academic-results">Academic results (JSON, 8 KB max)</label>
        <textarea id="academic-results" className="eligibility-select" rows={5} value={draft.academic_results} onChange={(e) => setDraft({ ...draft, academic_results: e.target.value })} />
        <Button disabled={loading} type="submit">{isCreate ? "Create profile" : "Preview changes"}</Button>
      </form>
      {error && <p role="alert">{error}</p>}{message && <p role="status">{message}</p>}
    </Card>}
    {proposal && <Card className="proposal-preview"><p className="eligibility-eyebrow">Profile change proposal</p><h2>Review before saving</h2><p role="timer">{proposalSecondsRemaining === 0 ? "Expired, start again." : `Expires in ${Math.floor(proposalSecondsRemaining / 60)}:${String(proposalSecondsRemaining % 60).padStart(2, "0")}`}</p>{proposal.changes.map((change) => <p key={change.field}><strong>{change.label}:</strong> {change.before ?? "Not provided"} → {change.after ?? "Not provided"}{change.unit ? ` ${change.unit}` : ""}</p>)}<h3>Eligibility impact preview</h3>{proposal.impact.items.map((item) => <p key={item.scholarship_id}>{item.scholarship_title ?? item.scholarship_id}: {VERDICT_LABELS[item.before.overall_result] ?? item.before.overall_result} → {VERDICT_LABELS[item.after.overall_result] ?? item.after.overall_result}</p>)}{proposal.impact.unchanged?.map((item) => <p key={item.scholarship_id}>{item.scholarship_title ?? item.scholarship_id} remains {VERDICT_LABELS[item.overall_result] ?? item.overall_result}.</p>)}<p className="eligibility-muted">Confirm applies this profile change. This does not submit any scholarship application.</p><div className="eligibility-actions"><Button disabled={loading || proposalSecondsRemaining === 0} onClick={() => confirm.mutate(proposal.proposal_id, { onError: showError })}>Confirm change</Button><Button variant="outline" disabled={loading} onClick={() => cancel.mutate(proposal.proposal_id, { onError: showError })}>Cancel</Button></div></Card>}
  </div>;
}
