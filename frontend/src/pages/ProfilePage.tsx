import React, { useEffect, useRef, useState } from "react";
import {
  Accessibility,
  AlertCircle,
  Award,
  Camera,
  CheckCircle2,
  Edit3,
  FileUp,
  GraduationCap,
  KeyRound,
  Plus,
  RotateCcw,
  Save,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { Link } from "react-router-dom";
import { parseProfileApiError, ParsedApiError } from "../api/profiles";
import { ChangePasswordModal } from "../components/ChangePasswordModal";
import { EmailNotificationPreferencesCard } from "../components/EmailNotificationPreferencesCard";
import { LinkedAccountsCard } from "../components/LinkedAccountsCard";
import { PhotoCropModal } from "../components/PhotoCropModal";
import { getUserInitials } from "../components/Navbar";
import { ProposalCard } from "../components/ProposalCard";
import { Button, ModalPortal } from "../components/ui";
import { useAuth } from "../features/auth/AuthContext";
import {
  useCancelProfileChange,
  useConfirmProfileChange,
  useCreateProfile,
  useCreateProfileChangeProposal,
  useDeleteMyProfile,
  useMyProfile,
  useUpdateSupplementaryProfile,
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
  extractSpmACountFromAcademicResults,
  extractSpmACountFromQualifications,
  extractSpmBreakdownFromAcademicResults,
  formatSpmBreakdownDisplay,
  isExplicitSpmClear,
  parseSpmACountInput,
} from "../utils/scholarshipCoverage";
import {
  AcademicQualificationItem,
  clearUnsyncedAvatar,
  clearUnsyncedSupplementaryProfile,
  DEFAULT_SUPPLEMENTARY_PROFILE,
  DISABILITY_SEVERITY_OPTIONS,
  DISABILITY_STATUS_OPTIONS,
  DISABILITY_TYPE_OPTIONS,
  DisabilityStatus,
  EXAM_TYPE_OPTIONS_BY_LEVEL,
  hasNonDefaultSupplementaryData,
  hasUnsyncedSupplementaryProfile,
  LeadershipHighlightItem,
  loadSupplementaryProfile,
  loadUnsyncedAvatar,
  loadUnsyncedSupplementaryProfile,
  normalizeSupplementaryProfile,
  QUALIFICATION_LEVELS,
  QualificationLevel,
  QualificationStatus,
  saveSupplementaryProfile,
  saveUnsyncedAvatar,
  saveUnsyncedSupplementaryProfile,
  SupplementaryProfileData,
} from "../utils/profileMedia";
import type { ResumeFieldKey } from "../utils/resumeParser";
import {
  ResumeImportModal,
  ResumeImportSelection,
} from "../components/ResumeImportModal";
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

const STATE_OPTIONS_BY_COUNTRY: Record<string, string[]> = {
  Malaysian: MALAYSIAN_STATES,
  Singaporean: [
    "",
    "Central Region",
    "East Region",
    "North Region",
    "North-East Region",
    "West Region",
  ],
  Indonesian: [
    "",
    "DKI Jakarta",
    "Jawa Barat",
    "Jawa Tengah",
    "Jawa Timur",
    "DI Yogyakarta",
    "Bali",
    "Sumatera Utara",
    "Other Province",
  ],
  Bruneian: ["", "Brunei-Muara", "Belait", "Tutong", "Temburong"],
  British: ["", "England", "Scotland", "Wales", "Northern Ireland"],
  Australian: [
    "",
    "New South Wales",
    "Victoria",
    "Queensland",
    "Western Australia",
    "South Australia",
    "ACT / Tasmania / NT",
  ],
  American: [
    "",
    "California",
    "New York",
    "Texas",
    "Massachusetts",
    "Illinois",
    "Other US State",
  ],
};

function getStateOptionsForSelection(nationality: string, citizenship: string): string[] {
  if (
    nationality === "Malaysian" ||
    citizenship === "Malaysian Citizen" ||
    citizenship === "Malaysian Permanent Resident"
  ) {
    return STATE_OPTIONS_BY_COUNTRY.Malaysian;
  }
  if (nationality && STATE_OPTIONS_BY_COUNTRY[nationality]) {
    return STATE_OPTIONS_BY_COUNTRY[nationality];
  }
  if (citizenship === "Singaporean Citizen") {
    return STATE_OPTIONS_BY_COUNTRY.Singaporean;
  }
  return [];
}

const PHONE_COUNTRY_CODES = [
  { code: "+60", label: "🇲🇾 +60" },
  { code: "+65", label: "🇸🇬 +65" },
  { code: "+62", label: "🇮🇩 +62" },
  { code: "+673", label: "🇧🇳 +673" },
  { code: "+86", label: "🇨🇳 +86" },
  { code: "+91", label: "🇮🇳 +91" },
  { code: "+880", label: "🇧🇩 +880" },
  { code: "+92", label: "🇵🇰 +92" },
  { code: "+44", label: "🇬🇧 +44" },
  { code: "+61", label: "🇦🇺 +61" },
  { code: "+1", label: "🇺🇸 +1" },
];

function formatPhoneDigits(countryCode: string, raw: string): string {
  const digits = raw.replace(/\D/g, "").slice(0, 11);
  if (!digits) return "";
  if (countryCode === "+60") {
    if (digits.length <= 2) return digits;
    if (digits.length <= 5) return `${digits.slice(0, 2)}-${digits.slice(2)}`;
    return `${digits.slice(0, 2)}-${digits.slice(2, 5)} ${digits.slice(5)}`;
  }
  if (countryCode === "+65" || countryCode === "+673") {
    if (digits.length <= 4) return digits;
    return `${digits.slice(0, 4)} ${digits.slice(4)}`;
  }
  if (countryCode === "+1") {
    if (digits.length <= 3) return digits;
    if (digits.length <= 6) return `${digits.slice(0, 3)}-${digits.slice(3)}`;
    return `${digits.slice(0, 3)}-${digits.slice(3, 6)}-${digits.slice(6)}`;
  }
  if (digits.length <= 4) return digits;
  return `${digits.slice(0, 4)} ${digits.slice(4)}`;
}

const HOUSEHOLD_INCOME_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "Not disclosed (Optional)" },
  { value: "2500", label: "2,500 & below" },
  { value: "4850", label: "2,501 – 4,850 (B40)" },
  { value: "5250", label: "4,851 – 5,250 (B40)" },
  { value: "8000", label: "5,251 – 8,000 (M40)" },
  { value: "11819", label: "8,001 – 11,819 (M40)" },
  { value: "15000", label: "11,820 – 15,000 (T20)" },
  { value: "20000", label: "15,001 & above (T20)" },
];

function FieldRequirementTag({
  required,
  show,
}: {
  required: boolean;
  show: boolean;
}) {
  if (!show || !required) return null;
  return (
    <span className="lg-req-asterisk" title="Required" aria-label="Required">
      *
    </span>
  );
}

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

const ENROLLMENT_STATUS_OPTIONS = [
  "Currently Enrolled",
  "Going to Enroll",
  "Not Applicable",
];

const QUALIFICATION_STATUS_OPTIONS: QualificationStatus[] = [
  "Ongoing",
  "Completed",
  "Planned",
];

const NATIONALITY_OPTIONS = [
  "",
  "Malaysian",
  "Singaporean",
  "Indonesian",
  "Bruneian",
  "Chinese",
  "Indian",
  "Bangladeshi",
  "Pakistani",
  "British",
  "Australian",
  "American",
  "Other",
];

const CITIZENSHIP_OPTIONS = [
  "",
  "Malaysian Citizen",
  "Malaysian Permanent Resident",
  "International Student",
  "Singaporean Citizen",
  "Other",
];

function withCurrentOption(options: string[], current: string): string[] {
  const trimmed = current.trim();
  if (!trimmed || options.includes(trimmed)) return options;
  return [...options, trimmed];
}

function renderFormattedInline(line: string): React.ReactNode[] {
  const tokens = line.split(/(\*\*[^*]+\*\*|\*[^*]+\*|_[^_]+_)/g);
  return tokens.map((tok, i) => {
    if (tok.startsWith("**") && tok.endsWith("**") && tok.length > 4) {
      return <strong key={i}>{tok.slice(2, -2)}</strong>;
    }
    if (tok.startsWith("*") && tok.endsWith("*") && tok.length > 2) {
      return <em key={i}>{tok.slice(1, -1)}</em>;
    }
    if (tok.startsWith("_") && tok.endsWith("_") && tok.length > 2) {
      return <u key={i}>{tok.slice(1, -1)}</u>;
    }
    return <React.Fragment key={i}>{tok}</React.Fragment>;
  });
}

function renderFormattedText(raw: string): React.ReactNode {
  const lines = raw
    .split("\n")
    .map((l) => l.trimEnd())
    .filter((l) => l.trim() !== "");
  if (lines.length === 0) return null;
  return (
    <div className="lg-formatted-text">
      {lines.map((line, idx) => {
        const isBullet = line.trimStart().startsWith("• ") || line.trimStart().startsWith("- ");
        const cleanLine = isBullet ? line.trimStart().slice(2) : line;
        return (
          <div key={idx} className={isBullet ? "lg-formatted-bullet" : undefined}>
            {renderFormattedInline(cleanLine)}
          </div>
        );
      })}
    </div>
  );
}

interface ProfileDraft {
  firstName: string;
  lastName: string;
  primaryEmail: string;
  confirmNewEmail: string;
  emailChangePassword: string;
  nationality: string;
  citizenship: string;
  state_of_origin: string;
  study_level: string;
  cgpaDraft: string;
  spmACountDraft: string;
  spmAPlusDraft: string;
  spmASolidDraft: string;
  spmAMinusDraft: string;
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
    if (key === "spm_a_count" || key === "spm_a_count_cleared" || key === "spm_grade_breakdown") {
      continue;
    }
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

function splitFullName(fullName?: string | null): { firstName: string; lastName: string } {
  const cleaned = (fullName || "").trim();
  if (!cleaned) return { firstName: "ScholarPal", lastName: "Student" };
  const parts = cleaned.split(/\s+/);
  if (parts.length === 1) return { firstName: parts[0], lastName: "" };
  return {
    firstName: parts[0],
    lastName: parts.slice(1).join(" "),
  };
}

function buildDraftFromProfile(
  profile: StudentProfileRead | null,
  effectiveName: string,
  effectiveEmail: string
): ProfileDraft {
  const { firstName, lastName } = splitFullName(effectiveName);
  const rawResults = profile?.academic_results as Record<string, unknown> | null | undefined;
  const spmCount = extractSpmACountFromAcademicResults(rawResults);
  const spmBreakdown = extractSpmBreakdownFromAcademicResults(rawResults);
  return {
    firstName,
    lastName,
    primaryEmail: effectiveEmail,
    confirmNewEmail: effectiveEmail,
    emailChangePassword: "",
    nationality: profile?.nationality ?? "",
    citizenship: profile?.citizenship ?? "",
    state_of_origin: profile?.state_of_origin ?? "",
    study_level: profile?.study_level ?? StudyLevel.UNDERGRADUATE,
    cgpaDraft: profile?.cgpa != null ? String(profile.cgpa) : "",
    spmACountDraft: !spmBreakdown && spmCount != null ? String(spmCount) : "",
    spmAPlusDraft: spmBreakdown ? String(spmBreakdown.a_plus) : "",
    spmASolidDraft: spmBreakdown ? String(spmBreakdown.a) : "",
    spmAMinusDraft: spmBreakdown ? String(spmBreakdown.a_minus) : "",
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

function deriveIncomeBracket(income: number | null | undefined): string {
  if (income === null || income === undefined) return "Not disclosed";
  if (income <= 5250) return "B40 (≤ RM 5,250)";
  if (income <= 11819) return "M40 (RM 5,251 – 11,819)";
  return "T20 (≥ RM 11,820)";
}

async function readFileAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("Could not read image file."));
    reader.onload = () => resolve(String(reader.result));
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
  const deleteProfileMutation = useDeleteMyProfile();
  const updateSupplementaryMutation = useUpdateSupplementaryProfile();
  const migratedUserRef = useRef<string | null>(null);

  const [pendingExtrasForProposal, setPendingExtrasForProposal] =
    useState<SupplementaryProfileData | null>(null);
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);
  const [changePasswordOpen, setChangePasswordOpen] = useState(false);

