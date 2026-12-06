import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  Camera,
  CheckCircle2,
  Compass,
  Edit3,
  MoreVertical,
  Plus,
  RotateCcw,
  Save,
  Sparkles,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { Link } from "react-router-dom";
import { parseProfileApiError, ParsedApiError } from "../api/profiles";
import { getUserInitials } from "../components/Navbar";
import { ProposalCard } from "../components/ProposalCard";
import { Button } from "../components/ui";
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
import {
  DEFAULT_SUPPLEMENTARY_PROFILE,
  loadSupplementaryProfile,
  saveSupplementaryProfile,
  SupplementaryProfileData,
} from "../utils/profileMedia";
import "../styles/liquid-glass-dashboard.css";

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

const MALAYSIAN_STATES = [
  "",
  "Johor",
  "Kedah",
  "Kelantan",
  "Melaka",
  "Negeri Sembilan",
  "Pahang",
  "Perak",
  "Perlis",
  "Pulau Pinang",
  "Sabah",
  "Sarawak",
  "Selangor",
  "Terengganu",
  "W.P. Kuala Lumpur",
  "W.P. Labuan",
  "W.P. Putrajaya",
];

const STUDY_LEVEL_OPTIONS = [
  StudyLevel.SECONDARY,
  StudyLevel.PRE_UNIVERSITY,
  StudyLevel.UNDERGRADUATE,
  StudyLevel.POSTGRADUATE,
];

const DESTINATION_OPTIONS = [
  "Malaysia Only",
  "Malaysia & Global",
  "United Kingdom & Europe",
  "United States & Canada",
  "Australia, Japan & ASEAN",
];

const BOND_OPTIONS = [
  "Open to Bond & Non-Bond",
  "Bond-Free Preferred",
  "Government / GLC Service Bond OK",
];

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

