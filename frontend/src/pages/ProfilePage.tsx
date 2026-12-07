import React, { useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  BookOpen,
  CheckCircle2,
  Edit3,
  Plus,
  RotateCcw,
  Save,
  ShieldCheck,
  Sparkles,
  Trash2,
  User as UserIcon,
  X,
} from "lucide-react";
import { Link } from "react-router-dom";
import { parseProfileApiError, ParsedApiError } from "../api/profiles";
import { ProposalCard } from "../components/ProposalCard";
import { Badge, Button, Card, Input } from "../components/ui";
import { useAuth } from "../features/auth/AuthContext";
import {
  useCancelProfileChange,
  useConfirmProfileChange,
  useCreateProfile,
  useCreateProfileChangeProposal,
  useMyProfile,
} from "../features/profile/hooks";
import { StudyLevel } from "../types";
import type {
  ProfileChangeConfirmResponse,
  ProfileChangeProposalResponse,
  SimulationOverrides,
  StudentProfileCreateRequest,
  StudentProfileRead,
} from "../types/api";

const VALID_LETTER_GRADES = [
  "A+",
  "A",
  "A-",
  "B+",
  "B",
  "B-",
  "C+",
  "C",
  "C-",
  "D+",
  "D",
  "E",
  "G",
  "TH",
  "F",
  "A*",
  "U",
] as const;

const VALID_LETTER_GRADE_SET = new Set<string>(VALID_LETTER_GRADES);

interface ProfileDraft {
  nationality: string;
  citizenship: string;
  state_of_origin: string;
  study_level: string;
  cgpaDraft: string;
  field_of_study: string;
  intended_field: string;
  householdIncomeDraft: string;
  academicResults: [string, string][];
}

function extractAcademicEntries(results: unknown): [string, string][] {
  if (!results || typeof results !== "object") return [];
  const record = results as Record<string, unknown>;
  if (Array.isArray(record.subjects)) {
    return record.subjects.flatMap((subject): [string, string][] => {
      if (!subject || typeof subject !== "object" || Array.isArray(subject)) return [];
      const item = subject as Record<string, unknown>;
      if (typeof item.name !== "string" || item.grade === null || item.grade === undefined) {
        return [];
      }
      const exam = typeof record.exam === "string" ? record.exam : "Exam";
      return [[`${exam}: ${item.name}`, String(item.grade)]];
    });
  }
  const entries: [string, string][] = [];
  for (const [key, val] of Object.entries(record)) {
    if (val && typeof val === "object" && !Array.isArray(val)) {
      for (const [subKey, subVal] of Object.entries(val as Record<string, unknown>)) {
        if (subVal !== null && subVal !== undefined) {
          entries.push([`${key}: ${subKey}`, String(subVal)]);
        }
      }
    } else if (val !== null && val !== undefined) {
      entries.push([key, String(val)]);
    }
  }
  return entries;
}

function buildDraftFromProfile(profile: StudentProfileRead | null): ProfileDraft {
  return {
    nationality: profile?.nationality ?? "",
    citizenship: profile?.citizenship ?? "",
    state_of_origin: profile?.state_of_origin ?? "",
    study_level: profile?.study_level ?? StudyLevel.UNDERGRADUATE,
    cgpaDraft: profile?.cgpa != null ? String(profile.cgpa) : "",
    field_of_study: profile?.field_of_study ?? "",
    intended_field: profile?.intended_field ?? "",
    householdIncomeDraft: profile?.household_income != null ? String(profile.household_income) : "",
    academicResults: extractAcademicEntries(profile?.academic_results),
  };
}

function validateGradeInput(rawGrade: string): string | number | null {
  const trimmed = rawGrade.trim();
  if (!trimmed) return null;
  const upper = trimmed.toUpperCase();
  if (VALID_LETTER_GRADE_SET.has(upper)) {
    return upper;
  }
  if (/^\d+(\.\d+)?$/.test(trimmed)) {
    const num = Number(trimmed);
    if (Number.isFinite(num) && num >= 0 && num <= 100) {
      return num;
    }
  }
  return null;
}

function stableAcademicJson(value: unknown): string {
  if (value === null) return "null";
  if (Array.isArray(value)) return `[${value.map(stableAcademicJson).join(",")}]`;
  if (typeof value === "object") {
    const record = value as Record<string, unknown>;
    return `{${Object.keys(record).sort().map((key) => `${JSON.stringify(key)}:${stableAcademicJson(record[key])}`).join(",")}}`;
  }
  return JSON.stringify(value) ?? "undefined";
}

