export const MAX_COMPARISON_SCHOLARSHIPS = 3;

const COMPARISON_STORAGE_KEY = "scholarpal_wireframe_comparison_ids";

function getComparisonStorageKey(): string {
  if (typeof window === "undefined") {
    return `${COMPARISON_STORAGE_KEY}:guest`;
  }
  try {
    const account = window.sessionStorage?.getItem("scholarpal.account") || "guest";
    return `${COMPARISON_STORAGE_KEY}:${account}`;
  } catch {
    return `${COMPARISON_STORAGE_KEY}:guest`;
  }
}

export function getStoredComparisonIds(): string[] {
  if (typeof window === "undefined") {
    return [];
  }
  try {
    const raw = window.localStorage?.getItem(getComparisonStorageKey());
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    const unique: string[] = [];
    for (const item of parsed) {
      if (typeof item === "string") {
        const trimmed = item.trim();
        if (trimmed && !unique.includes(trimmed)) {
          unique.push(trimmed);
        }
      }
      if (unique.length >= MAX_COMPARISON_SCHOLARSHIPS) break;
    }
    return unique;
  } catch {
    return [];
  }
}

export function saveStoredComparisonIds(ids: string[]): void {
  if (typeof window === "undefined") {
    return;
  }
  const unique: string[] = [];
  for (const item of ids) {
    if (typeof item === "string") {
      const trimmed = item.trim();
      if (trimmed && !unique.includes(trimmed)) {
        unique.push(trimmed);
      }
    }
    if (unique.length >= MAX_COMPARISON_SCHOLARSHIPS) break;
  }
  try {
    window.localStorage?.setItem(getComparisonStorageKey(), JSON.stringify(unique));
  } catch {
    // Safe no-op in restricted storage environments
  }
}
