/**
 * Shared Malaysia Time (Asia/Kuala_Lumpur, UTC+8) date and timestamp formatting utilities.
 * Ensures consistent MYT display across discovery cards, detail views, tracker, and admin views.
 */

export const MYT_TIME_ZONE = "Asia/Kuala_Lumpur";

export function formatMytDate(
  iso: string | null | undefined,
  fallback = "Not recorded",
  options?: { includeZone?: boolean }
): string {
  if (!iso) return fallback;
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return fallback;
  const formatted = parsed.toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: MYT_TIME_ZONE,
  });
  return options?.includeZone ? `${formatted} MYT` : formatted;
}

export function formatMytDateTime(
  iso: string | null | undefined,
  fallback = "-"
): string {
  if (!iso) return fallback;
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  const formatted = parsed.toLocaleString("en-MY", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: MYT_TIME_ZONE,
  });
  return `${formatted} MYT`;
}

export function formatMytTime(
  iso: string | null | undefined,
  fallback = "-"
): string {
  if (!iso) return fallback;
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return fallback;
  return `${parsed.toLocaleTimeString("en-MY", {
    hour: "2-digit",
    minute: "2-digit",
    timeZone: MYT_TIME_ZONE,
  })} MYT`;
}

export function formatMytTodayLabel(now: Date = new Date()): string {
  return `${now.toLocaleDateString("en-MY", {
    weekday: "short",
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: MYT_TIME_ZONE,
  })} MYT`;
}

/**
 * Extract a YYYY-MM-DD value in Asia/Kuala_Lumpur for HTML `<input type="date">`.
 */
export function toMytDateInputValue(iso: string | null | undefined): string {
  if (!iso) return "";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return "";
  const parts = new Intl.DateTimeFormat("en-CA", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    timeZone: MYT_TIME_ZONE,
  }).formatToParts(parsed);
  const year = parts.find((p) => p.type === "year")?.value;
  const month = parts.find((p) => p.type === "month")?.value;
  const day = parts.find((p) => p.type === "day")?.value;
  return year && month && day ? `${year}-${month}-${day}` : "";
}

/**
 * Convert an HTML `<input type="date">` value (YYYY-MM-DD) to end-of-day MYT ISO string.
 */
export function mytDateInputToIso(dateInput: string): string {
  return `${dateInput.trim()}T23:59:59+08:00`;
}
