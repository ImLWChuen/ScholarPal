/**
 * SSR-safe local storage helper for user profile picture, account display overrides,
 * LinkedIn-style leadership highlights, and multi-level academic qualifications.
 */

export type QualificationLevel =
  | "High School"
  | "Foundation"
  | "Diploma"
  | "Degree"
  | "Master"
  | "PhD";

export type QualificationStatus = "Ongoing" | "Completed" | "Planned";

export const QUALIFICATION_LEVELS: QualificationLevel[] = [
  "High School",
  "Foundation",
  "Diploma",
  "Degree",
  "Master",
  "PhD",
];

export interface AcademicSubjectGrade {
  subject: string;
  grade: string;
}

export interface AcademicQualificationItem {
  id: string;
  level: QualificationLevel;
  examType: string;
  examTypeCustom: string;
  status: QualificationStatus;
  institution: string;
  program: string;
  gradeOrCgpa: string;
  period: string;
  subjects: AcademicSubjectGrade[];
}

export const EXAM_TYPE_OPTIONS_BY_LEVEL: Record<QualificationLevel, string[]> = {
  "High School": ["", "SPM", "O-Level / IGCSE", "UEC", "PT3 / PMR", "Other"],
  Foundation: [
    "",
    "PSPM (Matriculation)",
    "STPM",
    "A-Level",
    "STAM",
    "Asasi / Foundation",
    "IB Diploma",
    "SAM / AUSMAT",
    "Other",
  ],
  Diploma: [
    "",
    "Diploma",
    "Higher National Diploma (HND)",
    "Advanced Diploma",
    "Other",
  ],
  Degree: ["", "Bachelor's Degree (Hons)", "Bachelor's Degree", "Dual Degree", "Other"],
  Master: ["", "Master's (Coursework)", "Master's (Research)", "MBA", "Other"],
  PhD: ["", "PhD / Doctor of Philosophy", "Professional Doctorate", "Other"],
};

export interface LeadershipHighlightItem {
  id: string;
  title: string;
  organization: string;
  period: string;
  formattedDetails: string;
}

export const LEADERSHIP_QUICK_PRESETS: { label: string; category: string; roleTitle: string }[] = [
  {
    label: "Student Council / Society President",
    category: "Leadership",
    roleTitle: "Society President",
  },
  {
    label: "Club Vice President / Secretary / Treasurer",
    category: "Leadership",
    roleTitle: "Executive Committee Member",
  },
  {
    label: "Dean's List / Academic Excellence Award",
    category: "Honors & Awards",
    roleTitle: "Dean's List Recipient",
  },
  {
    label: "National / International Hackathon Finalist",
    category: "Competitions",
    roleTitle: "Hackathon Finalist",
  },
  {
    label: "Undergraduate Research Assistant / Co-Author",
    category: "Research",
    roleTitle: "Research Assistant",
  },
  {
    label: "Community Volunteering & Outreach Lead",
    category: "Volunteering",
    roleTitle: "Community Outreach Lead",
  },
  {
    label: "Varsity / State Sports Representative",
    category: "Sports & Co-Curricular",
    roleTitle: "Varsity Athlete",
  },
  {
    label: "Debate / Public Speaking Captain",
    category: "Co-Curricular",
    roleTitle: "Debate Team Captain",
  },
];

export type DisabilityStatus = "None" | "Yes" | "Prefer not to disclose";

export const DISABILITY_STATUS_OPTIONS: { value: DisabilityStatus; label: string }[] = [
  { value: "None", label: "None" },
  { value: "Yes", label: "Yes (Disability / OKU)" },
  { value: "Prefer not to disclose", label: "Prefer not to disclose" },
];

export const DISABILITY_TYPE_OPTIONS = [
  "",
  "Visual Impairment",
  "Hearing Impairment",
  "Speech Impairment",
  "Physical / Mobility",
  "Learning Disability (e.g. Dyslexia, ADHD)",
  "Mental Health / Psychosocial",
  "Multiple Disabilities",
  "Other",
] as const;

export const DISABILITY_SEVERITY_OPTIONS = [
  "",
  "Mild",
  "Moderate",
  "Severe",
  "Prefer not to state",
] as const;

export interface SupplementaryProfileData {
  avatarDataUrl: string | null;
  displayNameOverride: string;
  emailOverride: string;
  phoneCountryCode: string;
  phone: string;
  secondaryEmail: string;
  residentialAddress: string;
  dateOfBirth: string;
  institution: string;
  graduationYear: string;
  enrollmentStatus: string;
  preferredDestination: string;
  bondPreference: string;
  disabilityStatus: DisabilityStatus;
  disabilityType: string;
  disabilityTypeCustom: string;
  disabilitySeverity: string;
  disabilityNotes: string;
  leadershipSummary: string;
  leadershipItems: LeadershipHighlightItem[];
  academicQualifications: AcademicQualificationItem[];
  portfolioUrl: string;
}

