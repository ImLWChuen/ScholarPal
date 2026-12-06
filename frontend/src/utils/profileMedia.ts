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

export interface AcademicQualificationItem {
  id: string;
  level: QualificationLevel;
  status: QualificationStatus;
  institution: string;
  program: string;
  gradeOrCgpa: string;
  period: string;
}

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
  phone: string;
  secondaryEmail: string;
  dateOfBirth: string;
  institution: string;
  graduationYear: string;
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
  phone: "",
  secondaryEmail: "",
  dateOfBirth: "",
  institution: "",
  graduationYear: "",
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
    return {
      ...DEFAULT_SUPPLEMENTARY_PROFILE,
      ...parsed,
      leadershipItems: normalizedLead,
      academicQualifications: Array.isArray(parsed.academicQualifications)
        ? parsed.academicQualifications
        : [],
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