  useEffect(() => {
    if (!confirmDeleteOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !deleteProfileMutation.isPending) {
        setConfirmDeleteOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [confirmDeleteOpen, deleteProfileMutation.isPending]);

  const [extras, setExtras] = useState<SupplementaryProfileData>(() =>
    loadSupplementaryProfile(user?.id)
  );
  const [extrasDraft, setExtrasDraft] = useState<SupplementaryProfileData>(() =>
    loadSupplementaryProfile(user?.id)
  );

  const effectiveFullName =
    extras.displayNameOverride.trim() || user?.full_name || "ScholarPal Student";
  const effectiveEmail = user?.email || "";

  const [isEditing, setIsEditing] = useState(false);
  const [draft, setDraft] = useState<ProfileDraft>(() =>
    buildDraftFromProfile(null, effectiveFullName, effectiveEmail)
  );

  const [selectedQualificationLevel, setSelectedQualificationLevel] =
    useState<QualificationLevel>("Degree");

  const [qualSubjectInputs, setQualSubjectInputs] = useState<
    Record<string, { subject: string; grade: string }>
  >({});
  const [validationError, setValidationError] = useState<string | null>(null);
  const [apiError, setApiError] = useState<ParsedApiError | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  const [activeProposal, setActiveProposal] =
    useState<ProfileChangeProposalResponse | null>(null);
  const [proposalError, setProposalError] = useState<ParsedApiError | null>(null);
  const [lastReassessment, setLastReassessment] =
    useState<ProfileChangeConfirmResponse | null>(null);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [importOpen, setImportOpen] = useState(false);

  const [cropSrc, setCropSrc] = useState<string | null>(null);
  const [hasUnsyncedExtras, setHasUnsyncedExtras] = useState<boolean>(() =>
    hasUnsyncedSupplementaryProfile(user?.id)
  );
  const [inMemoryPendingExtras, setInMemoryPendingExtras] =
    useState<SupplementaryProfileData | null>(null);
  const [pendingUnsyncedAvatar, setPendingUnsyncedAvatar] = useState<string | null>(() =>
    loadUnsyncedAvatar(user?.id)
  );
  const [storageFallbackWarning, setStorageFallbackWarning] = useState<boolean>(false);

  const isFirstTimeSetup = profile === null;
  const initials = getUserInitials(effectiveFullName, effectiveEmail);
  const { firstName, lastName } = splitFullName(effectiveFullName);

  useEffect(() => {
    const unsynced = loadUnsyncedSupplementaryProfile(user?.id);
    const pendingAvatar = loadUnsyncedAvatar(user?.id);
    const baseLoaded = unsynced ?? loadSupplementaryProfile(user?.id);
    const loaded = pendingAvatar ? { ...baseLoaded, avatarDataUrl: pendingAvatar } : baseLoaded;
    setHasUnsyncedExtras(Boolean(unsynced));
    setInMemoryPendingExtras(null);
    setPendingUnsyncedAvatar(pendingAvatar);
    setStorageFallbackWarning(false);
    setExtras(loaded);
    setExtrasDraft(loaded);
  }, [user?.id]);

  // Hydrate supplementary profile data from PostgreSQL and auto-migrate existing browser data once
  useEffect(() => {
    if (!profile || !user?.id || profile.user_id !== user.id) return;

    const unsynced = loadUnsyncedSupplementaryProfile(user.id) ?? inMemoryPendingExtras;
    const pendingAvatar = loadUnsyncedAvatar(user.id) ?? pendingUnsyncedAvatar;
    if (unsynced) {
      const merged = pendingAvatar ? { ...unsynced, avatarDataUrl: pendingAvatar } : unsynced;
      setHasUnsyncedExtras(true);
      setExtras(merged);
      if (!isEditing) {
        setExtrasDraft(merged);
      }
      return;
    }

    const rawServer = profile.supplementary_data;
    const hasServerData =
      Boolean(rawServer) &&
      typeof rawServer === "object" &&
      Object.keys(rawServer as Record<string, unknown>).length > 0;

    if (hasServerData) {
      const normalized = normalizeSupplementaryProfile(rawServer);
      const displayExtras = pendingAvatar
        ? { ...normalized, avatarDataUrl: pendingAvatar }
        : normalized;
      setExtras(displayExtras);
      if (!isEditing) {
        setExtrasDraft(displayExtras);
      }
      saveSupplementaryProfile(user.id, normalized);
      return;
    }

    const migrationKey = `${user.id}:${profile.id}`;
    if (migratedUserRef.current === migrationKey) return;
    migratedUserRef.current = migrationKey;

    const localData = loadSupplementaryProfile(user.id);
    if (hasNonDefaultSupplementaryData(localData)) {
      updateSupplementaryMutation.mutate({
        supplementary_data: localData as unknown as Record<string, unknown>,
        expected_user_id: user.id,
        expected_profile_id: profile.id,
        expected_supplementary_hash: profile.supplementary_hash ?? undefined,
      });
    }
  }, [profile, user?.id, isEditing, inMemoryPendingExtras, pendingUnsyncedAvatar]);

  useEffect(() => {
    if (!isEditing && profile !== undefined) {
      if (profile && user?.id && profile.user_id !== user.id) return;
      setDraft(buildDraftFromProfile(profile, effectiveFullName, effectiveEmail));
    }
  }, [profile, user?.id, isEditing, effectiveFullName, effectiveEmail]);

  const handlePhotoSelect = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (!file.type.startsWith("image/")) {
      setValidationError("Please choose a valid image file (PNG, JPG, or WebP).");
      return;
    }
    try {
      const dataUrl = await readFileAsDataUrl(file);
      setCropSrc(dataUrl);
      setValidationError(null);
    } catch {
      setValidationError("Could not process the selected image. Please try another photo.");
    }
  };

  const handleApplyCroppedPhoto = async (croppedUrl: string) => {
    setCropSrc(null);
    setApiError(null);

    // During initial profile setup, retain the photo locally until the profile is created via POST
    if (isFirstTimeSetup || !profile) {
      const nextLocal: SupplementaryProfileData = {
        ...extrasDraft,
        avatarDataUrl: croppedUrl,
      };
      setExtrasDraft(nextLocal);
      setExtras((prev) => ({ ...prev, avatarDataUrl: croppedUrl }));
      saveSupplementaryProfile(user?.id, { ...extras, avatarDataUrl: croppedUrl });
      setStatusMsg("Photo ready. Save your profile below to persist it to your account.");
      return;
    }

    // For existing profiles, persist ONLY the photo via merge=true so unsaved draft fields are not uploaded
    const nextSavedExtras: SupplementaryProfileData = {
      ...extras,
      avatarDataUrl: croppedUrl,
    };
    setExtras(nextSavedExtras);
    setExtrasDraft((prev) => ({ ...prev, avatarDataUrl: croppedUrl }));

    try {
      await updateSupplementaryMutation.mutateAsync({
        supplementary_data: { avatarDataUrl: croppedUrl },
        merge: true,
        expected_user_id: user?.id,
        expected_profile_id: profile.id,
        expected_supplementary_hash: profile.supplementary_hash ?? undefined,
      });
      // Clear only photo-only retry state; preserve any unrelated pending full-profile snapshot
      clearUnsyncedAvatar(user?.id);
      setPendingUnsyncedAvatar(null);
      const existingUnsynced =
        loadUnsyncedSupplementaryProfile(user?.id) ?? inMemoryPendingExtras;
      if (existingUnsynced) {
        const updatedUnsynced = { ...existingUnsynced, avatarDataUrl: croppedUrl };
        const stored = saveUnsyncedSupplementaryProfile(user?.id, updatedUnsynced);
        setInMemoryPendingExtras(stored ? null : updatedUnsynced);
        setHasUnsyncedExtras(true);
        setStorageFallbackWarning(!stored);
      } else {
        setStorageFallbackWarning(false);
        saveSupplementaryProfile(user?.id, nextSavedExtras);
      }
      setStatusMsg("Profile picture cropped and saved to your account.");
    } catch (err) {
      // Track failed photo upload separately so Retry Sync sends a photo-only merge patch
      const storedAvatar = saveUnsyncedAvatar(user?.id, croppedUrl);
      setPendingUnsyncedAvatar(croppedUrl);
      setStorageFallbackWarning(!storedAvatar);
      setApiError(parseProfileApiError(err));
    }
  };

  const handleRetrySyncSupplementary = async () => {
    if (!profile || !user?.id) return;
    const unsyncedFull = loadUnsyncedSupplementaryProfile(user.id) ?? inMemoryPendingExtras;
    const unsyncedPhoto = loadUnsyncedAvatar(user.id) ?? pendingUnsyncedAvatar;
    if (!unsyncedFull && !unsyncedPhoto) {
      setHasUnsyncedExtras(false);
      setPendingUnsyncedAvatar(null);
      setStorageFallbackWarning(false);
      return;
    }
    setApiError(null);
    try {
      if (unsyncedFull) {
        const payloadToSync: SupplementaryProfileData = unsyncedPhoto
          ? { ...unsyncedFull, avatarDataUrl: unsyncedPhoto }
          : unsyncedFull;
        await updateSupplementaryMutation.mutateAsync({
          supplementary_data: payloadToSync as unknown as Record<string, unknown>,
          expected_user_id: user.id,
          expected_profile_id: profile.id,
          expected_supplementary_hash: profile.supplementary_hash ?? undefined,
        });
        clearUnsyncedSupplementaryProfile(user.id);
        clearUnsyncedAvatar(user.id);
        saveSupplementaryProfile(user.id, payloadToSync);
        setHasUnsyncedExtras(false);
        setInMemoryPendingExtras(null);
        setPendingUnsyncedAvatar(null);
        setStorageFallbackWarning(false);
        setExtras(payloadToSync);
        setExtrasDraft(payloadToSync);
        setStatusMsg("Unsynchronized profile details have now been saved to your account.");
      } else if (unsyncedPhoto) {
        // Photo-only retry: use merge=true so edits from other devices are preserved
        const updatedProfile = await updateSupplementaryMutation.mutateAsync({
          supplementary_data: { avatarDataUrl: unsyncedPhoto },
          merge: true,
          expected_user_id: user.id,
          expected_profile_id: profile.id,
          expected_supplementary_hash: profile.supplementary_hash ?? undefined,
        });
        clearUnsyncedAvatar(user.id);
        setPendingUnsyncedAvatar(null);
        setStorageFallbackWarning(false);
        const normalized = normalizeSupplementaryProfile(updatedProfile.supplementary_data);
        saveSupplementaryProfile(user.id, normalized);
        setExtras(normalized);
        if (!isEditing) {
          setExtrasDraft(normalized);
        }
        setStatusMsg("Profile picture has now been saved to your account.");
      }
    } catch (err) {
      setApiError(parseProfileApiError(err));
    }
  };

  const currentImportValues: Partial<Record<ResumeFieldKey, string>> = {
    firstName: firstName,
    lastName: lastName,
    email: effectiveEmail,
    secondaryEmail: extras.secondaryEmail,
    phoneCountryCode: extras.phone ? extras.phoneCountryCode : "",
    phone: extras.phone.replace(/\D/g, ""),
    dateOfBirth: extras.dateOfBirth,
    portfolioUrl: extras.portfolioUrl,
    nationality: profile?.nationality ?? "",
    citizenship: profile?.citizenship ?? "",
    stateOfOrigin: profile?.state_of_origin ?? "",
    residentialAddress: extras.residentialAddress,
    studyLevel: profile?.study_level ?? "",
    enrollmentStatus: extras.enrollmentStatus,
    fieldOfStudy: profile?.field_of_study ?? "",
    intendedField: profile?.intended_field ?? "",
    institution: extras.institution,
    cgpa: profile?.cgpa != null ? profile.cgpa.toFixed(2) : "",
    graduationYear: extras.graduationYear,
  };

  const handleApplyImport = (selection: ResumeImportSelection) => {
    const f = selection.fields;
    const validStudyLevels = STUDY_LEVEL_OPTIONS as string[];

    setDraft((prev) => ({
      ...prev,
      firstName: f.firstName ?? prev.firstName,
      lastName: f.lastName ?? prev.lastName,
      primaryEmail: f.email ?? prev.primaryEmail,
      confirmNewEmail: f.email ?? prev.confirmNewEmail,
      nationality: f.nationality ?? prev.nationality,
      citizenship: f.citizenship ?? prev.citizenship,
      state_of_origin: f.stateOfOrigin ?? prev.state_of_origin,
      study_level:
        f.studyLevel && validStudyLevels.includes(f.studyLevel)
          ? f.studyLevel
          : prev.study_level,
      cgpaDraft: f.cgpa ?? prev.cgpaDraft,
      field_of_study: f.fieldOfStudy ?? prev.field_of_study,
      intended_field: f.intendedField ?? prev.intended_field,
    }));

    setExtrasDraft((prev) => {
      const base = isEditing || isFirstTimeSetup ? prev : extras;
      const code = f.phoneCountryCode ?? base.phoneCountryCode;

      const qualifications = [...base.academicQualifications];
      for (const incoming of selection.qualifications) {
        const idx = qualifications.findIndex(
          (q) =>
            q.level === incoming.level &&
            (q.institution.trim().toLowerCase() === incoming.institution.trim().toLowerCase() ||
              !q.institution.trim() ||
              !incoming.institution.trim())
        );
        if (idx >= 0) {
          const existing = qualifications[idx];
          qualifications[idx] = {
            ...incoming,
            id: existing.id,
            subjects: incoming.subjects.length > 0 ? incoming.subjects : existing.subjects,
          };
        } else {
          qualifications.push(incoming);
        }
      }

      const knownTitles = new Set(base.leadershipItems.map((l) => l.title.trim().toLowerCase()));
      const leadershipItems = [
        ...base.leadershipItems,
        ...selection.leadership.filter((l) => !knownTitles.has(l.title.trim().toLowerCase())),
      ];

      return {
        ...base,
        secondaryEmail: f.secondaryEmail ?? base.secondaryEmail,
        phoneCountryCode: code,
        phone: f.phone ? formatPhoneDigits(code, f.phone) : base.phone,
        dateOfBirth: f.dateOfBirth ?? base.dateOfBirth,
        portfolioUrl: f.portfolioUrl ?? base.portfolioUrl,
        residentialAddress: f.residentialAddress ?? base.residentialAddress,
        institution: f.institution ?? base.institution,
        graduationYear: f.graduationYear ?? base.graduationYear,
        enrollmentStatus:
          f.enrollmentStatus && ENROLLMENT_STATUS_OPTIONS.includes(f.enrollmentStatus)
            ? f.enrollmentStatus
            : base.enrollmentStatus,
        academicQualifications: qualifications,
        leadershipItems,
      };
    });

    const appliedCount =
      Object.keys(f).length + selection.qualifications.length + selection.leadership.length;
    setImportOpen(false);
    setValidationError(null);
    setApiError(null);
    setIsEditing(true);
    setStatusMsg(
      `Imported ${appliedCount} item(s) from your document. Review the details below, then click Save.`
    );
  };

  const startEditing = () => {
    setDraft(buildDraftFromProfile(profile ?? null, effectiveFullName, effectiveEmail));
    setExtrasDraft(extras);
    setValidationError(null);
    setApiError(null);
    setProposalError(null);
    setStatusMsg(null);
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
    setDraft(buildDraftFromProfile(profile ?? null, effectiveFullName, effectiveEmail));
    setExtrasDraft(extras);
    setValidationError(null);
    setApiError(null);
    setProposalError(null);
    setIsEditing(false);
  };

  const handleAddLeadershipHighlight = () => {
    const item: LeadershipHighlightItem = {
      id: `lead-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
      title: "",
      organization: "",
      period: "",
      formattedDetails: "",
    };
    setExtrasDraft((prev) => ({
      ...prev,
      leadershipItems: [...prev.leadershipItems, item],
    }));
  };

  const handleApplyTextFormat = (
    id: string,
    formatType: "bold" | "italic" | "underline" | "bullet"
  ) => {
    const textarea = document.getElementById(`lead-details-${id}`) as HTMLTextAreaElement | null;
    const currentItem = extrasDraft.leadershipItems.find((i) => i.id === id);
    if (!currentItem) return;

    const text = currentItem.formattedDetails || "";
    const start = textarea ? textarea.selectionStart : text.length;
    const end = textarea ? textarea.selectionEnd : text.length;
    const selected = text.slice(start, end);

    let nextText = text;
    if (formatType === "bold") {
      const inner = selected || "bold text";
      nextText = `${text.slice(0, start)}**${inner}**${text.slice(end)}`;
    } else if (formatType === "italic") {
      const inner = selected || "italic text";
      nextText = `${text.slice(0, start)}*${inner}*${text.slice(end)}`;
    } else if (formatType === "underline") {
      const inner = selected || "underlined text";
      nextText = `${text.slice(0, start)}_${inner}_${text.slice(end)}`;
    } else if (formatType === "bullet") {
      const prefix = start > 0 && text[start - 1] !== "\n" ? "\n• " : "• ";
      nextText = `${text.slice(0, start)}${prefix}${selected}${text.slice(end)}`;
    }

    handleUpdateLeadershipItem(id, "formattedDetails", nextText);
  };

  const handleUpdateLeadershipItem = (
    id: string,
    field: keyof LeadershipHighlightItem,
    val: string
  ) => {
    setExtrasDraft((prev) => ({
      ...prev,
      leadershipItems: prev.leadershipItems.map((item) =>
        item.id === id ? { ...item, [field]: val } : item
      ),
    }));
  };

  const handleRemoveLeadershipItem = (id: string) => {
    setExtrasDraft((prev) => ({
      ...prev,
      leadershipItems: prev.leadershipItems.filter((item) => item.id !== id),
    }));
  };

  const handleAddQualificationSection = (level: QualificationLevel) => {
    const item: AcademicQualificationItem = {
      id: `qual-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
      level,
      examType: "",
      examTypeCustom: "",
      status: level === "Degree" ? "Ongoing" : "Completed",
      institution: "",
      program: "",
      gradeOrCgpa: "",
      period: "",
      subjects: [],
    };
    setExtrasDraft((prev) => ({
      ...prev,
      academicQualifications: [...prev.academicQualifications, item],
    }));
  };

  const handleAddSubjectToQual = (qualId: string) => {
    setValidationError(null);
    const current = qualSubjectInputs[qualId] ?? { subject: "", grade: "A" };
    const trimmed = current.subject.trim();
    if (!trimmed) return;

    const validatedGrade = validateGradeInput(current.grade || "A");
    if (validatedGrade === null) {
      setValidationError(
        `Invalid grade "${current.grade}". Use a valid letter grade (A+, A, A-, B+, etc.) or numeric score (0-100).`
      );
      return;
    }

    setExtrasDraft((prev) => ({
      ...prev,
      academicQualifications: prev.academicQualifications.map((q) => {
        if (q.id !== qualId) return q;
        const existingIdx = q.subjects.findIndex(
          (s) => s.subject.toLowerCase() === trimmed.toLowerCase()
        );
        const nextSubjects = [...q.subjects];
        if (existingIdx >= 0) {
          nextSubjects[existingIdx] = {
            subject: nextSubjects[existingIdx].subject,
            grade: String(validatedGrade),
          };
        } else {
          nextSubjects.push({ subject: trimmed, grade: String(validatedGrade) });
        }
        return { ...q, subjects: nextSubjects };
      }),
    }));

    setQualSubjectInputs((prev) => ({
      ...prev,
      [qualId]: { subject: "", grade: "A" },
    }));
  };

  const handleRemoveSubjectFromQual = (qualId: string, subjectName: string) => {
    setExtrasDraft((prev) => ({
      ...prev,
      academicQualifications: prev.academicQualifications.map((q) =>
        q.id === qualId
          ? { ...q, subjects: q.subjects.filter((s) => s.subject !== subjectName) }
          : q
      ),
    }));
  };

  const handleUpdateQualification = (
    id: string,
    field: keyof AcademicQualificationItem,
    val: string
  ) => {
    setExtrasDraft((prev) => ({
      ...prev,
      academicQualifications: prev.academicQualifications.map((q) =>
        q.id === id ? { ...q, [field]: val } : q
      ),
    }));
  };

  const handleRemoveQualification = (id: string) => {
    setExtrasDraft((prev) => ({
      ...prev,
      academicQualifications: prev.academicQualifications.filter((q) => q.id !== id),
    }));
  };

  const isMalaysianContext =
    draft.nationality === "Malaysian" ||
    draft.citizenship === "Malaysian Citizen" ||
    draft.citizenship === "Malaysian Permanent Resident";

  const isEnrolledOrEnrolling =
    extrasDraft.enrollmentStatus === "Currently Enrolled" ||
    extrasDraft.enrollmentStatus === "Going to Enroll";

  const isPreTertiaryLevel =
    draft.study_level === StudyLevel.SECONDARY ||
    draft.study_level === StudyLevel.PRE_UNIVERSITY;

  const savedAcademicResults = profile?.academic_results as Record<string, unknown> | null | undefined;
  const savedSpmACount = extractSpmACountFromAcademicResults(savedAcademicResults);
  const savedSpmBreakdown = extractSpmBreakdownFromAcademicResults(savedAcademicResults);
  const savedSpmDisplay = formatSpmBreakdownDisplay(savedSpmBreakdown, savedSpmACount);

  const activeStateOptions = getStateOptionsForSelection(
    draft.nationality,
    draft.citizenship
  );

  const parseAndValidateDraft = () => {
    setValidationError(null);

    if (!draft.firstName.trim()) {
      setValidationError("First Name cannot be empty.");
      return null;
    }

    let parsedCgpa: number | null = null;
    if (draft.cgpaDraft.trim() !== "") {
      const num = Number(draft.cgpaDraft);
      if (!Number.isFinite(num) || num < 0 || num > 4.0) {
        setValidationError("CGPA must be a valid number between 0.00 and 4.00.");
        return null;
      }
      parsedCgpa = Math.round(num * 100) / 100;
    }

    const hasBreakdownInput =
      draft.spmAPlusDraft.trim() !== "" ||
      draft.spmASolidDraft.trim() !== "" ||
      draft.spmAMinusDraft.trim() !== "";
    let parsedSpmBreakdown: { a_plus: number; a: number; a_minus: number } | null = null;
    let parsedSpmACount: number | null = null;
    if (hasBreakdownInput) {
      const aPlusParsed = parseSpmACountInput(draft.spmAPlusDraft);
      const aSolidParsed = parseSpmACountInput(draft.spmASolidDraft);
      const aMinusParsed = parseSpmACountInput(draft.spmAMinusDraft);
      const tierError = aPlusParsed.error || aSolidParsed.error || aMinusParsed.error;
      if (tierError) {
        setValidationError(tierError);
        return null;
      }
      const a_plus = aPlusParsed.value ?? 0;
      const a = aSolidParsed.value ?? 0;
      const a_minus = aMinusParsed.value ?? 0;
      const total = a_plus + a + a_minus;
      if (total > 20) {
        setValidationError("Total SPM A grades (A+, A, A-) cannot exceed 20.");
        return null;
      }
      parsedSpmBreakdown = { a_plus, a, a_minus };
      parsedSpmACount = total;
    } else {
      const spmParsed = parseSpmACountInput(draft.spmACountDraft);
      if (spmParsed.error) {
        setValidationError(spmParsed.error);
        return null;
      }
      parsedSpmACount = spmParsed.value;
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

    const resultsObj: Record<string, unknown> = {};
    const hadExplicitSpmClear = isExplicitSpmClear(
      profile?.academic_results as Record<string, unknown> | null | undefined
    );
    const prevQualSpmCount = extractSpmACountFromQualifications(extras.academicQualifications);
    const nextQualSpmCount = extractSpmACountFromQualifications(extrasDraft.academicQualifications);
    const qualSpmChanged = prevQualSpmCount !== nextQualSpmCount;

    if (parsedSpmBreakdown !== null) {
      resultsObj.spm_grade_breakdown = parsedSpmBreakdown;
    }
    if (parsedSpmACount !== null) {
      resultsObj.spm_a_count = parsedSpmACount;
    } else if (qualSpmChanged) {
      // Eligibility-relevant SPM edit via academicQualifications routes through proposal confirmation.
      if (nextQualSpmCount !== null) {
        resultsObj.spm_a_count = nextQualSpmCount;
      } else {
        resultsObj.spm_a_count = null;
        resultsObj.spm_a_count_cleared = true;
      }
    } else if (hadExplicitSpmClear) {
      // Preserve prior deliberate clear marker across unrelated profile-form saves.
      resultsObj.spm_a_count = null;
      resultsObj.spm_a_count_cleared = true;
    }
    for (const [subj, rawGrade] of draft.academicResults) {
      const validated = validateGradeInput(rawGrade);
      if (validated !== null) {
        resultsObj[subj] = validated;
      }
    }
    for (const q of extrasDraft.academicQualifications) {
      for (const s of q.subjects) {
        const validated = validateGradeInput(s.grade);
        if (validated !== null) {
          resultsObj[`${q.level}: ${s.subject}`] = validated;
        }
      }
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

    const combinedName = [draft.firstName.trim(), draft.lastName.trim()]
      .filter(Boolean)
      .join(" ");

    const nextExtras: SupplementaryProfileData = {
      ...extrasDraft,
      displayNameOverride: combinedName,
      emailOverride: "",
    };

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
        supplementary_data: nextExtras as unknown as Record<string, unknown>,
      };

      try {
        await createProfileMutation.mutateAsync(payload);
        clearUnsyncedSupplementaryProfile(user?.id);
        clearUnsyncedAvatar(user?.id);
        setHasUnsyncedExtras(false);
        setInMemoryPendingExtras(null);
        setPendingUnsyncedAvatar(null);
        setStorageFallbackWarning(false);
        setExtras(nextExtras);
        setExtrasDraft(nextExtras);
        saveSupplementaryProfile(user?.id, nextExtras);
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
      try {
        await updateSupplementaryMutation.mutateAsync({
          supplementary_data: nextExtras as unknown as Record<string, unknown>,
          expected_user_id: user?.id,
          expected_profile_id: profile.id,
          expected_supplementary_hash: profile.supplementary_hash ?? undefined,
        });
        clearUnsyncedSupplementaryProfile(user?.id);
        clearUnsyncedAvatar(user?.id);
        setHasUnsyncedExtras(false);
        setInMemoryPendingExtras(null);
        setPendingUnsyncedAvatar(null);
        setStorageFallbackWarning(false);
        setExtras(nextExtras);
        setExtrasDraft(nextExtras);
        saveSupplementaryProfile(user?.id, nextExtras);
        setStatusMsg(
          "Saved your profile, disability details, leadership highlights, and academic qualifications."
        );
        setIsEditing(false);
      } catch (err) {
        setApiError(parseProfileApiError(err));
      }
      return;
    }

    try {
      const proposal = await createProposalMutation.mutateAsync(overrides);
      setPendingExtrasForProposal(nextExtras);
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
      let supplementaryWarning = false;
      if (pendingExtrasForProposal) {
        const latestStored = loadSupplementaryProfile(user?.id);
        const mergedExtras: SupplementaryProfileData = {
          ...pendingExtrasForProposal,
          avatarDataUrl:
            pendingExtrasForProposal.avatarDataUrl === extras.avatarDataUrl
              ? latestStored.avatarDataUrl
              : pendingExtrasForProposal.avatarDataUrl,
        };
        try {
          await updateSupplementaryMutation.mutateAsync({
            supplementary_data: mergedExtras as unknown as Record<string, unknown>,
            expected_user_id: user?.id,
            expected_profile_id: profile?.id,
            expected_supplementary_hash: profile?.supplementary_hash ?? undefined,
          });
          clearUnsyncedSupplementaryProfile(user?.id);
          clearUnsyncedAvatar(user?.id);
          setHasUnsyncedExtras(false);
          setInMemoryPendingExtras(null);
          setPendingUnsyncedAvatar(null);
          setStorageFallbackWarning(false);
          saveSupplementaryProfile(user?.id, mergedExtras);
          setExtras(mergedExtras);
          setExtrasDraft(mergedExtras);
          setPendingExtrasForProposal(null);
        } catch {
          const stored = saveUnsyncedSupplementaryProfile(user?.id, mergedExtras);
          setInMemoryPendingExtras(stored ? null : mergedExtras);
          setStorageFallbackWarning(!stored);
          setHasUnsyncedExtras(true);
          setExtras(mergedExtras);
          setExtrasDraft(mergedExtras);
          setPendingExtrasForProposal(null);
          supplementaryWarning = true;
        }
      }
      setActiveProposal(null);
      setIsEditing(false);
      setLastReassessment(res);
      setStatusMsg(
        supplementaryWarning
          ? "Eligibility profile updates confirmed and saved, but supplementary details are kept locally pending retry."
          : "All profile updates confirmed and saved to your account."
      );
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
    setPendingExtrasForProposal(null);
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
  const activeAvatar =
    (showEditMode ? extrasDraft.avatarDataUrl : extras.avatarDataUrl) ?? null;
  const activeLeadership = showEditMode
    ? extrasDraft.leadershipItems
    : extras.leadershipItems;
  const activeQualifications = showEditMode
    ? extrasDraft.academicQualifications
    : extras.academicQualifications;

  const isBusy =
    createProfileMutation.isPending ||
    createProposalMutation.isPending ||
    confirmProposalMutation.isPending ||
    updateSupplementaryMutation.isPending;

  return (
    <form className="lg-about-wrapper" onSubmit={handleSave}>
      {/* Hidden file input for profile picture */}
      <input
        ref={fileInputRef}
        type="file"
        accept="image/*"
        onChange={handlePhotoSelect}
        style={{ display: "none" }}
        aria-label="Upload profile picture"
      />

      <ResumeImportModal
        open={importOpen}
        onClose={() => setImportOpen(false)}
        onApply={handleApplyImport}
        currentValues={currentImportValues}
      />

      {/* Profile Picture Crop & Resize Modal */}
      {cropSrc && (
        <PhotoCropModal
          src={cropSrc}
          onCancel={() => setCropSrc(null)}
          onApply={handleApplyCroppedPhoto}
        />
      )}

      {/* Top Row: "About Me" + Upload Resume & Edit Profile Controls */}
      <div className="lg-about-topbar">
        <h1 className="lg-about-heading">About Me</h1>

        <div className="lg-about-topbar-actions">
          <button
            type="button"
            className="lg-edit-icon-btn"
            onClick={() => setImportOpen(true)}
            aria-label="Upload Resume"
            title="Upload resume or CV to auto-fill fields"
          >
            <FileUp size={16} aria-hidden="true" />
            <span className="lg-edit-icon-label">Upload Resume</span>
          </button>

          {showEditMode ? (
            <div className="lg-topbar-edit-actions">
              {!isFirstTimeSetup && (
                <button
                  type="button"
                  className="lg-btn-secondary-glass"
                  style={{ height: 38, minWidth: 94, borderRadius: 999, padding: "0 1rem" }}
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
                style={{ height: 38, minWidth: 102, borderRadius: 999, padding: "0 1.15rem" }}
                disabled={isBusy}
              >
                <Save size={15} aria-hidden="true" />
                <span>{isFirstTimeSetup ? "Create Profile" : "Save"}</span>
              </button>
            </div>
          ) : (
            <button
              type="button"
              className="lg-edit-icon-btn"
              onClick={startEditing}
              aria-label="Edit Profile"
              title="Edit Profile"
            >
              <Edit3 size={16} aria-hidden="true" />
              <span className="lg-edit-icon-label">Edit Profile</span>
            </button>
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
              eligibility details below. Household income is optional and remains undisclosed if
              left blank.
            </span>
          </span>
        </div>
      )}

      {(hasUnsyncedExtras || pendingUnsyncedAvatar !== null) && profile && (
        <div className="lg-about-banner is-error" role="status">
          <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
            <AlertCircle size={17} aria-hidden="true" />
            <span>
              {storageFallbackWarning
                ? "Some profile changes could not be cached in browser storage and are held in memory only. Click Retry Sync before leaving this page."
                : !hasUnsyncedExtras && pendingUnsyncedAvatar !== null
                  ? "Your new profile picture has not synced to the server yet. Click Retry Sync to upload it without affecting other details."
                  : "Some supplementary profile edits are saved locally and have not synced to the server yet."}
            </span>
          </span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={updateSupplementaryMutation.isPending}
            onClick={() => void handleRetrySyncSupplementary()}
          >
            <RotateCcw size={14} style={{ marginRight: 6 }} />
            {updateSupplementaryMutation.isPending ? "Syncing..." : "Retry Sync"}
          </Button>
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

      {/* Card Split: Left Personal & Academic Summary | Right Contact & Financial Criteria */}
      <div className="lg-about-split">
        {/* LEFT CARD: Avatar + Personal & Academic Background */}
        <section className="lg-about-card" aria-label="Personal and academic profile">
          <div className="lg-about-identity">
            <div className="lg-about-avatar-box">
              <div className="lg-about-avatar-circle">
                {activeAvatar ? (
                  <img src={activeAvatar} alt={effectiveFullName} />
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
              <h2 className="lg-about-user-name">{effectiveFullName}</h2>
              <div className="lg-about-user-sub">
                <span>{profile?.study_level || "Scholarship Applicant"}</span>
              </div>
            </div>
          </div>

          <div className="lg-about-fields-grid">
            <div className="lg-about-field">
              <div className="lg-field-label-row">
                <label className="lg-about-label" htmlFor="sp-first-name">
                  First Name
                </label>
                <FieldRequirementTag required={true} show={showEditMode} />
              </div>
              {showEditMode ? (
                <input
                  id="sp-first-name"
                  className="lg-about-input"
                  value={draft.firstName}
                  onChange={(e) =>
                    setDraft((p) => ({ ...p, firstName: e.target.value }))
                  }
                  placeholder="First name"
                />
              ) : (
                <span className="lg-about-value">{firstName}</span>
              )}
            </div>

            <div className="lg-about-field">
              <div className="lg-field-label-row">
                <label className="lg-about-label" htmlFor="sp-last-name">
                  Last Name
                </label>
                <FieldRequirementTag required={false} show={showEditMode} />
              </div>
              {showEditMode ? (
                <input
                  id="sp-last-name"
                  className="lg-about-input"
                  value={draft.lastName}
                  onChange={(e) =>
                    setDraft((p) => ({ ...p, lastName: e.target.value }))
                  }
                  placeholder="Last name"
                />
              ) : (
                <span className={`lg-about-value ${!lastName ? "is-muted" : ""}`}>
                  {lastName || "-"}
                </span>
              )}
            </div>

            <div className="lg-about-field">
              <div className="lg-field-label-row">
                <label className="lg-about-label" htmlFor="sp-nationality">
                  Nationality
                </label>
                <FieldRequirementTag required={true} show={showEditMode} />
              </div>
              {showEditMode ? (
                <select
                  id="sp-nationality"
                  className="lg-about-select"
                  value={draft.nationality}
                  onChange={(e) => {
                    const nextNat = e.target.value;
                    const nextStates = getStateOptionsForSelection(nextNat, draft.citizenship);
                    setDraft((p) => ({
                      ...p,
                      nationality: nextNat,
                      state_of_origin:
                        nextStates.length > 0 && !nextStates.includes(p.state_of_origin)
                          ? ""
                          : p.state_of_origin,
                    }));
                  }}
                >
                  {withCurrentOption(NATIONALITY_OPTIONS, draft.nationality).map((opt) => (
                    <option key={opt || "empty"} value={opt}>
                      {opt || "Select nationality..."}
                    </option>
                  ))}
                </select>
              ) : (
                <span className={`lg-about-value ${!profile?.nationality ? "is-muted" : ""}`}>
                  {profile?.nationality || "Not set"}
                </span>
              )}
            </div>

            <div className="lg-about-field">
              <div className="lg-field-label-row">
                <label className="lg-about-label" htmlFor="sp-citizenship">
                  Citizenship
                </label>
                <FieldRequirementTag required={true} show={showEditMode} />
              </div>
              {showEditMode ? (
                <select
                  id="sp-citizenship"
                  className="lg-about-select"
                  value={draft.citizenship}
                  onChange={(e) => {
                    const nextCit = e.target.value;
                    const nextStates = getStateOptionsForSelection(draft.nationality, nextCit);
                    setDraft((p) => ({
                      ...p,
                      citizenship: nextCit,
                      state_of_origin:
                        nextStates.length > 0 && !nextStates.includes(p.state_of_origin)
                          ? ""
                          : p.state_of_origin,
                    }));
                  }}
                >
                  {withCurrentOption(CITIZENSHIP_OPTIONS, draft.citizenship).map((opt) => (
                    <option key={opt || "empty"} value={opt}>
                      {opt || "Select citizenship..."}
                    </option>
                  ))}
                </select>
              ) : (
                <span className={`lg-about-value ${!profile?.citizenship ? "is-muted" : ""}`}>
                  {profile?.citizenship || profile?.nationality || "Not set"}
                </span>
              )}
            </div>

            <div className="lg-about-field">
              <div className="lg-field-label-row">
                <label className="lg-about-label" htmlFor="sp-state">
                  {isMalaysianContext ? "State of Origin" : "Origin Region"}
                </label>
                <FieldRequirementTag required={isMalaysianContext} show={showEditMode} />
              </div>
              {showEditMode ? (
                activeStateOptions.length > 0 ? (
                  <select
                    id="sp-state"
                    className="lg-about-select"
                    value={draft.state_of_origin}
                    onChange={(e) =>
                      setDraft((p) => ({ ...p, state_of_origin: e.target.value }))
                    }
                  >
                    {withCurrentOption(activeStateOptions, draft.state_of_origin).map((st) => (
                      <option key={st || "empty"} value={st}>
                        {st ||
                          (isMalaysianContext
                            ? "Select Malaysian state..."
                            : "Select state / region...")}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    id="sp-state"
                    className="lg-about-input"
                    value={draft.state_of_origin}
                    onChange={(e) =>
                      setDraft((p) => ({ ...p, state_of_origin: e.target.value }))
                    }
                    placeholder="Enter home state or province"
                  />
                )
              ) : (
                <span className={`lg-about-value ${!profile?.state_of_origin ? "is-muted" : ""}`}>
                  {profile?.state_of_origin || "Not set"}
                </span>
              )}
            </div>

            <div className="lg-about-field">
              <div className="lg-field-label-row">
                <label className="lg-about-label" htmlFor="sp-dob">
                  Date of Birth
                </label>
                <FieldRequirementTag required={false} show={showEditMode} />
              </div>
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
              <div className="lg-field-label-row">
                <label className="lg-about-label" htmlFor="sp-study-level">
                  Study Level
                </label>
                <FieldRequirementTag required={true} show={showEditMode} />
              </div>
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
              <div className="lg-field-label-row">
                <label className="lg-about-label" htmlFor="sp-enrollment-status">
                  Enrollment Status
                </label>
                <FieldRequirementTag required={true} show={showEditMode} />
              </div>
              {showEditMode ? (
                <select
                  id="sp-enrollment-status"
                  className="lg-about-select"
                  value={extrasDraft.enrollmentStatus}
                  onChange={(e) =>
                    setExtrasDraft((p) => ({ ...p, enrollmentStatus: e.target.value }))
                  }
                >
                  {ENROLLMENT_STATUS_OPTIONS.map((opt) => (
                    <option key={opt} value={opt}>
                      {opt}
                    </option>
                  ))}
                </select>
              ) : (
                <span className="lg-about-value">{extras.enrollmentStatus}</span>
              )}
            </div>

            <div className="lg-about-field">
              <div className="lg-field-label-row">
                <label className="lg-about-label" htmlFor="sp-field">
                  Current Field
                </label>
                <FieldRequirementTag required={isEnrolledOrEnrolling} show={showEditMode} />
              </div>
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
              <div className="lg-field-label-row">
                <label className="lg-about-label" htmlFor="sp-intended-field">
                  Target Major
                </label>
                <FieldRequirementTag required={true} show={showEditMode} />
              </div>
              {showEditMode ? (
                <input
                  id="sp-intended-field"
                  className="lg-about-input"
                  value={draft.intended_field}
                  onChange={(e) =>
                    setDraft((p) => ({ ...p, intended_field: e.target.value }))
                  }
                  placeholder="e.g. Software Engineering"
                />
              ) : (
                <span className={`lg-about-value ${!profile?.intended_field ? "is-muted" : ""}`}>
                  {profile?.intended_field || "Not set"}
                </span>
              )}
            </div>

            <div className="lg-about-field is-full">
              <div className="lg-field-label-row">
                <label className="lg-about-label" htmlFor="sp-institution">
                  Current Institution
                </label>
                <FieldRequirementTag required={isEnrolledOrEnrolling} show={showEditMode} />
              </div>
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
              <div className="lg-field-label-row">
                <label className="lg-about-label" htmlFor="sp-cgpa">
                  Current CGPA
                </label>
                <FieldRequirementTag
                  required={isEnrolledOrEnrolling && !isPreTertiaryLevel}
                  show={showEditMode}
                />
              </div>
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
                  placeholder={isPreTertiaryLevel ? "Leave blank if SPM leaver" : "e.g. 3.85"}
                />
              ) : (
                <span className={`lg-about-value ${profile?.cgpa == null ? "is-muted" : ""}`}>
                  {profile?.cgpa != null ? profile.cgpa.toFixed(2) : "Not set"}
                </span>
              )}
            </div>

            <div className="lg-about-field">
              <div className="lg-field-label-row">
                <label className="lg-about-label" htmlFor="sp-spm-aplus">
                  SPM Result (A+ / A / A-)
                </label>
                <FieldRequirementTag required={isPreTertiaryLevel} show={showEditMode} />
              </div>
              {showEditMode ? (
                <div style={{ display: "flex", flexDirection: "column", gap: "0.35rem" }}>
                  <label className="lg-about-label">
                    Total As (if you don’t know the breakdown)
                    <input
                      type="number"
                      min="0"
                      max="20"
                      step="1"
                      className="lg-about-input"
                      value={draft.spmACountDraft}
                      onChange={(event) => {
                        const total = event.target.value;
                        setDraft((previous) => ({
                          ...previous,
                          spmACountDraft: total,
                          spmAPlusDraft: "",
                          spmASolidDraft: "",
                          spmAMinusDraft: "",
                        }));
                      }}
                    />
                  </label>
                  <span>Or enter the breakdown by grade</span>
                  <div style={{ display: "grid", gridTemplateColumns: "repeat(3, minmax(0, 1fr))", gap: "0.45rem" }}>
                    <label style={{ display: "flex", flexDirection: "column", gap: "0.18rem", fontSize: "0.75rem", color: "#5c574e" }}>
                      <span>A+</span>
                      <input
                        id="sp-spm-aplus"
                        type="number"
                        step="1"
                        min="0"
                        max="20"
                        className="lg-about-input"
                        value={draft.spmAPlusDraft}
                        onChange={(e) =>
                          setDraft((p) => ({ ...p, spmAPlusDraft: e.target.value, spmACountDraft: "" }))
                        }
                        placeholder="0"
                      />
                    </label>
                    <label style={{ display: "flex", flexDirection: "column", gap: "0.18rem", fontSize: "0.75rem", color: "#5c574e" }}>
                      <span>A</span>
                      <input
                        id="sp-spm-a"
                        type="number"
                        step="1"
                        min="0"
                        max="20"
                        className="lg-about-input"
                        value={draft.spmASolidDraft}
                        onChange={(e) =>
                          setDraft((p) => ({ ...p, spmASolidDraft: e.target.value, spmACountDraft: "" }))
                        }
                        placeholder="0"
                      />
                    </label>
                    <label style={{ display: "flex", flexDirection: "column", gap: "0.18rem", fontSize: "0.75rem", color: "#5c574e" }}>
                      <span>A-</span>
                      <input
                        id="sp-spm-aminus"
                        type="number"
                        step="1"
                        min="0"
                        max="20"
                        className="lg-about-input"
                        value={draft.spmAMinusDraft}
                        onChange={(e) =>
                          setDraft((p) => ({ ...p, spmAMinusDraft: e.target.value, spmACountDraft: "" }))
                        }
                        placeholder="0"
                      />
                    </label>
                  </div>
                  <span style={{ fontSize: "0.74rem", color: "#5c574e" }}>
                    {(() => {
                      const hasAny =
                        draft.spmAPlusDraft.trim() !== "" ||
                        draft.spmASolidDraft.trim() !== "" ||
                        draft.spmAMinusDraft.trim() !== "";
                      if (hasAny) {
                        const sum =
                          (Number(draft.spmAPlusDraft) || 0) +
                          (Number(draft.spmASolidDraft) || 0) +
                          (Number(draft.spmAMinusDraft) || 0);
                        return `Total: ${sum} As (leave all blank if not applicable)`;
                      }
                      if (draft.spmACountDraft.trim() !== "") {
                        return `Total: ${draft.spmACountDraft} As (breakdown unknown)`;
                      }
                      return "Optional — enter counts for A+, A, A- (leave blank if Degree/Postgrad)";
                    })()}
                  </span>
                </div>
              ) : (
                <span className={`lg-about-value ${savedSpmDisplay == null ? "is-muted" : ""}`}>
                  {savedSpmDisplay ?? "Not set"}
                </span>
              )}
            </div>

            <div className="lg-about-field">
              <div className="lg-field-label-row">
                <label className="lg-about-label" htmlFor="sp-grad-year">
                  Graduation Year
                </label>
                <FieldRequirementTag required={isEnrolledOrEnrolling} show={showEditMode} />
              </div>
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

        {/* RIGHT CARD: Contact & Scholarship Criteria */}
        <section
          className="lg-about-card"
          aria-label="Contact and scholarship eligibility criteria"
        >
          <div className="lg-about-right-header">
            <h2 className="lg-about-card-title">Contact &amp; Scholarship Criteria</h2>
            <p className="lg-about-card-sub">
              Contact details, login security &amp; financial preferences
            </p>
          </div>

          <div className="lg-about-fields-grid">
            <div className="lg-about-field is-full">
              <div className="lg-field-label-row">
                <span className="lg-about-label">Account Login Email</span>
              </div>
              {showEditMode ? (
                <div className="lg-about-readonly-box" title="Account login email is managed by authentication">
                  {effectiveEmail || "-"} (Login credential, read-only)
                </div>
              ) : (
                <span className="lg-about-value">{effectiveEmail || "-"}</span>
              )}
            </div>

            <div className="lg-about-field is-full">
              <div className="lg-field-label-row">
                <label className="lg-about-label" htmlFor="sp-sec-email">
                  Secondary Email
                </label>
                <FieldRequirementTag required={false} show={showEditMode} />
              </div>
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

            <div className="lg-about-field is-full">
              <div className="lg-field-label-row">
                <label className="lg-about-label" htmlFor="sp-phone">
                  Mobile Phone
                </label>
                <FieldRequirementTag required={false} show={showEditMode} />
              </div>
              {showEditMode ? (
                <div className="lg-phone-row">
                  <select
                    aria-label="Country calling code"
                    className="lg-about-select"
                    value={extrasDraft.phoneCountryCode}
                    onChange={(e) => {
                      const nextCode = e.target.value;
                      setExtrasDraft((p) => ({
                        ...p,
                        phoneCountryCode: nextCode,
                        phone: formatPhoneDigits(nextCode, p.phone),
                      }));
                    }}
                  >
                    {PHONE_COUNTRY_CODES.map((c) => (
                      <option key={c.code} value={c.code}>
                        {c.label}
                      </option>
                    ))}
                  </select>
                  <input
                    id="sp-phone"
                    type="tel"
                    className="lg-about-input"
                    value={extrasDraft.phone}
                    onChange={(e) =>
                      setExtrasDraft((p) => ({
                        ...p,
                        phone: formatPhoneDigits(p.phoneCountryCode, e.target.value),
                      }))
                    }
                    placeholder={
                      extrasDraft.phoneCountryCode === "+60"
                        ? "12-345 6789"
                        : "Phone number"
                    }
                  />
                </div>
              ) : (
                <span className={`lg-about-value ${!extras.phone ? "is-muted" : ""}`}>
                  {extras.phone
                    ? `${extras.phoneCountryCode || "+60"} ${extras.phone}`
                    : "Not set"}
                </span>
              )}
            </div>

            <div className="lg-about-field is-full">
              <div className="lg-field-label-row">
                <label className="lg-about-label" htmlFor="sp-portfolio">
                  Portfolio / LinkedIn
                </label>
                <FieldRequirementTag required={false} show={showEditMode} />
              </div>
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
              <div className="lg-field-label-row">
                <label className="lg-about-label" htmlFor="sp-income">
                  Monthly Household Income (MYR)
                </label>
                <FieldRequirementTag required={false} show={showEditMode} />
              </div>
              {showEditMode ? (
                <div style={{ display: "flex", flexDirection: "column", gap: "0.4rem" }}>
                  <input
                    id="sp-income"
                    type="number"
                    min="0"
                    step="0.01"
                    className="lg-about-input"
                    value={draft.householdIncomeDraft}
                    onChange={(e) =>
                      setDraft((p) => ({ ...p, householdIncomeDraft: e.target.value }))
                    }
                    placeholder="Leave blank if undisclosed"
                  />
                  <select
                    aria-label="Quick household income bracket preset"
                    className="lg-about-select"
                    value={
                      HOUSEHOLD_INCOME_OPTIONS.some((o) => o.value === draft.householdIncomeDraft)
                        ? draft.householdIncomeDraft
                        : draft.householdIncomeDraft.trim()
                          ? "__custom__"
                          : ""
                    }
                    onChange={(e) => {
                      if (e.target.value === "__custom__") return;
                      setDraft((p) => ({ ...p, householdIncomeDraft: e.target.value }));
                    }}
                  >
                    <option value="__custom__" disabled>
                      Custom amount (RM {draft.householdIncomeDraft || "-"})
                    </option>
                    {HOUSEHOLD_INCOME_OPTIONS.map((opt) => (
                      <option key={opt.value || "undisclosed"} value={opt.value}>
                        {opt.value ? `Preset: ${opt.label}` : "Clear / Not disclosed"}
                      </option>
                    ))}
                  </select>
                </div>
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
              <div className="lg-field-label-row">
                <span className="lg-about-label">Income Tier</span>
              </div>
              {showEditMode ? (
                <div className="lg-about-readonly-box">
                  {deriveIncomeBracket(
                    draft.householdIncomeDraft.trim() === ""
                      ? null
                      : Number(draft.householdIncomeDraft)
                  )}
                </div>
              ) : (
                <span
                  className={`lg-about-value ${
                    profile?.household_income == null ? "is-muted" : ""
                  }`}
                >
                  {deriveIncomeBracket(profile?.household_income)}
                </span>
              )}
            </div>

            <div className="lg-about-field">
              <div className="lg-field-label-row">
                <label className="lg-about-label" htmlFor="sp-destination">
                  Study Destination
                </label>
                <FieldRequirementTag required={false} show={showEditMode} />
              </div>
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
              <div className="lg-field-label-row">
                <label className="lg-about-label" htmlFor="sp-bond">
                  Bond Preference
                </label>
                <FieldRequirementTag required={false} show={showEditMode} />
              </div>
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
              <div className="lg-field-label-row">
                <label className="lg-about-label" htmlFor="sp-residential-address">
                  Residential Address
                </label>
                <FieldRequirementTag required={false} show={showEditMode} />
              </div>
              {showEditMode ? (
                <textarea
                  id="sp-residential-address"
                  rows={2}
                  className="lg-rich-textarea"
                  style={{ minHeight: 62 }}
                  value={extrasDraft.residentialAddress}
                  onChange={(e) =>
                    setExtrasDraft((p) => ({
                      ...p,
                      residentialAddress: e.target.value,
                    }))
                  }
                  placeholder="Street address, postcode, city, state"
                />
              ) : (
                <span
                  className={`lg-about-value ${
                    !extras.residentialAddress ? "is-muted" : ""
                  }`}
                >
                  {extras.residentialAddress || "Not set"}
                </span>
              )}
            </div>
          </div>
        </section>
      </div>

      {/* SEPARATE CARD 2B: Disability & Accessibility */}
      <section className="lg-about-card" aria-label="Disability and accessibility information">
        <div className="lg-section-card-header">
          <div>
            <h2
              className="lg-about-card-title"
              style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 2 }}
            >
              <Accessibility size={18} aria-hidden="true" />
              <span>Disability &amp; Accessibility</span>
            </h2>
            <p className="lg-about-card-sub" style={{ margin: 0 }}>
              Optional: supports OKU &amp; inclusive scholarship eligibility and accommodations
            </p>
          </div>
        </div>

        <div className="lg-about-fields-grid">
          <div className={`lg-about-field ${(showEditMode ? extrasDraft.disabilityStatus : extras.disabilityStatus) !== "Yes" ? "is-full" : ""}`}>
            <div className="lg-field-label-row">
              <label className="lg-about-label" htmlFor="sp-disability-status">
                Disability / OKU Status
              </label>
              <FieldRequirementTag required={false} show={showEditMode} />
            </div>
            {showEditMode ? (
              <select
                id="sp-disability-status"
                className="lg-about-select"
                value={extrasDraft.disabilityStatus}
                onChange={(e) => {
                  const nextStatus = e.target.value as DisabilityStatus;
                  setExtrasDraft((p) => ({
                    ...p,
                    disabilityStatus: nextStatus,
                    ...(nextStatus !== "Yes"
                      ? {
                          disabilityType: "",
                          disabilityTypeCustom: "",
                          disabilitySeverity: "",
                          disabilityNotes: "",
                        }
                      : {}),
                  }));
                }}
              >
                {DISABILITY_STATUS_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            ) : (
              <span
                className={`lg-about-value ${
                  extras.disabilityStatus === "None" ? "is-muted" : ""
                }`}
              >
                {DISABILITY_STATUS_OPTIONS.find((opt) => opt.value === extras.disabilityStatus)
                  ?.label ?? extras.disabilityStatus}
              </span>
            )}
          </div>

          {(showEditMode ? extrasDraft.disabilityStatus : extras.disabilityStatus) === "Yes" && (
            <>
              <div className="lg-about-field">
                <div className="lg-field-label-row">
                  <label className="lg-about-label" htmlFor="sp-disability-type">
                    Type of Disability
                  </label>
                  <FieldRequirementTag required={false} show={showEditMode} />
                </div>
                {showEditMode ? (
                  <select
                    id="sp-disability-type"
                    className="lg-about-select"
                    value={extrasDraft.disabilityType}
                    onChange={(e) => {
                      const nextType = e.target.value;
                      setExtrasDraft((p) => ({
                        ...p,
                        disabilityType: nextType,
                        disabilityTypeCustom: nextType === "Other" ? p.disabilityTypeCustom : "",
                      }));
                    }}
                  >
                    <option value="">Select disability type…</option>
                    {DISABILITY_TYPE_OPTIONS.filter(Boolean).map((opt) => (
                      <option key={opt} value={opt}>
                        {opt}
                      </option>
                    ))}
                  </select>
                ) : (
                  <span
                    className={`lg-about-value ${
                      !extras.disabilityType ? "is-muted" : ""
                    }`}
                  >
                    {extras.disabilityType === "Other"
                      ? extras.disabilityTypeCustom.trim() || "Other"
                      : extras.disabilityType || "Not specified"}
                  </span>
                )}
              </div>

              {showEditMode && extrasDraft.disabilityType === "Other" && (
                <div className="lg-about-field is-full">
                  <div className="lg-field-label-row">
                    <label className="lg-about-label" htmlFor="sp-disability-type-custom">
                      Please specify disability type
                    </label>
                    <FieldRequirementTag required={false} show={showEditMode} />
                  </div>
                  <input
                    id="sp-disability-type-custom"
                    className="lg-about-input"
                    value={extrasDraft.disabilityTypeCustom}
                    onChange={(e) =>
                      setExtrasDraft((p) => ({
                        ...p,
                        disabilityTypeCustom: e.target.value,
                      }))
                    }
                    placeholder="e.g. Chronic health condition, autism spectrum"
                  />
                </div>
              )}

              <div className="lg-about-field">
                <div className="lg-field-label-row">
                  <label className="lg-about-label" htmlFor="sp-disability-severity">
                    Severity
                  </label>
                  <FieldRequirementTag required={false} show={showEditMode} />
                </div>
                {showEditMode ? (
                  <select
                    id="sp-disability-severity"
                    className="lg-about-select"
                    value={extrasDraft.disabilitySeverity}
                    onChange={(e) =>
                      setExtrasDraft((p) => ({
                        ...p,
                        disabilitySeverity: e.target.value,
                      }))
                    }
                  >
                    <option value="">Select severity…</option>
                    {DISABILITY_SEVERITY_OPTIONS.filter(Boolean).map((opt) => (
                      <option key={opt} value={opt}>
                        {opt}
                      </option>
                    ))}
                  </select>
                ) : (
                  <span
                    className={`lg-about-value ${
                      !extras.disabilitySeverity ? "is-muted" : ""
                    }`}
                  >
                    {extras.disabilitySeverity || "Not specified"}
                  </span>
                )}
              </div>

              <div className="lg-about-field is-full">
                <div className="lg-field-label-row">
                  <label className="lg-about-label" htmlFor="sp-disability-notes">
                    Notes &amp; Accommodations
                  </label>
                  <FieldRequirementTag required={false} show={showEditMode} />
                </div>
                {showEditMode ? (
                  <textarea
                    id="sp-disability-notes"
                    rows={2}
                    className="lg-rich-textarea"
                    style={{ minHeight: 68 }}
                    value={extrasDraft.disabilityNotes}
                    onChange={(e) =>
                      setExtrasDraft((p) => ({
                        ...p,
                        disabilityNotes: e.target.value,
                      }))
                    }
                    placeholder="Optional: JKM OKU registration number, assistive needs, or relevant notes for scholarship applications…"
                  />
                ) : (
                  <span
                    className={`lg-about-value ${
                      !extras.disabilityNotes ? "is-muted" : ""
                    }`}
                  >
                    {extras.disabilityNotes || "No additional notes"}
                  </span>
                )}
              </div>
            </>
          )}
        </div>
      </section>

      {/* SEPARATE CARD 3: Co-Curricular & Leadership Highlights (Text fields + Simple Formatting) */}
      <section className="lg-about-card" aria-label="Co-curricular and leadership highlights">
        <div className="lg-section-card-header">
          <h2 className="lg-about-card-title" style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <Award size={18} aria-hidden="true" />
            <span>Co-Curricular &amp; Leadership Highlights</span>
          </h2>

          {showEditMode && (
            <button
              type="button"
              className="lg-btn-primary-gold"
              style={{ height: 38, minWidth: 132, borderRadius: 999, padding: "0 1rem" }}
              onClick={handleAddLeadershipHighlight}
            >
              <Plus size={15} aria-hidden="true" />
              <span>Add Highlight</span>
            </button>
          )}
        </div>

        {activeLeadership.length === 0 ? (
          <p className="lg-about-value is-muted">
            {showEditMode
              ? "Click Add Highlight to record your leadership roles, competitions, or co-curricular achievements."
              : "No co-curricular or leadership highlights added yet."}
          </p>
        ) : (
          <div className="lg-leadership-list">
            {activeLeadership.map((item) => (
              <div key={item.id} className="lg-leadership-item">
                {showEditMode ? (
                  <>
                    <div className="lg-leadership-item-top">
                      <span className="lg-about-label">Highlight Entry</span>
                      <button
                        type="button"
                        className="lg-grade-remove-btn"
                        onClick={() => handleRemoveLeadershipItem(item.id)}
                        aria-label="Remove highlight"
                      >
                        <Trash2 size={14} aria-hidden="true" />
                      </button>
                    </div>

                    <div className="lg-about-fields-grid" style={{ gap: "0.65rem" }}>
                      <div className="lg-about-field is-full">
                        <label className="lg-about-label">Role / Activity Title</label>
                        <input
                          className="lg-about-input"
                          value={item.title}
                          onChange={(e) =>
                            handleUpdateLeadershipItem(item.id, "title", e.target.value)
                          }
                          placeholder="e.g. Computer Science Society President"
                        />
                      </div>
                      <div className="lg-about-field">
                        <label className="lg-about-label">Organization / Event</label>
                        <input
                          className="lg-about-input"
                          value={item.organization}
                          onChange={(e) =>
                            handleUpdateLeadershipItem(item.id, "organization", e.target.value)
                          }
                          placeholder="e.g. USM / IEEE"
                        />
                      </div>
                      <div className="lg-about-field">
                        <label className="lg-about-label">Year / Period</label>
                        <input
                          className="lg-about-input"
                          value={item.period}
                          onChange={(e) =>
                            handleUpdateLeadershipItem(item.id, "period", e.target.value)
                          }
                          placeholder="e.g. 2024 – 2025"
                        />
                      </div>
                      <div className="lg-about-field is-full">
                        <div
                          style={{
                            display: "flex",
                            alignItems: "center",
                            justifyContent: "space-between",
                            gap: 8,
                            flexWrap: "wrap",
                            marginBottom: 4,
                          }}
                        >
                          <label
                            className="lg-about-label"
                            htmlFor={`lead-details-${item.id}`}
                          >
                            Details &amp; Achievements
                          </label>
                          <div className="lg-format-toolbar" role="toolbar" aria-label="Text formatting">
                            <button
                              type="button"
                              className="lg-format-btn"
                              onClick={() => handleApplyTextFormat(item.id, "bold")}
                              title="Bold"
                              aria-label="Bold"
                            >
                              B
                            </button>
                            <button
                              type="button"
                              className="lg-format-btn"
                              style={{ fontStyle: "italic" }}
                              onClick={() => handleApplyTextFormat(item.id, "italic")}
                              title="Italic"
                              aria-label="Italic"
                            >
                              I
                            </button>
                            <button
                              type="button"
                              className="lg-format-btn"
                              style={{ textDecoration: "underline" }}
                              onClick={() => handleApplyTextFormat(item.id, "underline")}
                              title="Underline"
                              aria-label="Underline"
                            >
                              U
                            </button>
                            <button
                              type="button"
                              className="lg-format-btn"
                              onClick={() => handleApplyTextFormat(item.id, "bullet")}
                              title="Bullet point"
                              aria-label="Bullet list"
                            >
                              • List
                            </button>
                          </div>
                        </div>
                        <textarea
                          id={`lead-details-${item.id}`}
                          className="lg-rich-textarea"
                          value={item.formattedDetails}
                          onChange={(e) =>
                            handleUpdateLeadershipItem(
                              item.id,
                              "formattedDetails",
                              e.target.value
                            )
                          }
                          placeholder="Describe your contributions or achievements..."
                        />
                      </div>
                    </div>
                  </>
                ) : (
                  <div style={{ display: "flex", flexDirection: "column", gap: "0.3rem" }}>
                    <p className="lg-about-label" style={{ fontSize: "0.92rem" }}>
                      {item.title || "Leadership Highlight"}
                    </p>
                    {(item.organization || item.period) && (
                      <p className="lg-about-value is-muted" style={{ fontSize: "0.8rem" }}>
                        {[item.organization, item.period].filter(Boolean).join(" · ")}
                      </p>
                    )}
                    {item.formattedDetails && renderFormattedText(item.formattedDetails)}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </section>

      {/* SEPARATE CARD 4: Academic Qualifications & Exam Results (Combined, No Subtitle) */}
      <section className="lg-about-card" aria-label="Academic qualifications and exam results">
        <div className="lg-section-card-header">
          <h2 className="lg-about-card-title" style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <GraduationCap size={19} aria-hidden="true" />
            <span>Academic Qualifications &amp; Exam Results</span>
          </h2>

          {showEditMode && (
            <div className="lg-quick-add-row">
              <select
                aria-label="Select qualification level"
                className="lg-about-select"
                style={{ width: "auto", minWidth: 165 }}
                value={selectedQualificationLevel}
                onChange={(e) =>
                  setSelectedQualificationLevel(e.target.value as QualificationLevel)
                }
              >
                {QUALIFICATION_LEVELS.map((lvl) => (
                  <option key={lvl} value={lvl}>
                    {lvl}
                  </option>
                ))}
              </select>
              <button
                type="button"
                className="lg-btn-primary-gold"
                style={{ height: 38, minWidth: 120, borderRadius: 999, padding: "0 1rem" }}
                onClick={() => handleAddQualificationSection(selectedQualificationLevel)}
              >
                <Plus size={15} aria-hidden="true" />
                <span>Add Section</span>
              </button>
            </div>
          )}
        </div>

        {activeQualifications.length === 0 ? (
          <p className="lg-about-value is-muted">
            {showEditMode
              ? "Select a level from the dropdown (e.g. High School, Foundation, Diploma, Degree, Master, PhD) and click Add Section."
              : "No academic qualification sections added yet."}
          </p>
        ) : (
          <div className="lg-qual-section-list">
            {activeQualifications.map((qual) => (
              <div
                key={qual.id}
                className={`lg-qual-section ${qual.status === "Ongoing" ? "is-ongoing" : ""}`}
              >
                {showEditMode ? (
                  <>
                    <div className="lg-qual-section-head">
                      <div className="lg-qual-level-title">
                        <span>{qual.level}</span>
                      </div>

                      <button
                        type="button"
                        className="lg-grade-remove-btn"
                        onClick={() => handleRemoveQualification(qual.id)}
                        aria-label={`Remove ${qual.level} section`}
                      >
                        <Trash2 size={14} aria-hidden="true" />
                      </button>
                    </div>

                    <div className="lg-qual-fields-grid">
                      <div className="lg-about-field">
                        <label className="lg-about-label">Exam / Test</label>
                        <select
                          className="lg-about-select"
                          value={qual.examType}
                          onChange={(e) =>
                            handleUpdateQualification(qual.id, "examType", e.target.value)
                          }
                        >
                          {(EXAM_TYPE_OPTIONS_BY_LEVEL[qual.level] ?? ["", "Other"]).map(
                            (opt) => (
                              <option key={opt || "empty"} value={opt}>
                                {opt || "Select exam / test..."}
                              </option>
                            )
                          )}
                        </select>
                      </div>

                      {qual.examType === "Other" && (
                        <div className="lg-about-field">
                          <label className="lg-about-label">Other: Please State</label>
                          <input
                            className="lg-about-input"
                            value={qual.examTypeCustom}
                            onChange={(e) =>
                              handleUpdateQualification(
                                qual.id,
                                "examTypeCustom",
                                e.target.value
                              )
                            }
                            placeholder="e.g. IB MYP / Australian Year 12"
                          />
                        </div>
                      )}

                      <div className="lg-about-field">
                        <label className="lg-about-label">Status</label>
                        <select
                          className="lg-about-select"
                          value={qual.status}
                          onChange={(e) =>
                            handleUpdateQualification(qual.id, "status", e.target.value)
                          }
                        >
                          {QUALIFICATION_STATUS_OPTIONS.map((st) => (
                            <option key={st} value={st}>
                              {st}
                            </option>
                          ))}
                        </select>
                      </div>

                      <div className="lg-about-field">
                        <label className="lg-about-label">Institution</label>
                        <input
                          className="lg-about-input"
                          value={qual.institution}
                          onChange={(e) =>
                            handleUpdateQualification(qual.id, "institution", e.target.value)
                          }
                          placeholder="School / College / University"
                        />
                      </div>

                      <div className="lg-about-field">
                        <label className="lg-about-label">Program / Stream</label>
                        <input
                          className="lg-about-input"
                          value={qual.program}
                          onChange={(e) =>
                            handleUpdateQualification(qual.id, "program", e.target.value)
                          }
                          placeholder="e.g. Science Stream / BSc CS"
                        />
                      </div>

                      <div className="lg-about-field">
                        <label className="lg-about-label">Result / CGPA &amp; Year</label>
                        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
                          <input
                            className="lg-about-input"
                            value={qual.gradeOrCgpa}
                            onChange={(e) =>
                              handleUpdateQualification(qual.id, "gradeOrCgpa", e.target.value)
                            }
                            placeholder="CGPA / 9A+"
                          />
                          <input
                            className="lg-about-input"
                            value={qual.period}
                            onChange={(e) =>
                              handleUpdateQualification(qual.id, "period", e.target.value)
                            }
                            placeholder="2023–2027"
                          />
                        </div>
                      </div>
                    </div>
                  </>
                ) : (
                  <>
                    <div className="lg-qual-section-head">
                      <div className="lg-qual-level-title">
                        <span>
                          {qual.level}
                          {qual.examType
                            ? ` · ${
                                qual.examType === "Other"
                                  ? qual.examTypeCustom.trim() || "Other"
                                  : qual.examType
                              }`
                            : ""}
                        </span>
                      </div>
                      {qual.status === "Ongoing" && (
                        <span className="lg-qual-status-pill is-ongoing">
                          Ongoing
                        </span>
                      )}
                    </div>

                    <div className="lg-qual-view-row">
                      <div className="lg-qual-view-main">
                        <div className="lg-qual-view-text">
                          <span className="lg-qual-inst-name">
                            {qual.institution || qual.level}
                          </span>
                          {qual.program && (
                            <span className="lg-qual-program-line">{qual.program}</span>
                          )}
                          {(qual.period || qual.gradeOrCgpa) && (
                            <div className="lg-qual-meta-line">
                              {qual.period && <span>{qual.period}</span>}
                              {qual.period && qual.gradeOrCgpa && <span>·</span>}
                              {qual.gradeOrCgpa && (
                                <span className="lg-qual-grade-badge">
                                  Result: {qual.gradeOrCgpa}
                                </span>
                              )}
                            </div>
                          )}
                        </div>
                      </div>
                    </div>
                  </>
                )}

                {/* Optional Exam & Subject Grades inside each qualification section */}
                {(showEditMode || qual.subjects.length > 0) && (
                  <div className="lg-about-grades-block" style={{ paddingTop: "0.75rem" }}>
                    <span className="lg-about-label">
                      Exam &amp; Subject Grades (Optional)
                    </span>

                    {qual.subjects.length > 0 && (
                      <div className="lg-grade-pills">
                        {qual.subjects.map((s) => (
                          <span key={s.subject} className="lg-grade-pill">
                            <span>{s.subject}</span>
                            <strong>{s.grade}</strong>
                            {showEditMode && (
                              <button
                                type="button"
                                className="lg-grade-remove-btn"
                                onClick={() =>
                                  handleRemoveSubjectFromQual(qual.id, s.subject)
                                }
                                aria-label={`Remove ${s.subject}`}
                              >
                                <X size={13} aria-hidden="true" />
                              </button>
                            )}
                          </span>
                        ))}
                      </div>
                    )}

                    {showEditMode && (
                      <div className="lg-grade-add-row">
                        <input
                          className="lg-about-input"
                          value={qualSubjectInputs[qual.id]?.subject ?? ""}
                          onChange={(e) =>
                            setQualSubjectInputs((prev) => ({
                              ...prev,
                              [qual.id]: {
                                subject: e.target.value,
                                grade: prev[qual.id]?.grade ?? "A",
                              },
                            }))
                          }
                          placeholder="Subject (e.g. Mathematics, MUET)"
                          onKeyDown={(e) => {
                            if (e.key === "Enter") {
                              e.preventDefault();
                              handleAddSubjectToQual(qual.id);
                            }
                          }}
                        />
                        <input
                          className="lg-about-input"
                          value={qualSubjectInputs[qual.id]?.grade ?? "A"}
                          onChange={(e) =>
                            setQualSubjectInputs((prev) => ({
                              ...prev,
                              [qual.id]: {
                                subject: prev[qual.id]?.subject ?? "",
                                grade: e.target.value,
                              },
                            }))
                          }
                          placeholder="A+ / 92"
                          aria-label="Grade or score"
                        />
                        <button
                          type="button"
                          className="lg-btn-secondary-glass"
                          style={{ height: 38, minWidth: 84, padding: "0 0.85rem" }}
                          onClick={() => handleAddSubjectToQual(qual.id)}
                        >
                          <Plus size={15} aria-hidden="true" />
                          <span>Add</span>
                        </button>
                      </div>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}

        {/* Saved Backend Subject Grades Summary (visible if imported/entered via API) */}
        {draft.academicResults.length > 0 && (
          <div className="lg-about-grades-block" style={{ marginTop: "0.9rem" }}>
            <span className="lg-about-label">Recorded Eligibility Subject Grades</span>
            <div className="lg-grade-pills">
              {draft.academicResults.map(([subj, grade]) => (
                <span key={subj} className="lg-grade-pill">
                  <span>{subj}</span>
                  <strong>{grade}</strong>
                  {showEditMode && (
                    <button
                      type="button"
                      className="lg-grade-remove-btn"
                      onClick={() => {
                        setDraft((p) => ({
                          ...p,
                          academicResults: p.academicResults.filter(([s]) => s !== subj),
                        }));
                        setExtrasDraft((prev) => ({
                          ...prev,
                          academicQualifications: prev.academicQualifications.map((q) => ({
                            ...q,
                            subjects: q.subjects.filter(
                              (s) => `${q.level}: ${s.subject}` !== subj
                            ),
                          })),
                        }));
                      }}
                      aria-label={`Remove recorded grade ${subj}`}
                    >
                      <X size={13} aria-hidden="true" />
                    </button>
                  )}
                </span>
              ))}
            </div>
          </div>
        )}
      </section>

      {/* Student Email Notification Preferences */}
      <EmailNotificationPreferencesCard role="student" />

      {/* Connected Sign-In Accounts (Google & Apple link status) */}
      <LinkedAccountsCard nextPath="/profile" />

      {/* Profile Management & Deletion Footer (per Privacy Notice) */}
      {!isFirstTimeSetup && profile && (
        <section
          className="lg-about-card"
          style={{
            display: "flex",
            flexDirection: "row",
            alignItems: "center",
            justifyContent: "space-between",
            flexWrap: "wrap",
            gap: "0.85rem",
          }}
          aria-label="Profile data controls"
        >
          <div>
            <h3 className="lg-about-card-title" style={{ fontSize: "0.95rem" }}>
              Profile Data &amp; Privacy Controls
            </h3>
            <p className="lg-about-card-sub">
              Update your account password or delete your stored student profile record at any time.
            </p>
          </div>
          <div style={{ display: "flex", gap: "0.6rem", alignItems: "center" }}>
            <button
              type="button"
              className="sp-profile-icon-btn"
              onClick={() => setChangePasswordOpen(true)}
              title="Change Password"
              aria-label="Change Password"
            >
              <KeyRound size={18} aria-hidden="true" />
            </button>
            <button
              type="button"
              className="sp-profile-icon-btn is-danger"
              onClick={() => setConfirmDeleteOpen(true)}
              disabled={deleteProfileMutation.isPending}
              title="Delete Saved Profile"
              aria-label="Delete Saved Profile"
            >
              <Trash2 size={18} aria-hidden="true" />
            </button>
          </div>
        </section>
      )}

      {confirmDeleteOpen && (
        <ModalPortal>
        <div
          className="lg-modal-backdrop"
          role="presentation"
          onClick={() => setConfirmDeleteOpen(false)}
        >
          <div
            className="lg-modal-card"
            role="dialog"
            aria-modal="true"
            aria-labelledby="delete-profile-title"
            style={{ maxWidth: 440 }}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="lg-modal-header">
              <h3 id="delete-profile-title" style={{ margin: 0 }}>
                Delete Your Saved Profile?
              </h3>
              <button
                type="button"
                className="lg-collapse-btn"
                onClick={() => setConfirmDeleteOpen(false)}
                aria-label="Close delete confirmation"
              >
                <X size={16} />
              </button>
            </div>
            <p className="text-muted" style={{ margin: 0 }}>
              This deletes your saved student profile from ScholarPal&apos;s database. Your user
              account remains active, and you can recreate your profile anytime.
            </p>
            <div className="lg-modal-actions">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setConfirmDeleteOpen(false)}
              >
                Cancel
              </Button>
              <Button
                type="button"
                variant="danger"
                size="sm"
                disabled={deleteProfileMutation.isPending}
                onClick={async () => {
                  try {
                    await deleteProfileMutation.mutateAsync();
                    clearUnsyncedSupplementaryProfile(user?.id);
                    clearUnsyncedAvatar(user?.id);
                    setHasUnsyncedExtras(false);
                    setInMemoryPendingExtras(null);
                    setPendingUnsyncedAvatar(null);
                    setStorageFallbackWarning(false);
                    saveSupplementaryProfile(user?.id, DEFAULT_SUPPLEMENTARY_PROFILE);
                    setExtras(DEFAULT_SUPPLEMENTARY_PROFILE);
                    setExtrasDraft(DEFAULT_SUPPLEMENTARY_PROFILE);
                    setConfirmDeleteOpen(false);
                    setActiveProposal(null);
                    setPendingExtrasForProposal(null);
                    setIsEditing(true);
                    setStatusMsg("Your saved student profile has been deleted.");
                  } catch (err) {
                    setApiError(parseProfileApiError(err));
                    setConfirmDeleteOpen(false);
                  }
                }}
              >
                {deleteProfileMutation.isPending ? "Deleting..." : "Confirm Delete"}
              </Button>
            </div>
          </div>
        </div>
        </ModalPortal>
      )}

      <ChangePasswordModal
        open={changePasswordOpen}
        onClose={() => setChangePasswordOpen(false)}
        onSuccess={(msg) => setStatusMsg(msg)}
      />
    </form>
  );
};