function academicResultsEqual(a: unknown, b: unknown): boolean {
  return stableAcademicJson(a ?? {}) === stableAcademicJson(b ?? {});
}

export const ProfilePage: React.FC = () => {
  const { user } = useAuth();
  const {
    data: profile,
    isLoading,
    isError,
    error: loadError,
    refetch,
  } = useMyProfile();

  const createProfileMutation = useCreateProfile();
  const createProposalMutation = useCreateProfileChangeProposal();
  const confirmProposalMutation = useConfirmProfileChange();
  const cancelProposalMutation = useCancelProfileChange();

  const [isEditing, setIsEditing] = useState(false);
  const [draft, setDraft] = useState<ProfileDraft>(() => buildDraftFromProfile(null));
  const [newSubject, setNewSubject] = useState("");
  const [newGrade, setNewGrade] = useState("A");
  const [validationError, setValidationError] = useState<string | null>(null);
  const [apiError, setApiError] = useState<ParsedApiError | null>(null);

  const [activeProposal, setActiveProposal] = useState<ProfileChangeProposalResponse | null>(null);
  const [proposalError, setProposalError] = useState<ParsedApiError | null>(null);
  const [lastReassessment, setLastReassessment] = useState<ProfileChangeConfirmResponse | null>(null);
  const [createSuccessMsg, setCreateSuccessMsg] = useState<string | null>(null);

  const isFirstTimeSetup = profile === null;

  useEffect(() => {
    if (!isEditing && profile !== undefined) {
      setDraft(buildDraftFromProfile(profile));
    }
  }, [profile, isEditing]);

  const completion = useMemo(() => {
    if (!profile) {
      return { completed: 0, total: 7, percentage: 0 };
    }
    const checks = [
      Boolean(profile.study_level),
      Boolean(profile.nationality || profile.citizenship),
      Boolean(profile.state_of_origin),
      profile.cgpa !== null && profile.cgpa !== undefined,
      Boolean(profile.field_of_study),
      Boolean(profile.intended_field),
      Boolean(profile.academic_results && Object.keys(profile.academic_results).length > 0),
    ];
    const completed = checks.filter(Boolean).length;
    return {
      completed,
      total: checks.length,
      percentage: Math.round((completed / checks.length) * 100),
    };
  }, [profile]);

  const startEditing = () => {
    setDraft(buildDraftFromProfile(profile ?? null));
    setValidationError(null);
    setApiError(null);
    setProposalError(null);
    setCreateSuccessMsg(null);
    setIsEditing(true);
  };

  const handleCancelEdit = async () => {
    if (activeProposal) {
      try {
        await cancelProposalMutation.mutateAsync(activeProposal.proposal_id);
      } catch {
        // Ignore if already expired/resolved
      }
      setActiveProposal(null);
    }
    setDraft(buildDraftFromProfile(profile ?? null));
    setValidationError(null);
    setApiError(null);
    setProposalError(null);
    setIsEditing(false);
  };

  const handleGradeChange = (index: number, gradeVal: string) => {
    setDraft((prev) => {
      const updated = [...prev.academicResults];
      updated[index] = [updated[index][0], gradeVal];
      return { ...prev, academicResults: updated };
    });
  };

  const handleRemoveSubject = (index: number) => {
    setDraft((prev) => ({
      ...prev,
      academicResults: prev.academicResults.filter((_, i) => i !== index),
    }));
  };

  const handleAddSubject = () => {
    setValidationError(null);
    const trimmed = newSubject.trim();
    if (!trimmed) return;

    const validatedGrade = validateGradeInput(newGrade);
    if (validatedGrade === null) {
      setValidationError(
        `Invalid grade "${newGrade}". Use a valid letter grade (A+, A, A-, B+, etc.) or numeric score (0-100).`
      );
      return;
    }

    setDraft((prev) => {
      const existingIdx = prev.academicResults.findIndex(
        ([subj]) => subj.toLowerCase() === trimmed.toLowerCase()
      );
      const next = [...prev.academicResults];
      if (existingIdx >= 0) {
        next[existingIdx] = [next[existingIdx][0], String(validatedGrade)];
      } else {
        next.push([trimmed, String(validatedGrade)]);
      }
      return { ...prev, academicResults: next };
    });
    setNewSubject("");
  };

  const parseAndValidateDraft = (): {
    cgpa: number | null;
    household_income: number | null;
    academic_results: Record<string, string | number>;
    nationality: string | null;
    citizenship: string | null;
    state_of_origin: string | null;
    study_level: string | null;
    field_of_study: string | null;
    intended_field: string | null;
  } | null => {
    setValidationError(null);

    let parsedCgpa: number | null = null;
    if (draft.cgpaDraft.trim() !== "") {
      const num = Number(draft.cgpaDraft);
      if (!Number.isFinite(num) || num < 0 || num > 4.0) {
        setValidationError("CGPA must be a valid number between 0.00 and 4.00.");
        return null;
      }
      parsedCgpa = Math.round(num * 100) / 100;
    }

    // Rule 5: Empty household income stays null, never coerced to 0
    let parsedIncome: number | null = null;
    if (draft.householdIncomeDraft.trim() !== "") {
      const num = Number(draft.householdIncomeDraft);
      if (!Number.isFinite(num) || num < 0) {
        setValidationError("Household income cannot be negative.");
        return null;
      }
      parsedIncome = Math.round(num * 100) / 100;
    }

    const resultsObj: Record<string, string | number> = {};
    for (const [subj, rawGrade] of draft.academicResults) {
      const validated = validateGradeInput(rawGrade);
      if (validated === null) {
        setValidationError(
          `Invalid grade "${rawGrade}" for subject "${subj}". Must be a recognized letter grade or 0-100.`
        );
        return null;
      }
      resultsObj[subj] = validated;
    }

    const trimmedNationality = draft.nationality.trim() || null;
    const trimmedCitizenship = (draft.citizenship.trim() || trimmedNationality) ?? null;

    return {
      study_level: draft.study_level || null,
      nationality: trimmedNationality,
      citizenship: trimmedCitizenship,
      state_of_origin: draft.state_of_origin.trim() || null,
      cgpa: parsedCgpa,
      field_of_study: draft.field_of_study.trim() || null,
      intended_field: draft.intended_field.trim() || null,
      household_income: parsedIncome,
      academic_results: resultsObj,
    };
  };

  const buildOverridesForProposal = (
    parsed: NonNullable<ReturnType<typeof parseAndValidateDraft>>,
    current: StudentProfileRead
  ): SimulationOverrides => {
    const overrides: SimulationOverrides = {};

    if (parsed.study_level !== (current.study_level ?? null)) {
      overrides.study_level = parsed.study_level;
    }
    if (parsed.nationality !== (current.nationality ?? null)) {
      overrides.nationality = parsed.nationality;
    }
    if (parsed.citizenship !== (current.citizenship ?? null)) {
      overrides.citizenship = parsed.citizenship;
    }
    if (parsed.state_of_origin !== (current.state_of_origin ?? null)) {
      overrides.state_of_origin = parsed.state_of_origin;
    }
    if (parsed.cgpa !== (current.cgpa ?? null)) {
      overrides.cgpa = parsed.cgpa;
    }
    if (parsed.field_of_study !== (current.field_of_study ?? null)) {
      overrides.field_of_study = parsed.field_of_study;
    }
    if (parsed.intended_field !== (current.intended_field ?? null)) {
      overrides.intended_field = parsed.intended_field;
    }
    if (parsed.household_income !== (current.household_income ?? null)) {
      overrides.household_income = parsed.household_income;
    }
    if (!academicResultsEqual(parsed.academic_results, current.academic_results)) {
      overrides.academic_results = parsed.academic_results;
    }

    return overrides;
  };

  const handleCreateInitialProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    setApiError(null);
    setCreateSuccessMsg(null);

    const parsed = parseAndValidateDraft();
    if (!parsed) return;

    const payload: StudentProfileCreateRequest = {
      study_level: parsed.study_level,
      nationality: parsed.nationality,
      citizenship: parsed.citizenship,
      state_of_origin: parsed.state_of_origin,
      cgpa: parsed.cgpa,
      field_of_study: parsed.field_of_study,
      intended_field: parsed.intended_field,
      household_income: parsed.household_income,
      academic_results: parsed.academic_results,
    };

    try {
      await createProfileMutation.mutateAsync(payload);
      setCreateSuccessMsg("Your student profile has been created and saved.");
      setIsEditing(false);
    } catch (err) {
      const parsedErr = parseProfileApiError(err);
      if (parsedErr.status === 409) {
        setApiError({
          status: 409,
          message:
            "A profile already exists for your account. Loaded your saved profile instead.",
        });
        setIsEditing(false);
      } else {
        setApiError(parsedErr);
      }
    }
  };

  const submitProposalFromDraft = async () => {
    if (!profile) return;
    setApiError(null);
    setProposalError(null);
    setLastReassessment(null);

    const parsed = parseAndValidateDraft();
    if (!parsed) return;

    const overrides = buildOverridesForProposal(parsed, profile);
    if (Object.keys(overrides).length === 0) {
      setValidationError("No changes detected compared to your saved profile.");
      return;
    }

    try {
      const proposal = await createProposalMutation.mutateAsync(overrides);
      setActiveProposal(proposal);
    } catch (err) {
      setProposalError(null);
      setApiError(parseProfileApiError(err));
    }
  };

  const handleRequestProposal = async (e: React.FormEvent) => {
    e.preventDefault();
    await submitProposalFromDraft();
  };

  const handleConfirmProposal = async () => {
    if (!activeProposal) return;
    setProposalError(null);
    setApiError(null);
    try {
      const res = await confirmProposalMutation.mutateAsync(activeProposal.proposal_id);
      setActiveProposal(null);
      setIsEditing(false);
      setLastReassessment(res);
    } catch (err) {
      setProposalError(parseProfileApiError(err));
    }
  };

  const handleCancelProposal = async () => {
    if (!activeProposal) return;
    setProposalError(null);
    try {
      await cancelProposalMutation.mutateAsync(activeProposal.proposal_id);
    } catch {
      // Allow dismissing UI even if already expired/cancelled
    }
    setActiveProposal(null);
  };

  if (isLoading) {
    return (
      <div className="auth-loading-state" role="status" aria-live="polite">
        <div className="loading-spinner" />
        <p>Loading your student profile...</p>
      </div>
    );
  }

  if (isError) {
    const parsedErr = parseProfileApiError(loadError);
    return (
      <div className="page-profile">
        <div className="alert-banner danger-banner" role="alert">
          <AlertCircle size={18} />
          <span>Failed to load your student profile: {parsedErr.message}</span>
          <Button type="button" variant="outline" size="sm" onClick={() => refetch()}>
            <RotateCcw size={14} style={{ marginRight: 6 }} /> Retry
          </Button>
        </div>
      </div>
    );
  }

  const showForm = isFirstTimeSetup || isEditing;
  const academicEntries = extractAcademicEntries(profile?.academic_results);

  return (
    <div className="page-profile">
      <div className="page-header-row">
        <div>
          <h2>Student Profile</h2>
          <p className="page-subtitle">
            Manage your academic and demographic profile for deterministic eligibility evaluations.
          </p>
        </div>
        <div className="page-header-actions">
          {!isFirstTimeSetup && !isEditing && (
            <Button type="button" onClick={startEditing}>
              <Edit3 size={15} style={{ marginRight: 6 }} /> Edit Profile
            </Button>
          )}
          {!isFirstTimeSetup && isEditing && (
            <Button type="button" variant="outline" onClick={handleCancelEdit}>
              <X size={15} style={{ marginRight: 6 }} /> Cancel Editing
            </Button>
          )}
        </div>
      </div>

      {/* First-time setup notice */}
      {isFirstTimeSetup && (
        <div className="info-callout">
          <Sparkles size={20} className="info-callout-icon" />
          <div>
            <strong>Create your ScholarPal student profile</strong>
            <p>
              You haven&apos;t set up your student profile yet. Fill in your academic and
              demographic details below to unlock deterministic scholarship eligibility checks.
              Household income is optional and stays unknown if left blank.
            </p>
          </div>
        </div>
      )}

      {/* What-If Workflow Advisory Callout */}
      {!isFirstTimeSetup && (
        <div className="info-callout">
          <Sparkles size={20} className="info-callout-icon" />
          <div>
            <strong>Confirmed Profile Updates vs What-If Simulator:</strong>
            <p>
              Permanent profile changes are previewed and confirmed via a 15-minute change proposal
              so you can see eligibility impacts before saving. To test hypothetical values without
              changing your saved record, use the{" "}
              <Link to="/scholarships" className="signin-register-link">
                What-If Simulator
              </Link>{" "}
              on any scholarship page.
            </p>
          </div>
        </div>
      )}

      {createSuccessMsg && (
        <div className="alert-banner success-banner" role="status">
          <CheckCircle2 size={18} />
          <span>{createSuccessMsg}</span>
        </div>
      )}

      {lastReassessment && (
        <div className="alert-banner success-banner" role="status">
          <CheckCircle2 size={18} />
          <div>
            <strong>Profile updated and reassessed!</strong> Applied{" "}
            {lastReassessment.applied_changes.length} change(s), evaluated{" "}
            {lastReassessment.impact.evaluated_count} scholarship(s) (
            {lastReassessment.impact.changed_count} eligibility outcome(s) changed)
            {lastReassessment.tasks_created > 0
              ? `, and created ${lastReassessment.tasks_created} preparation task(s).`
              : "."}
          </div>
        </div>
      )}

      {validationError && (
        <div className="alert-banner danger-banner" role="alert">
          <AlertCircle size={18} />
          <span>{validationError}</span>
        </div>
      )}

      {apiError && (
        <div className="alert-banner danger-banner" role="alert">
          <AlertCircle size={18} />
          <div style={{ flex: 1 }}>
            <span>{apiError.message}</span>
          </div>
          {apiError.code === "pending_proposal_exists" && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={submitProposalFromDraft}
              disabled={createProposalMutation.isPending}
            >
              Retry Proposal
            </Button>
          )}
        </div>
      )}

      {/* Pending Profile Change Proposal Preview */}
      {activeProposal && (
        <div style={{ marginBottom: "1.5rem" }}>
          <ProposalCard
            proposal={activeProposal}
            onConfirm={handleConfirmProposal}
            onCancel={handleCancelProposal}
            onRegenerate={submitProposalFromDraft}
            isConfirming={confirmProposalMutation.isPending}
            isCancelling={cancelProposalMutation.isPending}
            error={proposalError}
          />
        </div>
      )}

      {/* Profile Overview & Completion Indicator */}
      {!isFirstTimeSetup && profile && (
        <Card className="profile-overview-card" style={{ marginBottom: "1.5rem" }}>
          <div className="profile-overview-top">
            <div className="profile-identity-summary">
              <div className="profile-avatar-circle" aria-hidden="true">
                <UserIcon size={22} />
              </div>
              <div>
                <h3 className="profile-overview-name">{user?.full_name || "Student"}</h3>
                <p className="profile-overview-email">{user?.email}</p>
              </div>
            </div>

            <div className="profile-completion-box">
              <div className="profile-completion-header">
                <span>Profile Completion</span>
                <strong>
                  {completion.completed}/{completion.total} core fields ({completion.percentage}%)
                </strong>
              </div>
              <div className="readiness-track">
                <div
                  className={`readiness-fill ${
                    completion.percentage === 100
                      ? "complete"
                      : completion.percentage >= 50
                        ? "in-progress"
                        : "low"
                  }`}
                  style={{ width: `${completion.percentage}%` }}
                />
              </div>
              <span className="form-help">
                Household income (optional):{" "}
                {profile.household_income != null ? "Provided" : "Not disclosed (Rule 5)"}
              </span>
            </div>
          </div>
        </Card>
      )}

      {/* VIEW MODE */}
      {!showForm && profile ? (
        <div className="profile-form-grid">
          <div className="profile-col-left">
            <Card
              title="Account Identity (Read-Only)"
              subtitle="Managed by your ScholarPal authentication account"
            >
              <div style={{ marginBottom: "0.75rem" }}>
                <Badge variant="neutral">Role: {user?.role || "student"}</Badge>
              </div>
              <div className="profile-readonly-grid">
                <div className="spec-item">
                  <span className="spec-label">Full Name</span>
                  <span className="spec-val">{user?.full_name || "—"}</span>
                </div>
                <div className="spec-item">
                  <span className="spec-label">Email Address</span>
                  <span className="spec-val">{user?.email || "—"}</span>
                </div>
              </div>
            </Card>

            <Card
              title="Personal & Demographic Information"
              subtitle="Used for citizenship and regional eligibility checks"
              style={{ marginTop: "1.5rem" }}
            >
              <div className="profile-readonly-grid">
                <div className="spec-item">
                  <span className="spec-label">Nationality</span>
                  <span className="spec-val">{profile.nationality || "Not specified"}</span>
                </div>
                <div className="spec-item">
                  <span className="spec-label">Citizenship</span>
                  <span className="spec-val">{profile.citizenship || "Not specified"}</span>
                </div>
                <div className="spec-item">
                  <span className="spec-label">State of Origin</span>
                  <span className="spec-val">{profile.state_of_origin || "Not specified"}</span>
                </div>
              </div>
            </Card>

            <Card
              title="Academic Background & Study Interests"
              subtitle="Evaluated against scholarship level, CGPA, and field criteria"
              style={{ marginTop: "1.5rem" }}
            >
              <div className="profile-readonly-grid">
                <div className="spec-item">
                  <span className="spec-label">Study Level</span>
                  <span className="spec-val">{profile.study_level || "Not specified"}</span>
                </div>
                <div className="spec-item">
                  <span className="spec-label">Current CGPA</span>
                  <span className="spec-val">
                    {profile.cgpa != null ? profile.cgpa.toFixed(2) : "Not specified"}
                  </span>
                </div>
                <div className="spec-item">
                  <span className="spec-label">Field of Study</span>
                  <span className="spec-val">{profile.field_of_study || "Not specified"}</span>
                </div>
                <div className="spec-item">
                  <span className="spec-label">Intended Specialisation</span>
                  <span className="spec-val">{profile.intended_field || "Not specified"}</span>
                </div>
              </div>
            </Card>
          </div>

          <div className="profile-col-right">
            <Card
              title="Household Income (Optional)"
              subtitle="Rule 5: Unknown values stay null and are never coerced to zero"
            >
              <div className="spec-item">
                <span className="spec-label">Monthly Gross Household Income</span>
                <span className="spec-val">
                  {profile.household_income != null ? (
                    `RM ${profile.household_income.toLocaleString("en-MY", {
                      minimumFractionDigits: 2,
                      maximumFractionDigits: 2,
                    })}`
                  ) : (
                    <Badge variant="neutral">Not disclosed (Unknown)</Badge>
                  )}
                </span>
              </div>
              <div className="rule-note" style={{ marginTop: "0.75rem" }}>
                <ShieldCheck size={16} />
                <span>
                  Leaving household income blank keeps need-based criteria marked as &ldquo;Needs
                  clarification&rdquo; rather than assuming RM 0.
                </span>
              </div>
            </Card>

            <Card
              title="Academic Results / Subject Grades"
              subtitle="Subject-level examination records"
            >
              <div style={{ marginBottom: "0.75rem" }}>
                <Badge variant="info">
                  <BookOpen size={12} style={{ marginRight: 4 }} />
                  {academicEntries.length} subject(s)
                </Badge>
              </div>
              {academicEntries.length === 0 ? (
                <p className="form-help">No subject grades recorded yet.</p>
              ) : (
                <div className="academic-results-table">
                  <div className="results-header-row results-header-2col">
                    <span>Subject Name</span>
                    <span>Grade Obtained</span>
                  </div>
                  {academicEntries.map(([subj, grade]) => (
                    <div key={subj} className="results-item-row results-item-2col">
                      <span className="subject-name">{subj}</span>
                      <Badge variant="neutral">{grade}</Badge>
                    </div>
                  ))}
                </div>
              )}
            </Card>
          </div>
        </div>
      ) : (
        /* CREATE / EDIT MODE */
        <form
          onSubmit={isFirstTimeSetup ? handleCreateInitialProfile : handleRequestProposal}
          className="profile-form-grid"
        >
          <div className="profile-col-left">
            <Card
              title="Account Identity (Read-Only)"
              subtitle="Linked to your authenticated ScholarPal account"
            >
              <div style={{ marginBottom: "0.75rem" }}>
                <Badge variant="neutral">Role: {user?.role || "student"}</Badge>
              </div>
              <div className="form-group">
                <label htmlFor="profile-full-name" className="form-label">
                  Full Name
                </label>
                <Input id="profile-full-name" value={user?.full_name || ""} disabled readOnly />
              </div>

              <div className="form-group" style={{ marginBottom: 0 }}>
                <label htmlFor="profile-email" className="form-label">
                  Email Address
                </label>
                <Input
                  id="profile-email"
                  type="email"
                  value={user?.email || ""}
                  disabled
                  readOnly
                />
              </div>
            </Card>

            <Card
              title="Personal, Demographic & Academic Background"
              subtitle="Evaluated directly against scholarship criteria"
              style={{ marginTop: "1.5rem" }}
            >
              <div className="form-row-2">
                <div className="form-group">
                  <label htmlFor="profile-nationality" className="form-label">
                    Nationality
                  </label>
                  <select
                    id="profile-nationality"
                    className="form-select"
                    value={draft.nationality}
                    onChange={(e) => {
                      const val = e.target.value;
                      setDraft((prev) => ({
                        ...prev,
                        nationality: val,
                        citizenship: prev.citizenship || val,
                      }));
                    }}
                  >
                    <option value="">Select nationality</option>
                    <option value="Malaysian">Malaysian (MyKad)</option>
                    <option value="Non-Malaysian">International Student</option>
                  </select>
                </div>

                <div className="form-group">
                  <label htmlFor="profile-citizenship" className="form-label">
                    Citizenship
                  </label>
                  <Input
                    id="profile-citizenship"
                    value={draft.citizenship}
                    onChange={(e) =>
                      setDraft((prev) => ({ ...prev, citizenship: e.target.value }))
                    }
                    placeholder="e.g. Malaysian"
                  />
                </div>
              </div>

              <div className="form-group">
                <label htmlFor="profile-state" className="form-label">
                  State of Origin
                </label>
                <Input
                  id="profile-state"
                  value={draft.state_of_origin}
                  onChange={(e) =>
                    setDraft((prev) => ({ ...prev, state_of_origin: e.target.value }))
                  }
                  placeholder="e.g. Penang, Selangor, Sarawak"
                />
              </div>

              <div className="form-row-2">
                <div className="form-group">
                  <label htmlFor="profile-study-level" className="form-label">
                    Current Study Level
                  </label>
                  <select
                    id="profile-study-level"
                    className="form-select"
                    value={draft.study_level}
                    onChange={(e) =>
                      setDraft((prev) => ({ ...prev, study_level: e.target.value }))
                    }
                  >
                    <option value={StudyLevel.UNDERGRADUATE}>
                      Undergraduate (Bachelor&apos;s Degree)
                    </option>
                    <option value={StudyLevel.POSTGRADUATE}>
                      Postgraduate (Master&apos;s / PhD)
                    </option>
                    <option value={StudyLevel.PRE_UNIVERSITY}>
                      Pre-University (Foundation / STPM / A-Levels)
                    </option>
                    <option value={StudyLevel.SECONDARY}>Secondary (SPM / O-Levels)</option>
                  </select>
                </div>

                <div className="form-group">
                  <label htmlFor="profile-cgpa" className="form-label">
                    Current CGPA (Optional)
                  </label>
                  <Input
                    id="profile-cgpa"
                    type="number"
                    step="0.01"
                    min="0.00"
                    max="4.00"
                    value={draft.cgpaDraft}
                    onChange={(e) =>
                      setDraft((prev) => ({ ...prev, cgpaDraft: e.target.value }))
                    }
                    placeholder="e.g. 3.75"
                  />
                  <span className="form-help">Scale 0.00 to 4.00 (leave blank if not applicable)</span>
                </div>
              </div>

              <div className="form-group">
                <label htmlFor="profile-field" className="form-label">
                  Field of Study
                </label>
                <Input
                  id="profile-field"
                  value={draft.field_of_study}
                  onChange={(e) =>
                    setDraft((prev) => ({ ...prev, field_of_study: e.target.value }))
                  }
                  placeholder="e.g. Computer Science, Mechanical Engineering"
                />
              </div>

              <div className="form-group" style={{ marginBottom: 0 }}>
                <label htmlFor="profile-intended-field" className="form-label">
                  Intended Future Field / Specialisation
                </label>
                <Input
                  id="profile-intended-field"
                  value={draft.intended_field}
                  onChange={(e) =>
                    setDraft((prev) => ({ ...prev, intended_field: e.target.value }))
                  }
                  placeholder="e.g. Artificial Intelligence, Renewable Energy"
                />
              </div>
            </Card>
          </div>

          <div className="profile-col-right">
            <Card
              title="Household Income (Optional)"
              subtitle="Rule 5: Unknown values remain null and are never coerced to zero"
            >
              <div className="form-group">
                <label htmlFor="profile-income" className="form-label">
                  Monthly Gross Household Income (MYR)
                </label>
                <Input
                  id="profile-income"
                  type="number"
                  step="any"
                  min="0"
                  value={draft.householdIncomeDraft}
                  onChange={(e) =>
                    setDraft((prev) => ({ ...prev, householdIncomeDraft: e.target.value }))
                  }
                  placeholder="Leave blank if undisclosed"
                />
                <span className="form-help">
                  E.g. 4800. Used solely for need-based thresholds. Clear the field to keep it
                  undisclosed (null).
                </span>
              </div>

              <div className="rule-note">
                <ShieldCheck size={16} />
                <span>
                  <strong>Rule 5 Privacy Guarantee:</strong> Empty values are stored as{" "}
                  <code>null</code> and mark income criteria as &ldquo;Needs clarification&rdquo;
                  rather than RM 0.
                </span>
              </div>
            </Card>

            <Card
              title="Academic Results / Subject Grades"
              subtitle="Detailed examination records for subject-specific eligibility criteria"
            >
              <div className="academic-results-table">
                <div className="results-header-row">
                  <span>Subject Name</span>
                  <span>Grade Obtained</span>
                  <span>Action</span>
                </div>
                {draft.academicResults.length === 0 ? (
                  <p className="form-help" style={{ padding: "0.75rem 0" }}>
                    No subjects added yet.
                  </p>
                ) : (
                  draft.academicResults.map(([subj, grade], idx) => (
                    <div key={`${subj}-${idx}`} className="results-item-row">
                      <span className="subject-name">{subj}</span>
                      <select
                        aria-label={`Grade for ${subj}`}
                        className="grade-select"
                        value={VALID_LETTER_GRADE_SET.has(grade.toUpperCase()) ? grade.toUpperCase() : grade}
                        onChange={(e) => handleGradeChange(idx, e.target.value)}
                      >
                        {!VALID_LETTER_GRADE_SET.has(grade.toUpperCase()) && (
                          <option value={grade}>{grade}</option>
                        )}
                        {VALID_LETTER_GRADES.map((g) => (
                          <option key={g} value={g}>
                            {g}
                          </option>
                        ))}
                      </select>
                      <button
                        type="button"
                        className="btn-icon danger"
                        onClick={() => handleRemoveSubject(idx)}
                        title={`Remove ${subj}`}
                        aria-label={`Remove ${subj}`}
                      >
                        <Trash2 size={14} />
                      </button>
                    </div>
                  ))
                )}
              </div>

              <div className="add-subject-row">
                <Input
                  id="profile-new-subject"
                  placeholder="Add subject (e.g. Additional Mathematics)"
                  aria-label="Add subject name"
                  value={newSubject}
                  onChange={(e) => setNewSubject(e.target.value)}
                  style={{ flex: 1 }}
                />
                <select
                  aria-label="New subject grade"
                  className="grade-select"
                  value={newGrade}
                  onChange={(e) => setNewGrade(e.target.value)}
                >
                  {VALID_LETTER_GRADES.map((g) => (
                    <option key={g} value={g}>
                      {g}
                    </option>
                  ))}
                </select>
                <Button type="button" variant="secondary" size="sm" onClick={handleAddSubject}>
                  <Plus size={14} style={{ marginRight: 4 }} /> Add
                </Button>
              </div>
            </Card>

            <div className="form-submit-row" style={{ gap: "0.75rem" }}>
              {!isFirstTimeSetup && (
                <Button type="button" variant="outline" onClick={handleCancelEdit}>
                  Cancel
                </Button>
              )}
              <Button
                type="submit"
                size="lg"
                disabled={
                  createProfileMutation.isPending || createProposalMutation.isPending
                }
              >
                <Save size={16} style={{ marginRight: 6 }} />
                {isFirstTimeSetup
                  ? createProfileMutation.isPending
                    ? "Creating Profile..."
                    : "Create Student Profile"
                  : createProposalMutation.isPending
                    ? "Generating Proposal..."
                    : "Review Proposed Changes"}
              </Button>
            </div>
          </div>
        </form>
      )}
    </div>
  );
};
