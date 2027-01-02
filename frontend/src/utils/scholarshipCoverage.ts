import { StudyLevel } from "../types";
import type { ScholarshipRead } from "../types/api";
import { formatMytDate } from "./mytDate";

export const CANONICAL_STUDY_LEVELS: readonly StudyLevel[] = [
  StudyLevel.SECONDARY,
  StudyLevel.PRE_UNIVERSITY,
  StudyLevel.UNDERGRADUATE,
  StudyLevel.POSTGRADUATE,
];

const STUDY_LEVEL_ALIAS_MAP: Record<string, StudyLevel> = {
  secondary: StudyLevel.SECONDARY,
  spm: StudyLevel.SECONDARY,
  "o-level": StudyLevel.SECONDARY,
  "o-levels": StudyLevel.SECONDARY,
  "pre-university": StudyLevel.PRE_UNIVERSITY,
  "pre-u": StudyLevel.PRE_UNIVERSITY,
  foundation: StudyLevel.PRE_UNIVERSITY,
  "a-level": StudyLevel.PRE_UNIVERSITY,
  "a-levels": StudyLevel.PRE_UNIVERSITY,
  stpm: StudyLevel.PRE_UNIVERSITY,
  matriculation: StudyLevel.PRE_UNIVERSITY,
  matrikulasi: StudyLevel.PRE_UNIVERSITY,
  asasi: StudyLevel.PRE_UNIVERSITY,
  diploma: StudyLevel.PRE_UNIVERSITY,
  undergraduate: StudyLevel.UNDERGRADUATE,
  undergrad: StudyLevel.UNDERGRADUATE,
  degree: StudyLevel.UNDERGRADUATE,
  bachelor: StudyLevel.UNDERGRADUATE,
  bachelors: StudyLevel.UNDERGRADUATE,
  "bachelor's": StudyLevel.UNDERGRADUATE,
  postgraduate: StudyLevel.POSTGRADUATE,
  postgrad: StudyLevel.POSTGRADUATE,
  master: StudyLevel.POSTGRADUATE,
  masters: StudyLevel.POSTGRADUATE,
  "master's": StudyLevel.POSTGRADUATE,
  phd: StudyLevel.POSTGRADUATE,
  doctorate: StudyLevel.POSTGRADUATE,
};

export type CoverageTier = "full" | "partial" | "convertible_loan" | "bursary";

const COVERAGE_TIER_LABELS: Record<CoverageTier, string> = {
  full: "Full Coverage",
  partial: "Partial Coverage",
  convertible_loan: "Convertible Loan (PBU)",
  bursary: "Bursary (Dermasiswa)",
};

export function getCoverageTierLabel(tier: CoverageTier): string {
  return COVERAGE_TIER_LABELS[tier];
}

export function getCoverageTierBadgeVariant(
  tier: CoverageTier
): "success" | "warning" | "info" {
  if (tier === "full") return "success";
  if (tier === "partial") return "warning";
  return "info";
}

export type BondDisplayStatus = "bond_free" | "required" | "clarification" | "not_disclosed";

export interface ResolvedBondPresentation {
  status: BondDisplayStatus;
  label: string;
  badgeVariant: "success" | "warning" | "info" | null;
  hasContradictoryBond: boolean;
  bondYears: number | null;
  bondRequired: boolean | null;
  noteText: string | null;
}

const RELEVANT_BOND_TEXT_RE =
  /\b(?:bond|bonds|bonded|bond[\s-]free|service\s+obligation|obligations?|serve|serving|ikatan|berkhidmat|kontrak\s+perkhidmatan)\b|服务合约|服務合約|服务协议|服務協議|服务期|服務期/i;

const CONDITIONAL_OR_WAIVED_BOND_TEXT_RE =
  /\b(?:unless|except\s+(?:when|if|for|where)|conditional\s+(?:upon|on)|conditioned\s+(?:upon|on)|(?:may|might|can|could)\s+be\s+waived|waiver|(?:subject\s+to|upon)\s+(?:approval|waiver|review|conditions?|terms)|optional|depending\s+on|depends\s+on|applicable\s+only\s+to|applies?\s+only\s+to|only\s+applies?\s+to|case[\s-]by[\s-]case|at\s+(?:the\s+)?discretion|for\s+the\s+first|between\s+\d+\s+and\s+\d+\s+years?|at\s+least\s+\d+\s+years?|minimum\s+(?:of\s+)?\d+\s+years?|conflict\w*|kecuali|melainkan|boleh\s+dikecualikan|tertakluk\s+kepada|bergantung\s+(?:kepada|pada)|hanya\s+(?:untuk|terpakai))\b|除非|可豁免|经批准|經批准|视情况而定|視情況而定|取决于|取決於|仅适用于|僅適用於/i;