function extractAcademicEntries(
  results: Record<string, unknown> | null | undefined
): [string, string][] {
  if (!results || typeof results !== "object") return [];
  const entries: [string, string][] = [];
  for (const [key, val] of Object.entries(results)) {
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
    householdIncomeDraft:
      profile?.household_income != null ? String(profile.household_income) : "",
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

function academicResultsEqual(
  a: Record<string, unknown> | null | undefined,
  b: Record<string, unknown> | null | undefined
): boolean {
  const objA = a ?? {};
  const objB = b ?? {};
  const keysA = Object.keys(objA).sort();
  const keysB = Object.keys(objB).sort();
  if (keysA.length !== keysB.length) return false;
  return keysA.every((k, i) => k === keysB[i] && String(objA[k]) === String(objB[k]));
}

function splitFullName(fullName?: string | null): { firstName: string; lastName: string } {
  const cleaned = (fullName || "").trim();
  if (!cleaned) return { firstName: "ScholarPal", lastName: "Student" };
  const parts = cleaned.split(/\s+/);
  if (parts.length === 1) return { firstName: parts[0], lastName: "—" };
  return {
    firstName: parts[0],
    lastName: parts.slice(1).join(" "),
  };
}

function deriveIncomeBracket(income: number | null | undefined): string {
  if (income === null || income === undefined) return "Not disclosed";
  if (income <= 5250) return "B40 (≤ RM 5,250)";
  if (income <= 11819) return "M40 (RM 5,251 – 11,819)";
  return "T20 (≥ RM 11,820)";
}

async function resizeImageToDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("Could not read image file."));
    reader.onload = () => {
      const img = new Image();
      img.onerror = () => reject(new Error("Invalid image format."));
      img.onload = () => {
        const maxDim = 256;
        let { width, height } = img;
        if (width > maxDim || height > maxDim) {
          if (width >= height) {
            height = Math.round((height * maxDim) / width);
            width = maxDim;
          } else {
            width = Math.round((width * maxDim) / height);
            height = maxDim;
          }
        }
        const canvas = document.createElement("canvas");
        canvas.width = width;
        canvas.height = height;
        const ctx = canvas.getContext("2d");
        if (!ctx) {
          resolve(String(reader.result));
          return;
        }
        ctx.drawImage(img, 0, 0, width, height);
        resolve(canvas.toDataURL("image/jpeg", 0.86));
      };
      img.src = String(reader.result);
    };
    reader.readAsDataURL(file);
  });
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
  const [extras, setExtras] = useState<SupplementaryProfileData>(() =>
    loadSupplementaryProfile(user?.id)
  );
  const [extrasDraft, setExtrasDraft] = useState<SupplementaryProfileData>(() =>
    loadSupplementaryProfile(user?.id)
  );

  const [newSubject, setNewSubject] = useState("");
  const [newGrade, setNewGrade] = useState("A");
  const [validationError, setValidationError] = useState<string | null>(null);
  const [apiError, setApiError] = useState<ParsedApiError | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  const [activeProposal, setActiveProposal] =
    useState<ProfileChangeProposalResponse | null>(null);
  const [proposalError, setProposalError] = useState<ParsedApiError | null>(null);
  const [lastReassessment, setLastReassessment] =
    useState<ProfileChangeConfirmResponse | null>(null);

  const [moreMenuOpen, setMoreMenuOpen] = useState(false);
  const moreMenuRef = useRef<HTMLDivElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const isFirstTimeSetup = profile === null;
  const initials = getUserInitials(user?.full_name, user?.email);
  const { firstName, lastName } = splitFullName(user?.full_name);

  useEffect(() => {
    const loaded = loadSupplementaryProfile(user?.id);
    setExtras(loaded);
    setExtrasDraft(loaded);
  }, [user?.id]);

  useEffect(() => {
    if (!isEditing && profile !== undefined) {
      setDraft(buildDraftFromProfile(profile));
    }
  }, [profile, isEditing]);

  useEffect(() => {
    if (!moreMenuOpen) return;
    const onOutside = (e: MouseEvent) => {
      if (moreMenuRef.current && !moreMenuRef.current.contains(e.target as Node)) {
        setMoreMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", onOutside);
    return () => document.removeEventListener("mousedown", onOutside);
  }, [moreMenuOpen]);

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

  const handlePhotoSelect = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (!file.type.startsWith("image/")) {
      setValidationError("Please choose a valid image file (PNG, JPG, or WebP).");
      return;
    }
    try {
      const dataUrl = await resizeImageToDataUrl(file);
      const updated: SupplementaryProfileData = {
        ...(isEditing ? extrasDraft : extras),
        avatarDataUrl: dataUrl,
      };
      setExtras(updated);
      setExtrasDraft(updated);
      saveSupplementaryProfile(user?.id, updated);
      setStatusMsg("Profile picture updated.");
      setValidationError(null);
    } catch {
      setValidationError("Could not process the selected image. Please try another photo.");
    }
  };

  const handleResetPhotoAndOptional = () => {
    const cleared: SupplementaryProfileData = {
      ...DEFAULT_SUPPLEMENTARY_PROFILE,
    };
    setExtras(cleared);
    setExtrasDraft(cleared);
    saveSupplementaryProfile(user?.id, cleared);
    setMoreMenuOpen(false);
    setStatusMsg("Removed custom photo and reset optional contact notes.");
  };

  const startEditing = () => {
    setDraft(buildDraftFromProfile(profile ?? null));
    setExtrasDraft(extras);
    setValidationError(null);
    setApiError(null);
    setProposalError(null);
    setStatusMsg(null);
    setMoreMenuOpen(false);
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
    setExtrasDraft(extras);
    setValidationError(null);
    setApiError(null);
    setProposalError(null);
    setIsEditing(false);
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

  const parseAndValidateDraft = () => {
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
    const trimmedCitizenship =
      (draft.citizenship.trim() || trimmedNationality) ?? null;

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

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setApiError(null);
    setProposalError(null);
    setStatusMsg(null);
    setLastReassessment(null);

    const parsed = parseAndValidateDraft();
    if (!parsed) return;

    // Persist supplementary scholarship fields & avatar locally right away
    setExtras(extrasDraft);
    saveSupplementaryProfile(user?.id, extrasDraft);

    if (isFirstTimeSetup) {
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
        setStatusMsg("Your scholarship student profile has been created and saved.");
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
      return;
    }

    if (!profile) return;

    const overrides = buildOverridesForProposal(parsed, profile);
    if (Object.keys(overrides).length === 0) {
      setStatusMsg("Saved your scholarship contact & preference details.");
      setIsEditing(false);
      return;
    }

    try {
      const proposal = await createProposalMutation.mutateAsync(overrides);
      setActiveProposal(proposal);
    } catch (err) {
      setApiError(parseProfileApiError(err));
    }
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
      setStatusMsg("Eligibility profile updates confirmed and saved.");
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
      <div className="lg-about-wrapper">
        <div className="lg-about-banner is-error" role="alert">
          <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
            <AlertCircle size={18} />
            Failed to load your student profile: {parsedErr.message}
          </span>
          <Button type="button" variant="outline" size="sm" onClick={() => void refetch()}>
            <RotateCcw size={14} style={{ marginRight: 6 }} /> Retry
          </Button>
        </div>
      </div>
    );
  }

  const showEditMode = isFirstTimeSetup || isEditing;
  const activeAvatar = (showEditMode ? extrasDraft.avatarDataUrl : extras.avatarDataUrl) ?? null;
  const academicEntries = extractAcademicEntries(profile?.academic_results);
  const hasCustomDataToReset = Boolean(
    extras.avatarDataUrl ||
      extras.phone ||
      extras.secondaryEmail ||
      extras.dateOfBirth ||
      extras.institution ||
      extras.graduationYear ||
      extras.leadershipSummary ||
      extras.portfolioUrl
  );

  const isBusy =
    createProfileMutation.isPending ||
    createProposalMutation.isPending ||
    confirmProposalMutation.isPending;

  return (
    <form className="lg-about-wrapper" onSubmit={handleSave}>
      {/* Hidden file input for profile picture upload */}
      <input
        ref={fileInputRef}
        type="file"
        accept="image/*"
        onChange={handlePhotoSelect}
        style={{ display: "none" }}
        aria-label="Upload profile picture"
      />

      {/* Top Row: "About Me" + More Options ⋮ Menu */}
      <div className="lg-about-topbar">
        <h1 className="lg-about-heading">About Me</h1>

        <div className="lg-about-more-wrap" ref={moreMenuRef}>
          <button
            type="button"
            className="lg-about-more-btn"
            onClick={() => setMoreMenuOpen((prev) => !prev)}
            aria-label="Profile options"
            aria-expanded={moreMenuOpen}
            aria-haspopup="menu"
          >
            <MoreVertical size={17} aria-hidden="true" />
          </button>

          {moreMenuOpen && (
            <div className="lg-dropdown-glass" role="menu">
              {!showEditMode && (
                <button
                  type="button"
                  className="lg-menu-item"
                  role="menuitem"
                  onClick={startEditing}
                >
                  <Edit3 size={15} aria-hidden="true" />
                  <span>Edit Profile</span>
                </button>
              )}
              <button
                type="button"
                className="lg-menu-item"
                role="menuitem"
                onClick={() => {
                  setMoreMenuOpen(false);
                  fileInputRef.current?.click();
                }}
              >
                <Upload size={15} aria-hidden="true" />
                <span>Upload Photo</span>
              </button>
              <Link
                to="/scholarships"
                className="lg-menu-item"
                role="menuitem"
                onClick={() => setMoreMenuOpen(false)}
              >
                <Compass size={15} aria-hidden="true" />
                <span>What-If Eligibility Simulator</span>
              </Link>
              {hasCustomDataToReset && (
                <button
                  type="button"
                  className="lg-menu-item lg-menu-item-danger"
                  role="menuitem"
                  onClick={handleResetPhotoAndOptional}
                >
                  <Trash2 size={15} aria-hidden="true" />
                  <span>Reset Photo &amp; Extras</span>
                </button>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Banners & Proposal Confirmation */}
      {isFirstTimeSetup && (
        <div className="lg-about-banner">
          <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
            <Sparkles size={17} aria-hidden="true" />
            <span>
              <strong>Set up your scholarship profile:</strong> Fill in your academic and
              eligibility details below. Household income is optional (Rule 5) and stays
              undisclosed if left blank.
            </span>
          </span>
        </div>
      )}

      {statusMsg && (
        <div className="lg-about-banner" role="status">
          <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
            <CheckCircle2 size={17} aria-hidden="true" />
            <span>{statusMsg}</span>
          </span>
        </div>
      )}

      {(validationError || apiError) && (
        <div className="lg-about-banner is-error" role="alert">
          <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
            <AlertCircle size={17} aria-hidden="true" />
            <span>{validationError || apiError?.message}</span>
          </span>
        </div>
      )}

      {lastReassessment && (
        <div className="lg-about-banner" role="status">
          <span>
            <strong>Eligibility reassessed:</strong> Evaluated{" "}
            {lastReassessment.impact.evaluated_count} scholarship(s);{" "}
            {lastReassessment.impact.changed_count} match outcome(s) updated.
          </span>
          <Link to="/scholarships" className="lg-see-all">
            View Scholarships
          </Link>
        </div>
      )}

      {activeProposal && (
        <ProposalCard
          proposal={activeProposal}
          onConfirm={handleConfirmProposal}
          onCancel={handleCancelProposal}
          onRegenerate={async () => {
            if (!profile) return;
            const parsed = parseAndValidateDraft();
            if (!parsed) return;
            const overrides = buildOverridesForProposal(parsed, profile);
            const next = await createProposalMutation.mutateAsync(overrides);
            setActiveProposal(next);
          }}
          isConfirming={confirmProposalMutation.isPending}
          isCancelling={cancelProposalMutation.isPending}
          error={proposalError}
        />
      )}

      {/* Two Side-by-Side Liquid Glass Cards (Exact Reference Split) */}
      <div className="lg-about-split">
        {/* LEFT CARD: Avatar + Personal & Academic Background */}
        <section className="lg-about-card" aria-label="Personal and academic profile">
          <div className="lg-about-identity">
            <div className="lg-about-avatar-box">
              <div className="lg-about-avatar-circle">
                {activeAvatar ? (
                  <img src={activeAvatar} alt={user?.full_name || "Profile avatar"} />
                ) : (
                  <span>{initials}</span>
                )}
              </div>

              <button
                type="button"
                className="lg-about-camera-btn"
                onClick={() => fileInputRef.current?.click()}
                aria-label="Change profile picture"
                title="Upload profile picture"
              >
                <Camera size={14} aria-hidden="true" />
              </button>
            </div>

            <div className="lg-about-identity-meta">
              <h2 className="lg-about-user-name">
                {user?.full_name || "ScholarPal Student"}
              </h2>
              <div className="lg-about-user-sub">
                <span>{profile?.study_level || "Scholarship Applicant"}</span>
                {!isFirstTimeSetup && (
                  <span className="lg-about-readiness-pill">
                    {completion.percentage}% Complete
                  </span>
                )}
              </div>
            </div>
          </div>

          <div className="lg-about-fields-grid">
            <div className="lg-about-field">
              <span className="lg-about-label">First Name</span>
              <span className="lg-about-value">{firstName}</span>
            </div>

            <div className="lg-about-field">
              <span className="lg-about-label">Last Name</span>
              <span className="lg-about-value">{lastName}</span>
            </div>

            <div className="lg-about-field">
              <label className="lg-about-label" htmlFor="sp-nationality">
                Nationality
              </label>
              {showEditMode ? (
                <input
                  id="sp-nationality"
                  className="lg-about-input"
                  value={draft.nationality}
                  onChange={(e) =>
                    setDraft((p) => ({ ...p, nationality: e.target.value }))
                  }
                  placeholder="e.g. Malaysian"
                />
              ) : (
                <span className={`lg-about-value ${!profile?.nationality ? "is-muted" : ""}`}>
                  {profile?.nationality || "Not set"}
                </span>
              )}
            </div>

            <div className="lg-about-field">
              <label className="lg-about-label" htmlFor="sp-citizenship">
                Citizenship
              </label>
              {showEditMode ? (
                <input
                  id="sp-citizenship"
                  className="lg-about-input"
                  value={draft.citizenship}
                  onChange={(e) =>
                    setDraft((p) => ({ ...p, citizenship: e.target.value }))
                  }
                  placeholder="e.g. Malaysian Citizen"
                />
              ) : (
                <span className={`lg-about-value ${!profile?.citizenship ? "is-muted" : ""}`}>
                  {profile?.citizenship || profile?.nationality || "Not set"}
                </span>
              )}
            </div>

            <div className="lg-about-field">
              <label className="lg-about-label" htmlFor="sp-state">
                State of Origin
              </label>
              {showEditMode ? (
                <select
                  id="sp-state"
                  className="lg-about-select"
                  value={draft.state_of_origin}
                  onChange={(e) =>
                    setDraft((p) => ({ ...p, state_of_origin: e.target.value }))
                  }
                >
                  {MALAYSIAN_STATES.map((st) => (
                    <option key={st || "empty"} value={st}>
                      {st || "Select state..."}
                    </option>
                  ))}
                </select>
              ) : (
                <span className={`lg-about-value ${!profile?.state_of_origin ? "is-muted" : ""}`}>
                  {profile?.state_of_origin || "Not set"}
                </span>
              )}
            </div>

            <div className="lg-about-field">
              <label className="lg-about-label" htmlFor="sp-dob">
                Date of Birth
              </label>
              {showEditMode ? (
                <input
                  id="sp-dob"
                  type="date"
                  className="lg-about-input"
                  value={extrasDraft.dateOfBirth}
                  onChange={(e) =>
                    setExtrasDraft((p) => ({ ...p, dateOfBirth: e.target.value }))
                  }
                />
              ) : (
                <span className={`lg-about-value ${!extras.dateOfBirth ? "is-muted" : ""}`}>
                  {extras.dateOfBirth || "Not set"}
                </span>
              )}
            </div>

            <div className="lg-about-field">
              <label className="lg-about-label" htmlFor="sp-study-level">
                Study Level
              </label>
              {showEditMode ? (
                <select
                  id="sp-study-level"
                  className="lg-about-select"
                  value={draft.study_level}
                  onChange={(e) =>
                    setDraft((p) => ({ ...p, study_level: e.target.value }))
                  }
                >
                  {STUDY_LEVEL_OPTIONS.map((lvl) => (
                    <option key={lvl} value={lvl}>
                      {lvl}
                    </option>
                  ))}
                </select>
              ) : (
                <span className="lg-about-value">
                  {profile?.study_level || StudyLevel.UNDERGRADUATE}
                </span>
              )}
            </div>

            <div className="lg-about-field">
              <label className="lg-about-label" htmlFor="sp-cgpa">
                Current CGPA (4.00)
              </label>
              {showEditMode ? (
                <input
                  id="sp-cgpa"
                  type="number"
                  step="0.01"
                  min="0"
                  max="4"
                  className="lg-about-input"
                  value={draft.cgpaDraft}
                  onChange={(e) =>
                    setDraft((p) => ({ ...p, cgpaDraft: e.target.value }))
                  }
                  placeholder="e.g. 3.85"
                />
              ) : (
                <span className={`lg-about-value ${profile?.cgpa == null ? "is-muted" : ""}`}>
                  {profile?.cgpa != null ? profile.cgpa.toFixed(2) : "Not set"}
                </span>
              )}
            </div>

            <div className="lg-about-field">
              <label className="lg-about-label" htmlFor="sp-field">
                Current Field of Study
              </label>
              {showEditMode ? (
                <input
                  id="sp-field"
                  className="lg-about-input"
                  value={draft.field_of_study}
                  onChange={(e) =>
                    setDraft((p) => ({ ...p, field_of_study: e.target.value }))
                  }
                  placeholder="e.g. Computer Science"
                />
              ) : (
                <span className={`lg-about-value ${!profile?.field_of_study ? "is-muted" : ""}`}>
                  {profile?.field_of_study || "Not set"}
                </span>
              )}
            </div>

            <div className="lg-about-field">
              <label className="lg-about-label" htmlFor="sp-intended-field">
                Target Scholarship Major
              </label>
              {showEditMode ? (
                <input
                  id="sp-intended-field"
                  className="lg-about-input"
                  value={draft.intended_field}
                  onChange={(e) =>
                    setDraft((p) => ({ ...p, intended_field: e.target.value }))
                  }
                  placeholder="e.g. Software Engineering / AI"
                />
              ) : (
                <span className={`lg-about-value ${!profile?.intended_field ? "is-muted" : ""}`}>
                  {profile?.intended_field || "Not set"}
                </span>
              )}
            </div>

            <div className="lg-about-field">
              <label className="lg-about-label" htmlFor="sp-institution">
                Current Institution
              </label>
              {showEditMode ? (
                <input
                  id="sp-institution"
                  className="lg-about-input"
                  value={extrasDraft.institution}
                  onChange={(e) =>
                    setExtrasDraft((p) => ({ ...p, institution: e.target.value }))
                  }
                  placeholder="e.g. Universiti Sains Malaysia"
                />
              ) : (
                <span className={`lg-about-value ${!extras.institution ? "is-muted" : ""}`}>
                  {extras.institution || "Not set"}
                </span>
              )}
            </div>

            <div className="lg-about-field">
              <label className="lg-about-label" htmlFor="sp-grad-year">
                Expected Graduation
              </label>
              {showEditMode ? (
                <input
                  id="sp-grad-year"
                  className="lg-about-input"
                  value={extrasDraft.graduationYear}
                  onChange={(e) =>
                    setExtrasDraft((p) => ({ ...p, graduationYear: e.target.value }))
                  }
                  placeholder="e.g. 2027"
                />
              ) : (
                <span className={`lg-about-value ${!extras.graduationYear ? "is-muted" : ""}`}>
                  {extras.graduationYear || "Not set"}
                </span>
              )}
            </div>
          </div>
        </section>

        {/* RIGHT CARD: Contact, Financial & Scholarship Readiness */}
        <section
          className="lg-about-card"
          aria-label="Contact and scholarship eligibility criteria"
        >
          <div className="lg-about-right-header">
            <h2 className="lg-about-card-title">Contact &amp; Scholarship Criteria</h2>
            <p className="lg-about-card-sub">
              Contact details, financial tier &amp; exam qualifications
            </p>
          </div>

          <div className="lg-about-fields-grid">
            <div className="lg-about-field">
              <span className="lg-about-label">Primary Email</span>
              <span className="lg-about-value">{user?.email || "—"}</span>
            </div>

            <div className="lg-about-field">
              <label className="lg-about-label" htmlFor="sp-sec-email">
                Secondary Email
              </label>
              {showEditMode ? (
                <input
                  id="sp-sec-email"
                  type="email"
                  className="lg-about-input"
                  value={extrasDraft.secondaryEmail}
                  onChange={(e) =>
                    setExtrasDraft((p) => ({ ...p, secondaryEmail: e.target.value }))
                  }
                  placeholder="Optional backup email"
                />
              ) : (
                <span className={`lg-about-value ${!extras.secondaryEmail ? "is-muted" : ""}`}>
                  {extras.secondaryEmail || "Not set"}
                </span>
              )}
            </div>

            <div className="lg-about-field">
              <label className="lg-about-label" htmlFor="sp-phone">
                Mobile Phone
              </label>
              {showEditMode ? (
                <input
                  id="sp-phone"
                  type="tel"
                  className="lg-about-input"
                  value={extrasDraft.phone}
                  onChange={(e) =>
                    setExtrasDraft((p) => ({ ...p, phone: e.target.value }))
                  }
                  placeholder="e.g. +60 12-345 6789"
                />
              ) : (
                <span className={`lg-about-value ${!extras.phone ? "is-muted" : ""}`}>
                  {extras.phone || "Not set"}
                </span>
              )}
            </div>

            <div className="lg-about-field">
              <label className="lg-about-label" htmlFor="sp-portfolio">
                Portfolio / LinkedIn
              </label>
              {showEditMode ? (
                <input
                  id="sp-portfolio"
                  className="lg-about-input"
                  value={extrasDraft.portfolioUrl}
                  onChange={(e) =>
                    setExtrasDraft((p) => ({ ...p, portfolioUrl: e.target.value }))
                  }
                  placeholder="e.g. linkedin.com/in/scholar"
                />
              ) : (
                <span className={`lg-about-value ${!extras.portfolioUrl ? "is-muted" : ""}`}>
                  {extras.portfolioUrl || "Not set"}
                </span>
              )}
            </div>

            <div className="lg-about-field">
              <label className="lg-about-label" htmlFor="sp-income">
                Household Income (RM / mo)
              </label>
              {showEditMode ? (
                <input
                  id="sp-income"
                  type="number"
                  min="0"
                  step="50"
                  className="lg-about-input"
                  value={draft.householdIncomeDraft}
                  onChange={(e) =>
                    setDraft((p) => ({ ...p, householdIncomeDraft: e.target.value }))
                  }
                  placeholder="Optional (leave blank if undisclosed)"
                />
              ) : (
                <span
                  className={`lg-about-value ${
                    profile?.household_income == null ? "is-muted" : ""
                  }`}
                >
                  {profile?.household_income != null
                    ? `RM ${profile.household_income.toLocaleString()}`
                    : "Not disclosed"}
                </span>
              )}
            </div>

            <div className="lg-about-field">
              <span className="lg-about-label">Income Classification</span>
              <span
                className={`lg-about-value ${
                  profile?.household_income == null ? "is-muted" : ""
                }`}
              >
                {deriveIncomeBracket(
                  showEditMode
                    ? draft.householdIncomeDraft.trim() === ""
                      ? null
                      : Number(draft.householdIncomeDraft)
                    : profile?.household_income
                )}
              </span>
            </div>

            <div className="lg-about-field">
              <label className="lg-about-label" htmlFor="sp-destination">
                Preferred Study Destination
              </label>
              {showEditMode ? (
                <select
                  id="sp-destination"
                  className="lg-about-select"
                  value={extrasDraft.preferredDestination}
                  onChange={(e) =>
                    setExtrasDraft((p) => ({
                      ...p,
                      preferredDestination: e.target.value,
                    }))
                  }
                >
                  {DESTINATION_OPTIONS.map((opt) => (
                    <option key={opt} value={opt}>
                      {opt}
                    </option>
                  ))}
                </select>
              ) : (
                <span className="lg-about-value">{extras.preferredDestination}</span>
              )}
            </div>

            <div className="lg-about-field">
              <label className="lg-about-label" htmlFor="sp-bond">
                Service Bond Preference
              </label>
              {showEditMode ? (
                <select
                  id="sp-bond"
                  className="lg-about-select"
                  value={extrasDraft.bondPreference}
                  onChange={(e) =>
                    setExtrasDraft((p) => ({ ...p, bondPreference: e.target.value }))
                  }
                >
                  {BOND_OPTIONS.map((opt) => (
                    <option key={opt} value={opt}>
                      {opt}
                    </option>
                  ))}
                </select>
              ) : (
                <span className="lg-about-value">{extras.bondPreference}</span>
              )}
            </div>

            <div className="lg-about-field is-full">
              <label className="lg-about-label" htmlFor="sp-leadership">
                Co-Curricular &amp; Leadership Highlights
              </label>
              {showEditMode ? (
                <input
                  id="sp-leadership"
                  className="lg-about-input"
                  value={extrasDraft.leadershipSummary}
                  onChange={(e) =>
                    setExtrasDraft((p) => ({
                      ...p,
                      leadershipSummary: e.target.value,
                    }))
                  }
                  placeholder="e.g. Society President, Dean's List, National Hackathon Finalist"
                />
              ) : (
                <span
                  className={`lg-about-value ${
                    !extras.leadershipSummary ? "is-muted" : ""
                  }`}
                >
                  {extras.leadershipSummary || "No leadership highlights added yet"}
                </span>
              )}
            </div>
          </div>

          {/* Subject & Exam Results (SPM / STPM / A-Level / MUET) */}
          <div className="lg-about-grades-block">
            <span className="lg-about-label">
              Exam &amp; Subject Grades (SPM / STPM / A-Level / MUET)
            </span>

            {showEditMode ? (
              <>
                <div className="lg-grade-pills">
                  {draft.academicResults.map(([subj, grade], idx) => (
                    <span key={subj} className="lg-grade-pill">
                      <span>{subj}</span>
                      <strong>{grade}</strong>
                      <button
                        type="button"
                        className="lg-grade-remove-btn"
                        onClick={() => handleRemoveSubject(idx)}
                        aria-label={`Remove ${subj}`}
                      >
                        <X size={13} aria-hidden="true" />
                      </button>
                    </span>
                  ))}
                  {draft.academicResults.length === 0 && (
                    <span className="lg-about-value is-muted" style={{ fontSize: "0.82rem" }}>
                      Add key subjects (e.g. Mathematics, English) for subject-specific eligibility rules.
                    </span>
                  )}
                </div>

                <div className="lg-grade-add-row">
                  <input
                    className="lg-about-input"
                    value={newSubject}
                    onChange={(e) => setNewSubject(e.target.value)}
                    placeholder="Subject (e.g. SPM Mathematics)"
                    onKeyDown={(e) => {
                      if (e.key === "Enter") {
                        e.preventDefault();
                        handleAddSubject();
                      }
                    }}
                  />
                  <input
                    className="lg-about-input"
                    value={newGrade}
                    onChange={(e) => setNewGrade(e.target.value)}
                    placeholder="A+ / 92"
                    aria-label="Grade or score"
                  />
                  <button
                    type="button"
                    className="lg-btn-secondary-glass"
                    style={{ height: 38, minWidth: 84, padding: "0 0.85rem" }}
                    onClick={handleAddSubject}
                  >
                    <Plus size={15} aria-hidden="true" />
                    <span>Add</span>
                  </button>
                </div>
              </>
            ) : academicEntries.length > 0 ? (
              <div className="lg-grade-pills">
                {academicEntries.map(([subj, grade]) => (
                  <span key={subj} className="lg-grade-pill">
                    <span>{subj}</span>
                    <strong>{grade}</strong>
                  </span>
                ))}
              </div>
            ) : (
              <span className="lg-about-value is-muted" style={{ fontSize: "0.86rem" }}>
                No subject grades recorded yet
              </span>
            )}
          </div>
        </section>
      </div>

      {/* Bottom-Right Action Row (Exact Match to Reference Remove + Edit Layout) */}
      <div className="lg-about-actions">
        {showEditMode ? (
          <>
            {!isFirstTimeSetup && (
              <button
                type="button"
                className="lg-btn-secondary-glass"
                onClick={() => void handleCancelEdit()}
                disabled={isBusy}
              >
                <X size={15} aria-hidden="true" />
                <span>Cancel</span>
              </button>
            )}
            <button
              type="submit"
              className="lg-btn-primary-gold"
              disabled={isBusy}
            >
              <Save size={15} aria-hidden="true" />
              <span>{isFirstTimeSetup ? "Create Profile" : "Save"}</span>
            </button>
          </>
        ) : (
          <>
            <button
              type="button"
              className="lg-btn-secondary-glass"
              onClick={handleResetPhotoAndOptional}
              disabled={!hasCustomDataToReset}
              title={
                hasCustomDataToReset
                  ? "Remove custom photo and optional extras"
                  : "No custom photo or extras to remove"
              }
            >
              <span>Remove</span>
            </button>
            <button
              type="button"
              className="lg-btn-primary-gold"
              onClick={startEditing}
            >
              <span>Edit</span>
            </button>
          </>
        )}
      </div>
    </form>
  );
};
