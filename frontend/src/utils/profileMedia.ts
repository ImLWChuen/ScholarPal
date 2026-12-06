/**
 * SSR-safe local storage helper for user profile picture & supplementary
 * scholarship-hunting details that complement the persisted backend StudentProfile.
 */

export interface SupplementaryProfileData {
  avatarDataUrl: string | null;
  phone: string;
  secondaryEmail: string;
  dateOfBirth: string;
  institution: string;
  graduationYear: string;
  preferredDestination: string;
  bondPreference: string;
  leadershipSummary: string;
  portfolioUrl: string;
}

export const DEFAULT_SUPPLEMENTARY_PROFILE: SupplementaryProfileData = {
  avatarDataUrl: null,
  phone: "",
  secondaryEmail: "",
  dateOfBirth: "",
  institution: "",
  graduationYear: "",
  preferredDestination: "Malaysia & Global",
  bondPreference: "Open to Bond & Non-Bond",
  leadershipSummary: "",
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
    return {
      ...DEFAULT_SUPPLEMENTARY_PROFILE,
      ...parsed,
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