const BOND_YEAR_VALUE_RE = /\b(\d{1,2})\s*(?:-|\s)?(?:years?|tahun)\b|(\d{1,2})\s*年/gi;

function hasMultipleDistinctBondDurations(text: string): boolean {
  const uniqueYears = new Set<number>();
  for (const m of text.matchAll(BOND_YEAR_VALUE_RE)) {
    const rawNum = m[1] ?? m[2];
    if (!rawNum) continue;
    const n = Number(rawNum);
    if (Number.isFinite(n) && n > 0 && n <= 15) {
      uniqueYears.add(n);
    }
  }
  return uniqueYears.size > 1;
}

export function isRelevantBondNote(text: string | null | undefined): boolean {
  const cleaned = cleanText(text);
  if (!cleaned) return false;
  return RELEVANT_BOND_TEXT_RE.test(cleaned) || hasMultipleDistinctBondDurations(cleaned);
}

export function hasConditionalOrConflictingBondText(text: string | null | undefined): boolean {
  const cleaned = cleanText(text);
  if (!cleaned) return false;
  return (
    CONDITIONAL_OR_WAIVED_BOND_TEXT_RE.test(cleaned) ||
    hasMultipleDistinctBondDurations(cleaned) ||
    (/\bbond[\s-]free\b|\bno\s+(?:service\s+)?bond\b/i.test(cleaned) &&
      /\b(?:must|required\s+to|obligated\s+to)\s+serve\b|\b\d{1,2}\s*(?:-|\s)?years?\s+(?:service\s+)?bond\b/i.test(
        cleaned
      ))
  );
}

/**
 * Shared service-bond presentation classifier used across catalogue, detail, and comparison views.
 * Strictly enforces Rule 5: missing information stays unknown, generic notes never trigger bond
 * clarification, and conditional, waived, contradictory, or scoped-conflict bonds resolve to
 * "Requires Clarification".
 */
export function resolveBondPresentation(
  input: {
    bondRequired?: boolean | null;
    bondYears?: number | null;
    bondSummary?: string | null;
    forceContradictory?: boolean;
  },
  options?: {
    durationFormat?: "obligation" | "short";
    unknownLabel?: string;
  }
): ResolvedBondPresentation {
  const durationFormat = options?.durationFormat ?? "obligation";
  const unknownLabel = options?.unknownLabel ?? "Not specified";
  const explicitBondRequired =
    typeof input.bondRequired === "boolean" ? input.bondRequired : null;
  const bondYears = toFiniteNonNegativeNumber(input.bondYears);
  const bondSummary = cleanText(input.bondSummary);
  const relevantSummary = isRelevantBondNote(bondSummary) ? bondSummary : null;

  const hasContradictoryBond =
    Boolean(input.forceContradictory) ||
    (explicitBondRequired === false && bondYears !== null && bondYears > 0) ||
    (explicitBondRequired === true && bondYears === 0);

  if (hasContradictoryBond) {
    return {
      status: "clarification",
      label: "Requires Clarification",
      badgeVariant: "info",
      hasContradictoryBond: true,
      bondYears,
      bondRequired: null,
      noteText: relevantSummary,
    };
  }

  // Conditional negation, conditional waiver, or conflicting scoped durations must take
  // priority over unconditional presentation even when duration or bondRequired is populated.
  if (relevantSummary !== null && hasConditionalOrConflictingBondText(relevantSummary)) {
    return {
      status: "clarification",
      label: "Requires Clarification",
      badgeVariant: "info",
      hasContradictoryBond: false,
      bondYears: null,
      bondRequired: explicitBondRequired,
      noteText: relevantSummary,
    };
  }

  if (explicitBondRequired === false || bondYears === 0) {
    return {
      status: "bond_free",
      label: "Bond-Free",
      badgeVariant: "success",
      hasContradictoryBond: false,
      bondYears,
      bondRequired: false,
      noteText: relevantSummary,
    };
  }

  if (bondYears !== null && bondYears > 0) {
    const label =
      durationFormat === "short"
        ? `${bondYears}-year bond`
        : `${bondYears} ${bondYears === 1 ? "year" : "years"} obligation`;
    return {
      status: "required",
      label,
      badgeVariant: "warning",
      hasContradictoryBond: false,
      bondYears,
      bondRequired: true,
      noteText: relevantSummary,
    };
  }

  if (explicitBondRequired === true) {
    return {
      status: "required",
      label: "Bond Required",
      badgeVariant: "warning",
      hasContradictoryBond: false,
      bondYears: null,
      bondRequired: true,
      noteText: relevantSummary,
    };
  }

  if (relevantSummary !== null) {
    return {
      status: "clarification",
      label: "Requires Clarification",
      badgeVariant: "info",
      hasContradictoryBond: false,
      bondYears: null,
      bondRequired: null,
      noteText: relevantSummary,
    };
  }

  return {
    status: "not_disclosed",
    label: unknownLabel,
    badgeVariant: null,
    hasContradictoryBond: false,
    bondYears: null,
    bondRequired: null,
    noteText: null,
  };
}