export const DEFAULT_SUPPLEMENTARY_PROFILE: SupplementaryProfileData = {
  avatarDataUrl: null,
  displayNameOverride: "",
  emailOverride: "",
  phoneCountryCode: "+60",
  phone: "",
  secondaryEmail: "",
  residentialAddress: "",
  dateOfBirth: "",
  institution: "",
  graduationYear: "",
  enrollmentStatus: "Currently Enrolled",
  preferredDestination: "Malaysia & Global",
  bondPreference: "Open to Bond & Non-Bond",
  disabilityStatus: "None",
  disabilityType: "",
  disabilityTypeCustom: "",
  disabilitySeverity: "",
  disabilityNotes: "",
  leadershipSummary: "",
  leadershipItems: [],
  academicQualifications: [],
  portfolioUrl: "",
};

const EVENT_NAME = "sp:profile-media-updated";

function storageKey(userId?: string | null): string {
  return `sp_profile_extras_${userId || "default"}`;
}

function unsyncedStorageKey(userId?: string | null): string {
  return `sp_profile_extras_unsynced_${userId || "default"}`;
}

function unsyncedAvatarStorageKey(userId?: string | null): string {
  return `sp_profile_avatar_unsynced_${userId || "default"}`;
}

function toSafeString(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

export function normalizeSupplementaryProfile(
  raw: unknown
): SupplementaryProfileData {
  if (!raw || typeof raw !== "object") {
    return { ...DEFAULT_SUPPLEMENTARY_PROFILE };
  }
  const parsed = raw as Record<string, unknown>;
  const rawLead = Array.isArray(parsed.leadershipItems) ? parsed.leadershipItems : [];
  const normalizedLead: LeadershipHighlightItem[] = rawLead.map((item: unknown) => {
    const rec = (item && typeof item === "object" ? item : {}) as Record<string, unknown>;
    return {
      id: toSafeString(rec.id, `lead-${Date.now()}`),
      title: toSafeString(rec.title ?? rec.roleTitle),
      organization: toSafeString(rec.organization),
      period: toSafeString(rec.period),
      formattedDetails: toSafeString(rec.formattedDetails ?? rec.category),
    };
  });
  const rawQuals = Array.isArray(parsed.academicQualifications)
    ? parsed.academicQualifications
    : [];
  const normalizedQuals: AcademicQualificationItem[] = rawQuals.map((q: unknown) => {
    const rec = (q && typeof q === "object" ? q : {}) as Record<string, unknown>;
    const rawLevel = toSafeString(rec.level);
    const level: QualificationLevel = QUALIFICATION_LEVELS.includes(rawLevel as QualificationLevel)
      ? (rawLevel as QualificationLevel)
      : "Degree";
    const rawStatus = toSafeString(rec.status);
    const status: QualificationStatus =
      rawStatus === "Ongoing" || rawStatus === "Completed" || rawStatus === "Planned"
        ? rawStatus
        : "Ongoing";
    const subjects: AcademicSubjectGrade[] = Array.isArray(rec.subjects)
      ? rec.subjects
          .filter((s): s is Record<string, unknown> => Boolean(s) && typeof s === "object")
          .map((s) => ({
            subject: toSafeString(s.subject),
            grade: toSafeString(s.grade),
          }))
      : [];
    return {
      id: toSafeString(rec.id, `qual-${Date.now()}`),
      level,
      examType: toSafeString(rec.examType),
      examTypeCustom: toSafeString(rec.examTypeCustom),
      status,
      institution: toSafeString(rec.institution),
      program: toSafeString(rec.program),
      gradeOrCgpa: toSafeString(rec.gradeOrCgpa),
      period: toSafeString(rec.period),
      subjects,
    };
  });
  const rawDisabilityStatus = parsed.disabilityStatus;
  const disabilityStatus: DisabilityStatus =
    rawDisabilityStatus === "Yes" || rawDisabilityStatus === "Prefer not to disclose"
      ? rawDisabilityStatus
      : "None";

  const avatarDataUrl =
    typeof parsed.avatarDataUrl === "string" && parsed.avatarDataUrl.trim().length > 0
      ? parsed.avatarDataUrl
      : null;

  return {
    avatarDataUrl,
    displayNameOverride: toSafeString(parsed.displayNameOverride),
    emailOverride: toSafeString(parsed.emailOverride),
    phoneCountryCode: toSafeString(
      parsed.phoneCountryCode,
      DEFAULT_SUPPLEMENTARY_PROFILE.phoneCountryCode
    ),
    phone: toSafeString(parsed.phone),
    secondaryEmail: toSafeString(parsed.secondaryEmail),
    residentialAddress: toSafeString(parsed.residentialAddress),
    dateOfBirth: toSafeString(parsed.dateOfBirth),
    institution: toSafeString(parsed.institution),
    graduationYear: toSafeString(parsed.graduationYear),
    enrollmentStatus: toSafeString(
      parsed.enrollmentStatus,
      DEFAULT_SUPPLEMENTARY_PROFILE.enrollmentStatus
    ),
    preferredDestination: toSafeString(
      parsed.preferredDestination,
      DEFAULT_SUPPLEMENTARY_PROFILE.preferredDestination
    ),
    bondPreference: toSafeString(
      parsed.bondPreference,
      DEFAULT_SUPPLEMENTARY_PROFILE.bondPreference
    ),
    disabilityStatus,
    disabilityType: toSafeString(parsed.disabilityType),
    disabilityTypeCustom: toSafeString(parsed.disabilityTypeCustom),
    disabilitySeverity: toSafeString(parsed.disabilitySeverity),
    disabilityNotes: toSafeString(parsed.disabilityNotes),
    leadershipSummary: toSafeString(parsed.leadershipSummary),
    leadershipItems: normalizedLead,
    academicQualifications: normalizedQuals,
    portfolioUrl: toSafeString(parsed.portfolioUrl),
  };
}

export function loadUnsyncedSupplementaryProfile(
  userId?: string | null
): SupplementaryProfileData | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(unsyncedStorageKey(userId));
    if (!raw) return null;
    return normalizeSupplementaryProfile(JSON.parse(raw));
  } catch {
    return null;
  }
}

