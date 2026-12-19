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

export function normalizeSupplementaryProfile(
  raw: unknown
): SupplementaryProfileData {
  if (!raw || typeof raw !== "object") {
    return { ...DEFAULT_SUPPLEMENTARY_PROFILE };
  }
  const parsed = raw as Partial<SupplementaryProfileData>;
  const rawLead = Array.isArray(parsed.leadershipItems) ? parsed.leadershipItems : [];
  const normalizedLead: LeadershipHighlightItem[] = rawLead.map((item: unknown) => {
    const rec = (item && typeof item === "object" ? item : {}) as Record<string, unknown>;
    return {
      id: String(rec.id || `lead-${Date.now()}`),
      title: String(rec.title ?? rec.roleTitle ?? ""),
      organization: String(rec.organization ?? ""),
      period: String(rec.period ?? ""),
      formattedDetails: String(rec.formattedDetails ?? rec.category ?? ""),
    };
  });
  const rawQuals = Array.isArray(parsed.academicQualifications)
    ? parsed.academicQualifications
    : [];
  const normalizedQuals: AcademicQualificationItem[] = rawQuals.map((q: unknown) => {
    const rec = (q && typeof q === "object" ? q : {}) as Record<string, unknown>;
    return {
      id: String(rec.id || `qual-${Date.now()}`),
      level: (rec.level as QualificationLevel) || "Degree",
      examType: String(rec.examType ?? ""),
      examTypeCustom: String(rec.examTypeCustom ?? ""),
      status: (rec.status as QualificationStatus) || "Ongoing",
      institution: String(rec.institution ?? ""),
      program: String(rec.program ?? ""),
      gradeOrCgpa: String(rec.gradeOrCgpa ?? ""),
      period: String(rec.period ?? ""),
      subjects: Array.isArray(rec.subjects) ? (rec.subjects as AcademicSubjectGrade[]) : [],
    };
  });
  const rawDisabilityStatus = parsed.disabilityStatus;
  const disabilityStatus: DisabilityStatus =
    rawDisabilityStatus === "Yes" || rawDisabilityStatus === "Prefer not to disclose"
      ? rawDisabilityStatus
      : "None";

  return {
    ...DEFAULT_SUPPLEMENTARY_PROFILE,
    ...parsed,
    disabilityStatus,
    disabilityType: String(parsed.disabilityType ?? ""),
    disabilityTypeCustom: String(parsed.disabilityTypeCustom ?? ""),
    disabilitySeverity: String(parsed.disabilitySeverity ?? ""),
    disabilityNotes: String(parsed.disabilityNotes ?? ""),
    leadershipItems: normalizedLead,
    academicQualifications: normalizedQuals,
  };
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