export interface ParsedScholarshipCoverage {
  coverageTier: CoverageTier | null;
  coverageTierLabel: string | null;
  sourceExcerpt: string | null;
  tuitionLabel: string | null;
  tuitionIsFull: boolean | null;
  monthlyAllowanceAmount: number | null;
  monthlyAllowanceLabel: string | null;
  currency: string;
  coverageSummary: string | null;
  otherBenefits: string[];
  bondRequired: boolean | null;
  bondYears: number | null;
  bondSummary: string | null;
  bondStatus: BondDisplayStatus;
  hasContradictoryBond: boolean;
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
  /(?:\b(?:not(?![ \t]+only\b)|no|non|never|cannot|partial|partially|excl\w*|without|unfunded|none|except)\b|(?:can|doesn|don|won|isn|aren)'t\b)/i;
const POSITIVE_FULL_TUITION_RE = /(?:\bfull(?:y)?\b|(?<!\d)100%)/i;
const PARTIAL_TUITION_LABEL_RE = /(?:\b(?:partial|partially|not\s+fully)\b|\bnot\s+100%(?!\w))/i;
const PARTIAL_TIER_RE =
  /\b(?:partial\s+(?:scholarship|funding|sponsorship|tuition|coverage)|partially\s+(?:funded|covered)|not\s+fully\s+(?:covered|funded)|not\s+full\s+tuition|not\s+100%\s+covered|separa\s+biasiswa)\b/i;
const CONVERTIBLE_LOAN_TIER_RE =
  /\b(?:pinjaman\s+boleh\s+ubah|convertible\s+(?:education\s+)?loan|pbu)\b/i;
const BURSARY_TIER_RE = /\bdermasiswa\b/i;
const FULL_TIER_RE =
  /\b(?:full\s+(?:scholarship|sponsorship|tuition|funding|coverage)|fully\s+(?:funded|covered)|(?<!\d)100%\s+(?:tuition|fully\s+covered)|biasiswa\s+penuh)\b/gi;
const NEGATED_FULL_PREFIX_RE =
  /(?:\b(?:not(?![ \t]+only\b)|no|never|without|cannot|excludes?|excluding|except)\b|(?:can|doesn|don|won|isn|aren)'t\b)(?:[ \t]+\w+){0,3}[ \t]*$/i;

function hasAffirmativeFullTier(text: string): boolean {
  let hasAffirmative = false;
  for (const match of text.matchAll(FULL_TIER_RE)) {
    const start = match.index ?? 0;
    const prefix = text.slice(Math.max(0, start - 40), start);
    if (NEGATED_FULL_PREFIX_RE.test(prefix)) {
      return false;
    }
    hasAffirmative = true;
  }
  return hasAffirmative;
}

function normalizeCoverageTier(value: unknown): CoverageTier | null {
  if (typeof value !== "string") return null;
  const normalized = value.trim().toLowerCase();
  return Object.prototype.hasOwnProperty.call(COVERAGE_TIER_LABELS, normalized)
    ? (normalized as CoverageTier)
    : null;
}

function deriveCoverageTier(
  rawType: unknown,
  tuitionLabel: string | null,
  tuitionIsFull: boolean | null,
  summaryText: string | null,
  sourceExcerpt: string | null
): CoverageTier | null {
  const explicit = normalizeCoverageTier(rawType);
  if (explicit) return explicit;

  const combinedText = [tuitionLabel, summaryText, sourceExcerpt]
    .filter((t): t is string => Boolean(t))
    .join(" ");

  if (combinedText) {
    if (
      PARTIAL_TIER_RE.test(combinedText) ||
      (tuitionIsFull === false &&
        tuitionLabel !== null &&
        PARTIAL_TUITION_LABEL_RE.test(tuitionLabel))
    ) {
      return "partial";
    }
    if (CONVERTIBLE_LOAN_TIER_RE.test(combinedText)) return "convertible_loan";
    if (BURSARY_TIER_RE.test(combinedText)) return "bursary";
    if (tuitionIsFull === true || hasAffirmativeFullTier(combinedText)) return "full";
  }

  return tuitionIsFull === true ? "full" : null;
}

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

  // Service bond duration & requirement status (delegated to shared resolveBondPresentation)
  const bondYears = toFiniteNonNegativeNumber(raw.bond_years);
  const bondSummary = cleanText(raw.bond_summary);
  const explicitBondRequired =
    typeof raw.bond_required === "boolean" ? raw.bond_required : null;
  const resolvedBond = resolveBondPresentation(
    {
      bondRequired: explicitBondRequired,
      bondYears,
      bondSummary,
    },
    { durationFormat: "obligation", unknownLabel: "Not specified" }
  );
  const hasContradictoryBond = resolvedBond.hasContradictoryBond;
  const bondRequired = resolvedBond.bondRequired;
  const bondStatus = resolvedBond.status;
  const bondLabel = resolvedBond.label;

  const sourceExcerpt = cleanText(raw.source_excerpt);
  const explicitSummary = cleanText(raw.summary);

  // Coverage tier (explicit backend classification first, else conservative derivation from verbatim text)
  const coverageTier = deriveCoverageTier(
    raw.coverage_type,
    tuitionLabel,
    tuitionIsFull,
    explicitSummary,
    sourceExcerpt
  );
  const coverageTierLabel = coverageTier ? COVERAGE_TIER_LABELS[coverageTier] : null;

  // Coverage summary: explicit summary, synthesized from verified literal fields, or verbatim excerpt
  let coverageSummary = explicitSummary;
  if (!coverageSummary) {
    const parts: string[] = [];
    if (tuitionLabel) parts.push(`Tuition: ${tuitionLabel}`);
    if (monthlyAllowanceLabel) parts.push(`Allowance: ${monthlyAllowanceLabel}`);
    if (otherBenefits.length > 0) parts.push(otherBenefits.join(", "));
    coverageSummary = parts.length > 0 ? parts.join(" · ") : sourceExcerpt;
  }

  const notes = cleanText(raw.notes);

  return {
    coverageTier,
    coverageTierLabel,
    sourceExcerpt,
    tuitionLabel,
    tuitionIsFull,
    monthlyAllowanceAmount: numericAllowance,
    monthlyAllowanceLabel,
    currency,
    coverageSummary,
    otherBenefits,
    bondRequired,
    bondYears,
    bondSummary,
    bondStatus,
    hasContradictoryBond,
    bondLabel,
    notes,
  };
}

export function formatScholarshipDate(iso: string | null | undefined, fallback = "Not recorded"): string {
  return formatMytDate(iso, fallback);
}

export function resolveEffectiveApplicationStatus(
  sch: Pick<
    ScholarshipRead,
    "application_status" | "status" | "deadline" | "deadline_type" | "deadline_passed"
  >
): "open" | "upcoming" | "closed" | "rolling" | "unknown" {
  const explicit = (sch.application_status ?? "").toLowerCase();
  if (
    explicit === "open" ||
    explicit === "upcoming" ||
    explicit === "closed" ||
    explicit === "rolling" ||
    explicit === "unknown"
  ) {
    return explicit;
  }
  if (sch.deadline_passed || sch.status === "closed") return "closed";
  if (sch.deadline_type === "rolling") return "rolling";
  if (sch.deadline) {
    const parsed = new Date(sch.deadline);
    if (!Number.isNaN(parsed.getTime()) && parsed.getTime() < Date.now()) return "closed";
    return sch.status === "upcoming" ? "upcoming" : "open";
  }
  return sch.status === "upcoming" ? "upcoming" : "unknown";
}

export function formatDeadlineDisplay(
  sch: Pick<
    ScholarshipRead,
    "deadline" | "deadline_type" | "application_status" | "status" | "deadline_passed"
  >
): string {
  const effStatus = resolveEffectiveApplicationStatus(sch);
  if (sch.deadline) {
    return formatMytDate(sch.deadline, "Unknown deadline", { includeZone: true });
  }
  if (effStatus === "rolling" || sch.deadline_type === "rolling") {
    return "Rolling";
  }
  return "Unknown deadline";
}

export function getNormalizedStudyLevels(scholarship: ScholarshipRead): StudyLevel[] {
  const found = new Set<StudyLevel>();
  for (const raw of scholarship.study_levels ?? []) {
    if (typeof raw !== "string") continue;
    const mapped = STUDY_LEVEL_ALIAS_MAP[raw.trim().toLowerCase()];
    if (mapped) {
      found.add(mapped);
    }
  }
  return CANONICAL_STUDY_LEVELS.filter((level) => found.has(level));
}

export function formatStudyLevels(scholarship: ScholarshipRead): string {
  const levels = getNormalizedStudyLevels(scholarship);
  if (levels.length > 0) return levels.join(", ");
  const rawLevels = (scholarship.study_levels ?? []).filter(Boolean);
  return rawLevels.length > 0 ? rawLevels.join(", ") : "Not specified";
}

const SPM_TOKEN_RE = /\bspm\b/i;
const SPM_AGGREGATE_KEYS = new Set([
  "spm",
  "spm_a_count",
  "spm_as",
  "spm_result",
  "spm_results",
  "spm_grade",
  "spm_grades",
]);

function coerceSpmACountValue(raw: unknown): number | null {
  if (typeof raw === "number" && Number.isInteger(raw) && raw >= 0 && raw <= 20) {
    return raw;
  }
  if (typeof raw === "string") {
    const cleaned = raw.trim();
    if (!cleaned) return null;
    if (/^\d{1,2}$/.test(cleaned)) {
      const n = Number(cleaned);
      return n >= 0 && n <= 20 ? n : null;
    }
    const matches = [...cleaned.matchAll(/(?<!\d)(\d{1,2})\s*A(?:\+|-(?![a-zA-Z])|s)?(?![a-zA-Z]|-[a-zA-Z])/gi)];
    if (matches.length > 0) {
      const total = matches.reduce((sum, m) => sum + Number(m[1]), 0);
      return total >= 0 && total <= 20 ? total : null;
    }
  }
  return null;
}

export interface SpmGradeBreakdown {
  a_plus: number;
  a: number;
  a_minus: number;
}

function coerceSpmInt20(raw: unknown): number | null {
  if (typeof raw === "number" && Number.isInteger(raw) && raw >= 0 && raw <= 20) {
    return raw;
  }
  if (typeof raw === "string" && /^\d{1,2}$/.test(raw.trim())) {
    const n = Number(raw.trim());
    return n >= 0 && n <= 20 ? n : null;
  }
  return null;
}

function coerceSpmBreakdownObject(raw: unknown): SpmGradeBreakdown | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const rec = raw as Record<string, unknown>;
  const hasAny =
    rec.a_plus !== undefined || rec.a !== undefined || rec.a_minus !== undefined;
  if (!hasAny) return null;
  const a_plus = rec.a_plus == null ? 0 : coerceSpmInt20(rec.a_plus);
  const a = rec.a == null ? 0 : coerceSpmInt20(rec.a);
  const a_minus = rec.a_minus == null ? 0 : coerceSpmInt20(rec.a_minus);
  if (a_plus === null || a === null || a_minus === null) return null;
  if (a_plus + a + a_minus > 20) return null;
  return { a_plus, a, a_minus };
}

export function extractSpmBreakdownFromAcademicResults(
  academicResults: Record<string, unknown> | null | undefined
): SpmGradeBreakdown | null {
  if (!academicResults || typeof academicResults !== "object") return null;
  if (isExplicitSpmClear(academicResults)) return null;
  const explicit = coerceSpmBreakdownObject(academicResults.spm_grade_breakdown);
  if (explicit) return explicit;
  if (academicResults.spm_a_count != null) return null;
  const exam = typeof academicResults.exam === "string" ? academicResults.exam.trim() : "";
  const subjects = academicResults.subjects;
  if (SPM_TOKEN_RE.test(exam) && Array.isArray(subjects) && subjects.length > 0) {
    const grades = subjects
      .map((s) =>
        s && typeof s === "object" ? String((s as Record<string, unknown>).grade ?? "").trim().toUpperCase() : ""
      )
      .filter(Boolean);
    if (grades.length > 0) {
      return {
        a_plus: grades.filter((g) => g === "A+").length,
        a: grades.filter((g) => g === "A").length,
        a_minus: grades.filter((g) => g === "A-").length,
      };
    }
  }
  return null;
}

export function formatSpmBreakdownDisplay(
  breakdown: SpmGradeBreakdown | null,
  totalFallback: number | null
): string | null {
  if (breakdown) {
    const total = breakdown.a_plus + breakdown.a + breakdown.a_minus;
    const parts: string[] = [];
    if (breakdown.a_plus > 0) parts.push(`${breakdown.a_plus}A+`);
    if (breakdown.a > 0) parts.push(`${breakdown.a}A`);
    if (breakdown.a_minus > 0) parts.push(`${breakdown.a_minus}A-`);
    if (parts.length === 0) return "0 As";
    return `${parts.join(" · ")} (${total} As)`;
  }
  if (totalFallback != null) return `${totalFallback} As`;
  return null;
}

export function formatSpmRequirementValue(value: unknown): string | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const rec = value as Record<string, unknown>;
  if (typeof rec.count !== "number" || typeof rec.min_grade !== "string") return null;
  const tier = rec.min_grade.trim().toUpperCase();
  if (tier === "A+") return `${rec.count} A+`;
  if (tier === "A") return `${rec.count} A+/A`;
  if (tier === "A-") return `${rec.count} A's`;
  return null;
}