export function hasUnsyncedSupplementaryProfile(userId?: string | null): boolean {
  if (typeof window === "undefined") return false;
  try {
    return window.localStorage.getItem(unsyncedStorageKey(userId)) !== null;
  } catch {
    return false;
  }
}

export function saveUnsyncedSupplementaryProfile(
  userId: string | null | undefined,
  next: SupplementaryProfileData
): boolean {
  if (typeof window === "undefined") return false;
  try {
    const serialized = JSON.stringify(next);
    window.localStorage.setItem(unsyncedStorageKey(userId), serialized);
    window.localStorage.setItem(storageKey(userId), serialized);
    window.dispatchEvent(new CustomEvent(EVENT_NAME));
    return true;
  } catch {
    return false;
  }
}

export function clearUnsyncedSupplementaryProfile(userId?: string | null): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.removeItem(unsyncedStorageKey(userId));
  } catch {
    // Ignore storage removal errors
  }
}

export function loadUnsyncedAvatar(userId?: string | null): string | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(unsyncedAvatarStorageKey(userId));
    return raw && raw.startsWith("data:image/") ? raw : null;
  } catch {
    return null;
  }
}

export function saveUnsyncedAvatar(
  userId: string | null | undefined,
  avatarDataUrl: string
): boolean {
  if (typeof window === "undefined") return false;
  try {
    window.localStorage.setItem(unsyncedAvatarStorageKey(userId), avatarDataUrl);
    window.dispatchEvent(new CustomEvent(EVENT_NAME));
    return true;
  } catch {
    return false;
  }
}

export function clearUnsyncedAvatar(userId?: string | null): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.removeItem(unsyncedAvatarStorageKey(userId));
  } catch {
    // Ignore storage removal errors
  }
}

export function hasNonDefaultSupplementaryData(data: SupplementaryProfileData): boolean {
  return Boolean(
    data.avatarDataUrl ||
      data.displayNameOverride.trim() ||
      data.phone.trim() ||
      data.secondaryEmail.trim() ||
      data.residentialAddress.trim() ||
      data.dateOfBirth.trim() ||
      data.institution.trim() ||
      data.graduationYear.trim() ||
      data.portfolioUrl.trim() ||
      data.leadershipSummary.trim() ||
      data.disabilityStatus !== "None" ||
      data.disabilityType.trim() ||
      data.disabilityNotes.trim() ||
      data.leadershipItems.length > 0 ||
      data.academicQualifications.length > 0 ||
      data.enrollmentStatus !== DEFAULT_SUPPLEMENTARY_PROFILE.enrollmentStatus ||
      data.preferredDestination !== DEFAULT_SUPPLEMENTARY_PROFILE.preferredDestination ||
      data.bondPreference !== DEFAULT_SUPPLEMENTARY_PROFILE.bondPreference
  );
}

export function loadSupplementaryProfile(userId?: string | null): SupplementaryProfileData {
  if (typeof window === "undefined") {
    return { ...DEFAULT_SUPPLEMENTARY_PROFILE };
  }
  try {
    const raw = window.localStorage.getItem(storageKey(userId));
    if (!raw) return { ...DEFAULT_SUPPLEMENTARY_PROFILE };
    return normalizeSupplementaryProfile(JSON.parse(raw));
  } catch {
    return { ...DEFAULT_SUPPLEMENTARY_PROFILE };
  }
}

export function saveSupplementaryProfile(
  userId: string | null | undefined,
  next: SupplementaryProfileData
): boolean {
  if (typeof window === "undefined") return false;
  try {
    window.localStorage.setItem(storageKey(userId), JSON.stringify(next));
    window.dispatchEvent(new CustomEvent(EVENT_NAME));
    return true;
  } catch {
    return false;
  }
}

export function subscribeProfileMediaChanges(callback: () => void): () => void {
  if (typeof window === "undefined") return () => {};
  window.addEventListener(EVENT_NAME, callback);
  return () => window.removeEventListener(EVENT_NAME, callback);
}
