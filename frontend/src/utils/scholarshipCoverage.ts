import type { ScholarshipRead } from "../types/api";

export interface ParsedScholarshipCoverage {
  tuitionLabel: string | null;
  tuitionIsFull: boolean | null;
  monthlyAllowanceAmount: number | null;
  monthlyAllowanceLabel: string | null;
  currency: string;
  coverageSummary: string | null;
  otherBenefits: string[];
  bondYears: number | null;
  bondLabel: string;
  notes: string | null;
}

const BOOLEAN_BENEFIT_LABELS: Record<string, string> = {
  living_allowance: "Living allowance",
  airfare: "Airfare",
  book_allowance: "Book allowance",
  laptop_allowance: "Laptop allowance",
  accommodation: "Accommodation",
  insurance: "Medical / travel insurance",
};

const NEGATIVE_OR_PARTIAL_TUITION_RE =
  /\b(?:not|no|non|partial|partially|excl\w*|without|unfunded|none|except)\b/i;
const POSITIVE_FULL_TUITION_RE = /(?:\bfull(?:y)?\b|(?<!\d)100%)/i;

function cleanText(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

function toFiniteNonNegativeNumber(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value) && value >= 0) {
    return value;
  }
  if (typeof value === "string" && value.trim().length > 0) {
    const parsed = Number(value.trim());
    if (Number.isFinite(parsed) && parsed >= 0) {
      return parsed;
    }
  }
  return null;
}

/**
 * Normalize backend `coverage_details` JSON (from both LLM extraction and seeded records).
 * Strictly preserves Rule 5: unknown values remain `null` / "Not specified" and are never coerced to 0.
 */
export function parseScholarshipCoverage(
  coverageDetails?: Record<string, unknown> | null
): ParsedScholarshipCoverage {
  const raw = coverageDetails && typeof coverageDetails === "object" ? coverageDetails : {};

  const currency = cleanText(raw.currency) ?? "RM";

  // Tuition fee coverage
  let tuitionLabel: string | null = null;
  let tuitionIsFull: boolean | null = null;
  if (typeof raw.tuition === "boolean") {
    tuitionIsFull = raw.tuition;
    tuitionLabel = raw.tuition ? "Full tuition covered" : "Tuition not covered";
  } else {
    const tuitionText = cleanText(raw.tuition);
    if (tuitionText) {
      tuitionLabel = tuitionText;
      if (NEGATIVE_OR_PARTIAL_TUITION_RE.test(tuitionText)) {
        tuitionIsFull = false;
      } else if (POSITIVE_FULL_TUITION_RE.test(tuitionText)) {
        tuitionIsFull = true;
      }
    }
  }

  // Monthly living allowance / stipend (Rule 5: never coerce missing to 0)
  const numericAllowance =
    toFiniteNonNegativeNumber(raw.monthly_allowance) ??
    toFiniteNonNegativeNumber(raw.monthly_stipend);

  let monthlyAllowanceLabel: string | null = null;
  if (numericAllowance !== null) {
    monthlyAllowanceLabel = `${currency} ${numericAllowance.toLocaleString()} / month`;
  } else {
    const stipendText = cleanText(raw.stipend) ?? cleanText(raw.living_allowance);
    if (stipendText) {
      monthlyAllowanceLabel = stipendText;
    } else if (raw.living_allowance === true) {
      monthlyAllowanceLabel = "Included (amount not specified)";
    }
  }

  // Other benefits list + legacy boolean flags
  const otherBenefits: string[] = [];
  if (Array.isArray(raw.other_benefits)) {
    for (const item of raw.other_benefits) {
      const cleaned = cleanText(item);
      if (cleaned && !otherBenefits.includes(cleaned)) {
        otherBenefits.push(cleaned);
      }
    }
  }
  for (const [key, label] of Object.entries(BOOLEAN_BENEFIT_LABELS)) {
    if (raw[key] === true && !otherBenefits.includes(label)) {
      // Avoid duplicating living allowance if already surfaced explicitly
      if (key === "living_allowance" && monthlyAllowanceLabel) continue;
      otherBenefits.push(label);
    }
  }

  // Service bond duration (Rule 5: null = Not specified, 0 = Bond-Free, >0 = N years)
  const bondYears = toFiniteNonNegativeNumber(raw.bond_years);
  let bondLabel = "Not specified";
  if (bondYears !== null) {
    if (bondYears === 0) {
      bondLabel = "Bond-Free";
    } else {
      bondLabel = `${bondYears} ${bondYears === 1 ? "year" : "years"} obligation`;
    }
  }

  // Coverage summary: explicit summary or synthesized from verified fields
  let coverageSummary = cleanText(raw.summary);
  if (!coverageSummary) {
    const parts: string[] = [];
    if (tuitionLabel) parts.push(`Tuition: ${tuitionLabel}`);
    if (monthlyAllowanceLabel) parts.push(`Allowance: ${monthlyAllowanceLabel}`);
    if (otherBenefits.length > 0) parts.push(otherBenefits.join(", "));
    coverageSummary = parts.length > 0 ? parts.join(" · ") : null;
  }

  const notes = cleanText(raw.notes);

  return {
    tuitionLabel,
    tuitionIsFull,
    monthlyAllowanceAmount: numericAllowance,
    monthlyAllowanceLabel,
    currency,
    coverageSummary,
    otherBenefits,
    bondYears,
    bondLabel,
    notes,
  };
}

export function formatScholarshipDate(iso: string | null | undefined, fallback = "Not recorded"): string {
  if (!iso) return fallback;
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return fallback;
  return parsed.toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

export function formatStudyLevels(scholarship: ScholarshipRead): string {
  const levels = scholarship.study_levels ?? [];
  return levels.length > 0 ? levels.join(", ") : "Not specified";
}

export function formatFieldsOfStudy(scholarship: ScholarshipRead): string {
  const fields = scholarship.fields_of_study ?? [];
  return fields.length > 0 ? fields.join(", ") : "All / Not specified";
}