export function isExplicitSpmClear(
  academicResults: Record<string, unknown> | null | undefined
): boolean {
  if (!academicResults || typeof academicResults !== "object") return false;
  if (academicResults.spm_a_count_cleared === true) return true;
  if ("spm_a_count" in academicResults && academicResults.spm_a_count === null) {
    const isLegacyTyped =
      typeof academicResults.exam === "string" && Array.isArray(academicResults.subjects);
    return !isLegacyTyped;
  }
  return false;
}

export function extractSpmACountFromQualifications(
  qualifications:
    | Array<{
        level?: string;
        examType?: string;
        program?: string;
        gradeOrCgpa?: string;
        subjects?: Array<{ subject?: string; grade?: string }>;
      }>
    | null
    | undefined
): number | null {
  if (!Array.isArray(qualifications)) return null;
  for (const qual of qualifications) {
    if (!qual || typeof qual !== "object") continue;
    const label = `${qual.examType ?? ""} ${qual.level ?? ""} ${qual.program ?? ""}`;
    if (!SPM_TOKEN_RE.test(label)) continue;
    if (Array.isArray(qual.subjects) && qual.subjects.length > 0) {
      const grades = qual.subjects
        .map((s) => (s && typeof s.grade === "string" ? s.grade.trim() : ""))
        .filter(Boolean);
      if (grades.length > 0) {
        return grades.filter((g) => /^a[+-]?$/i.test(g)).length;
      }
    }
    const parsed = coerceSpmACountValue(qual.gradeOrCgpa);
    if (parsed !== null) return parsed;
  }
  return null;
}

