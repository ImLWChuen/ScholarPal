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
  leadershipSummary: "",
  leadershipItems: [],
  academicQualifications: [],
  portfolioUrl: "",
};

const EVENT_NAME = "sp:profile-media-updated";

function storageKey(userId?: string | null): string {
  return `sp_profile_extras_${userId || "default"}`;
}

export function loadSupplementaryProfile(userId?: string | null): SupplementaryProfileData {
  if (typeof window === "undefined") {
    return { ...DEFAULT_SUPPLEMENTARY_PROFILE };
  }
  try {
    const raw = window.localStorage.getItem(storageKey(userId));
    if (!raw) return { ...DEFAULT_SUPPLEMENTARY_PROFILE };
    const parsed = JSON.parse(raw) as Partial<SupplementaryProfileData>;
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
    return {
      ...DEFAULT_SUPPLEMENTARY_PROFILE,
      ...parsed,
      leadershipItems: normalizedLead,
      academicQualifications: normalizedQuals,
    };
  } catch {
    return { ...DEFAULT_SUPPLEMENTARY_PROFILE };
  }
}

export function saveSupplementaryProfile(
  userId: string | null | undefined,
  next: SupplementaryProfileData
): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(storageKey(userId), JSON.stringify(next));
    window.dispatchEvent(new CustomEvent(EVENT_NAME));
  } catch {
    // Ignore quota or storage errors gracefully
  }
}

export function subscribeProfileMediaChanges(callback: () => void): () => void {
  if (typeof window === "undefined") return () => {};
  window.addEventListener(EVENT_NAME, callback);
  return () => window.removeEventListener(EVENT_NAME, callback);
}