export function extractSpmACountFromAcademicResults(
  academicResults: Record<string, unknown> | null | undefined
): number | null {
  if (!academicResults || typeof academicResults !== "object") return null;
  if (isExplicitSpmClear(academicResults)) return null;
  if ("spm_a_count" in academicResults && academicResults.spm_a_count !== null) {
    const explicit = coerceSpmACountValue(academicResults.spm_a_count);
    if (explicit !== null) return explicit;
  }
  const explicitBd = coerceSpmBreakdownObject(academicResults.spm_grade_breakdown);
  if (explicitBd) {
    return explicitBd.a_plus + explicitBd.a + explicitBd.a_minus;
  }
  const exam = typeof academicResults.exam === "string" ? academicResults.exam.trim() : "";
  const subjects = academicResults.subjects;
  if (SPM_TOKEN_RE.test(exam) && Array.isArray(subjects) && subjects.length > 0) {
    const grades = subjects
      .map((s) => (s && typeof s === "object" ? String((s as Record<string, unknown>).grade ?? "").trim() : ""))
      .filter(Boolean);
    if (grades.length > 0) {
      return grades.filter((g) => /^a[+-]?$/i.test(g)).length;
    }
  }
  for (const [key, val] of Object.entries(academicResults)) {
    const norm = key.trim().toLowerCase();
    if (SPM_AGGREGATE_KEYS.has(norm)) {
      const parsed = coerceSpmACountValue(val);
      if (parsed !== null) return parsed;
    }
  }
  return null;
}

export function parseSpmACountInput(raw: string): { value: number | null; error?: string } {
  if (raw.trim() === "") return { value: null };
  const num = Number(raw);
  if (!Number.isInteger(num) || num < 0 || num > 20) {
    return {
      value: null,
      error: "SPM A's count must be a whole number between 0 and 20.",
    };
  }
  return { value: num };
}

export function formatFieldsOfStudy(scholarship: ScholarshipRead): string {
  const fields = scholarship.fields_of_study ?? [];
  return fields.length > 0 ? fields.join(", ") : "All / Not specified";
}

export const CANONICAL_DESTINATIONS: readonly string[] = [
  "Malaysia",
  "United Kingdom",
  "United States",
  "Australia",
  "Singapore",
  "Japan",
  "South Korea",
  "Germany",
  "France",
  "New Zealand",
  "Overseas",
];

const DESTINATION_ALIAS_MAP = new Map<string, string>([
  ["malaysia", "Malaysia"],
  ["local", "Malaysia"],
  ["uk", "United Kingdom"],
  ["u.k.", "United Kingdom"],
  ["u.k", "United Kingdom"],
  ["united kingdom", "United Kingdom"],
  ["us", "United States"],
  ["u.s.", "United States"],
  ["u.s", "United States"],
  ["usa", "United States"],
  ["u.s.a.", "United States"],
  ["u.s.a", "United States"],
  ["united states", "United States"],
  ["australia", "Australia"],
  ["singapore", "Singapore"],
  ["japan", "Japan"],
  ["south korea", "South Korea"],
  ["korea", "South Korea"],
  ["germany", "Germany"],
  ["france", "France"],
  ["new zealand", "New Zealand"],
  ["overseas", "Overseas"],
  ["global", "Overseas"],
]);

export function normalizeDestinationLabel(raw: string | null | undefined): string {
  if (typeof raw !== "string") return "";
  const cleaned = raw.trim();
  if (!cleaned) return "";
  return DESTINATION_ALIAS_MAP.get(cleaned.toLowerCase()) ?? cleaned;
}

export function matchesStudyDestination(
  destinations: string[] | null | undefined,
  requested: string
): boolean {
  const needle = normalizeDestinationLabel(requested).toLowerCase();
  if (!needle || needle === "all") return true;
  const normalizedList = (destinations ?? [])
    .map((d) => normalizeDestinationLabel(d).toLowerCase())
    .filter(Boolean);
  if (needle === "overseas") {
    return normalizedList.some((d) => d !== "malaysia");
  }
  return normalizedList.some((d) => d === needle || d.includes(needle));
}

/**
 * Allow only valid http(s) external URLs in anchor hrefs to block javascript:/data: XSS schemes.
 */
export function sanitizeExternalPortalUrl(raw: string | null | undefined): string | null {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === "https:" || parsed.protocol === "http:") {
      return trimmed;
    }
  } catch {
    return null;
  }
  return null;
}
