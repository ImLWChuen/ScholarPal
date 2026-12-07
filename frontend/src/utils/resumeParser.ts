import { StudyLevel } from "../types";
import type {
  AcademicQualificationItem,
  AcademicSubjectGrade,
  LeadershipHighlightItem,
  QualificationLevel,
} from "./profileMedia";

/* ------------------------------------------------------------------ */
/* Public types                                                        */
/* ------------------------------------------------------------------ */

export type ResumeFieldKey =
  | "firstName"
  | "lastName"
  | "email"
  | "secondaryEmail"
  | "phoneCountryCode"
  | "phone"
  | "dateOfBirth"
  | "portfolioUrl"
  | "nationality"
  | "citizenship"
  | "stateOfOrigin"
  | "residentialAddress"
  | "studyLevel"
  | "enrollmentStatus"
  | "fieldOfStudy"
  | "intendedField"
  | "institution"
  | "cgpa"
  | "graduationYear";

export type Confidence = "high" | "medium" | "low";

export interface ParsedField {
  key: ResumeFieldKey;
  label: string;
  value: string;
  confidence: Confidence;
  /** Short snippet of the source text the value was derived from. */
  source: string;
}

export interface ParsedResume {
  fields: ParsedField[];
  qualifications: AcademicQualificationItem[];
  leadership: LeadershipHighlightItem[];
  /** Number of distinct pieces of information detected. */
  detectedCount: number;
}

export interface ParseOptions {
  /** Injected for deterministic tests. */
  now?: Date;
}

export const FIELD_LABELS: Record<ResumeFieldKey, string> = {
  firstName: "First Name",
  lastName: "Last Name",
  email: "Primary Email",
  secondaryEmail: "Secondary Email",
  phoneCountryCode: "Phone Country Code",
  phone: "Mobile Phone",
  dateOfBirth: "Date of Birth",
  portfolioUrl: "Portfolio / LinkedIn",
  nationality: "Nationality",
  citizenship: "Citizenship",
  stateOfOrigin: "State / Region of Origin",
  residentialAddress: "Residential Address",
  studyLevel: "Current Study Level",
  enrollmentStatus: "Enrollment Status",
  fieldOfStudy: "Current Field of Study",
  intendedField: "Target Scholarship Major",
  institution: "Current Institution",
  cgpa: "Current CGPA",
  graduationYear: "Expected Graduation",
};

/* ------------------------------------------------------------------ */
/* Reference data                                                      */
/* ------------------------------------------------------------------ */

const MALAYSIAN_STATES: { name: string; aliases: string[] }[] = [
  { name: "Johor", aliases: ["johor", "johor bahru", "skudai", "iskandar puteri", "batu pahat", "muar"] },
  { name: "Kedah", aliases: ["kedah", "alor setar", "sungai petani", "kulim", "langkawi"] },
  { name: "Kelantan", aliases: ["kelantan", "kota bharu"] },
  { name: "Melaka", aliases: ["melaka", "malacca"] },
  { name: "Negeri Sembilan", aliases: ["negeri sembilan", "seremban", "nilai"] },
  { name: "Pahang", aliases: ["pahang", "kuantan", "temerloh"] },
  { name: "Perak", aliases: ["perak", "ipoh", "taiping", "manjung"] },
  { name: "Perlis", aliases: ["perlis", "kangar"] },
  { name: "Pulau Pinang", aliases: ["pulau pinang", "penang", "george town", "georgetown", "bayan lepas", "butterworth"] },
  { name: "Sabah", aliases: ["sabah", "kota kinabalu", "sandakan", "tawau"] },
  { name: "Sarawak", aliases: ["sarawak", "kuching", "miri", "sibu", "bintulu"] },
  { name: "Selangor", aliases: ["selangor", "shah alam", "petaling jaya", "subang jaya", "klang", "kajang", "puchong", "cyberjaya", "rawang"] },
  { name: "Terengganu", aliases: ["terengganu", "kuala terengganu", "kemaman"] },
  { name: "W.P. Kuala Lumpur", aliases: ["kuala lumpur", "wilayah persekutuan kuala lumpur", "w.p. kuala lumpur", "wp kuala lumpur", "kl"] },
  { name: "W.P. Labuan", aliases: ["labuan"] },
  { name: "W.P. Putrajaya", aliases: ["putrajaya"] },
];

const NATIONALITY_MAP: { option: string; terms: RegExp }[] = [
  { option: "Malaysian", terms: /\b(malaysian|warganegara malaysia|malaysia)\b/i },
  { option: "Singaporean", terms: /\b(singaporean|singapore)\b/i },
  { option: "Indonesian", terms: /\b(indonesian|indonesia)\b/i },
  { option: "Bruneian", terms: /\b(bruneian|brunei)\b/i },
  { option: "Chinese", terms: /\b(chinese|china|prc)\b/i },
  { option: "Indian", terms: /\b(indian|india)\b/i },
  { option: "Bangladeshi", terms: /\b(bangladeshi|bangladesh)\b/i },
  { option: "Pakistani", terms: /\b(pakistani|pakistan)\b/i },
  { option: "British", terms: /\b(british|united kingdom|\buk\b)\b/i },
  { option: "Australian", terms: /\b(australian|australia)\b/i },
  { option: "American", terms: /\b(american|united states|\busa\b)\b/i },
];

const PHONE_CODES = ["+673", "+880", "+60", "+65", "+62", "+86", "+91", "+92", "+44", "+61", "+1"];

const INSTITUTION_RE =
  /\b(universiti|university|college|kolej|institut|institute|politeknik|polytechnic|school|sekolah|akademi|academy|smk|sma|sjk|matriculation|kmpk|kmns|maktab)\b/i;

const MONTHS: Record<string, number> = {
  jan: 1, january: 1, feb: 2, february: 2, mar: 3, march: 3, apr: 4, april: 4,
  may: 5, jun: 6, june: 6, jul: 7, july: 7, aug: 8, august: 8, sep: 9, sept: 9,
  september: 9, oct: 10, october: 10, nov: 11, november: 11, dec: 12, december: 12,
};

const SUBJECT_RE =
  /\b(mathematics?|matematik|additional math\w*|add\.? math\w*|bahasa|english|science|sains|physics|fizik|chemistry|kimia|biology|biologi|history|sejarah|moral|islamic|pendidikan|geography|geografi|accounts?|prinsip|economics?|ekonomi|business|computer|ict|art|seni|literature|muet|further math\w*|pure math\w*)\b/i;

const GRADE_RE = "A\\+|A-|A\\*|A|B\\+|B-|B|C\\+|C-|C|D\\+|D|E|G|TH|F|U";

/* ------------------------------------------------------------------ */
/* Section detection                                                   */
/* ------------------------------------------------------------------ */

type SectionName =
  | "header"
  | "education"
  | "leadership"
  | "awards"
  | "experience"
  | "skills"
  | "personal"
  | "other";

const HEADING_PATTERNS: { name: SectionName; re: RegExp }[] = [
  { name: "education", re: /^(education(al)?( background| history| qualifications?)?|academic( background| qualifications?| history| records?)?|qualifications?|pendidikan)$/i },
  { name: "leadership", re: /^(leadership( (&|and) (activities|involvement|awards?))?( experience| roles?)?|co-?curricular( activities)?|extra-?curricular( activities)?|activities( (&|and) (leadership|societies))?|volunteer(ing)?( experience)?|community( service| involvement)?|societies|involvement|kokurikulum)$/i },
  { name: "awards", re: /^(awards?|honou?rs?( (&|and) awards?)?|achievements?|scholarships?|accomplishments?|recognition)$/i },
  { name: "experience", re: /^(work experience|professional experience|experience|employment( history)?|internships?|projects?|research( experience)?)$/i },
  { name: "skills", re: /^(skills?|technical skills?|languages?|certifications?|competenc(y|ies))$/i },
  { name: "personal", re: /^(personal( details| information| particulars| profile)?|profile|about me|contact( details| information)?|biodata|summary|objective)$/i },
];

function detectHeading(line: string): SectionName | null {
  const cleaned = line.replace(/[:\-–—_=*#]+$/g, "").replace(/^[#*\-–—_=\s]+/, "").trim();
  if (!cleaned || cleaned.length > 42) return null;
  for (const { name, re } of HEADING_PATTERNS) {
    if (re.test(cleaned)) return name;
  }
  return null;
}

interface Section {
  name: SectionName;
  lines: string[];
}

function splitSections(lines: string[]): Section[] {
  const sections: Section[] = [{ name: "header", lines: [] }];
  for (const line of lines) {
    const heading = detectHeading(line);
    if (heading) {
      sections.push({ name: heading, lines: [] });
    } else {
      sections[sections.length - 1].lines.push(line);
    }
  }
  return sections;
}

/* ------------------------------------------------------------------ */
/* Small helpers                                                       */
/* ------------------------------------------------------------------ */

function snippet(s: string, max = 70): string {
  const t = s.replace(/\s+/g, " ").trim();
  return t.length > max ? `${t.slice(0, max - 1)}…` : t;
}

function titleCase(s: string): string {
  return s
    .toLowerCase()
    .replace(/\b([a-z])/g, (m) => m.toUpperCase())
    .replace(/\b(Of|And|In|For|The)\b/g, (m) => m.toLowerCase())
    .replace(/^(of|and|in|for|the)\b/, (m) => m.toUpperCase());
}

function isMostlyUpper(s: string): boolean {
  const letters = s.replace(/[^A-Za-z]/g, "");
  return letters.length > 3 && letters === letters.toUpperCase();
}

function labeled(text: string, labels: string[]): { value: string; line: string } | null {
  const re = new RegExp(`(?:^|\\n)\\s*(?:${labels.join("|")})\\s*[:\\-–]\\s*([^\\n]+)`, "i");
  const m = text.match(re);
  if (!m) return null;
  return { value: m[1].trim(), line: m[0].trim() };
}

function toIsoDate(y: number, m: number, d: number): string | null {
  if (y < 1950 || y > 2100 || m < 1 || m > 12 || d < 1 || d > 31) return null;
  const dt = new Date(Date.UTC(y, m - 1, d));
  if (dt.getUTCFullYear() !== y || dt.getUTCMonth() !== m - 1 || dt.getUTCDate() !== d) return null;
  return `${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
}

export function parseDateToIso(raw: string): string | null {
  const s = raw.trim();
  let m = s.match(/\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b/);
  if (m) return toIsoDate(+m[1], +m[2], +m[3]);
  m = s.match(/\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})\b/);
  if (m) return toIsoDate(+m[3], +m[2], +m[1]); // dd/mm/yyyy (Malaysian convention)
  m = s.match(/\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})\b/);
  if (m && MONTHS[m[2].toLowerCase()]) return toIsoDate(+m[3], MONTHS[m[2].toLowerCase()], +m[1]);
  m = s.match(/\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b/);
  if (m && MONTHS[m[1].toLowerCase()]) return toIsoDate(+m[3], MONTHS[m[1].toLowerCase()], +m[2]);
  return null;
}

/* ------------------------------------------------------------------ */
/* Contact extraction                                                  */
/* ------------------------------------------------------------------ */

const EMAIL_RE = /[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/gi;

export function normalizePhone(raw: string): { code: string; digits: string } | null {
  const trimmed = raw.trim();
  const compact = trimmed.replace(/[\s().-]/g, "");
  if (compact.startsWith("+")) {
    const code = [...PHONE_CODES].sort((a, b) => b.length - a.length).find((c) => compact.startsWith(c));
    if (!code) return null;
    const digits = compact.slice(code.length).replace(/^0+/, "").replace(/\D/g, "");
    return digits.length >= 7 && digits.length <= 11 ? { code, digits } : null;
  }
  const digitsOnly = compact.replace(/\D/g, "");
  if (/^60\d{8,10}$/.test(digitsOnly)) return { code: "+60", digits: digitsOnly.slice(2) };
  if (/^0\d{8,10}$/.test(digitsOnly)) return { code: "+60", digits: digitsOnly.slice(1) };
  return null;
}

function extractPhone(text: string): { code: string; digits: string; source: string; high: boolean } | null {
  const lab = text.match(
    /(?:phone|tel(?:ephone)?|mobile|hp|h\/p|contact(?: no\.?| number)?|whatsapp|handphone)\s*(?:no\.?|number)?\s*[:\-–]?\s*(\+?[\d][\d\s().-]{7,17}\d)/i
  );
  if (lab) {
    const n = normalizePhone(lab[1]);
    if (n) return { ...n, source: lab[0], high: true };
  }
  const intl = text.match(/\+\d{1,3}[\s.-]?\(?\d{1,4}\)?[\s.-]?\d{3,4}[\s.-]?\d{3,5}/);
  if (intl) {
    const n = normalizePhone(intl[0]);
    if (n) return { ...n, source: intl[0], high: false };
  }
  const my = text.match(/\b0\d{1,2}[\s-]?\d{3,4}[\s-]?\d{4}\b/);
  if (my) {
    const n = normalizePhone(my[0]);
    if (n) return { ...n, source: my[0], high: false };
  }
  return null;
}

function extractLink(text: string): string | null {
  const linkedin = text.match(/(?:https?:\/\/)?(?:[a-z]{2,3}\.)?linkedin\.com\/in\/[A-Za-z0-9_%-]+\/?/i);
  const github = text.match(/(?:https?:\/\/)?(?:www\.)?github\.com\/[A-Za-z0-9_-]+\/?/i);
  const site = text.match(/(?:portfolio|website|web|blog)\s*[:\-–]\s*((?:https?:\/\/)?[a-z0-9.-]+\.[a-z]{2,}[^\s]*)/i);
  const pick = linkedin?.[0] ?? site?.[1] ?? github?.[0] ?? null;
  if (!pick) return null;
  return /^https?:\/\//i.test(pick) ? pick : `https://${pick}`;
}

/* ------------------------------------------------------------------ */
/* Name                                                                */
/* ------------------------------------------------------------------ */

const NON_NAME_WORDS =
  /\b(resume|curriculum|vitae|cv|profile|contact|email|e-mail|education|objective|summary|personal|details|phone|address|page|university|universiti|college|bachelor|diploma|student|applicant|scholarship|application|form|skills|experience)\b/i;

function extractName(
  text: string,
  headerLines: string[],
  allowUnlabeled: boolean
): { first: string; last: string; source: string; high: boolean } | null {
  const lab = labeled(text, ["full name", "name", "nama", "applicant name", "candidate name"]);
  let candidate = lab?.value.replace(/\s{2,}.*$/, "").trim();
  const high = Boolean(candidate);

  if (!candidate && allowUnlabeled) {
    const particle = /^(bin|binti|bt|b\.|a\/l|a\/p|van|de|al|el|von|di|da|der|bte)$/i;
    for (const line of headerLines.slice(0, 5)) {
      const cleaned = line.replace(/[|•·].*$/, "").trim();
      const words = cleaned.split(/\s+/);
      const properCase = words.every((w) => particle.test(w) || /^[A-Z]/.test(w));
      if (
        cleaned &&
        properCase &&
        !cleaned.includes("@") &&
        !/\d/.test(cleaned) &&
        !NON_NAME_WORDS.test(cleaned) &&
        /^[A-Za-z][A-Za-z'’.\-\s]+$/.test(cleaned) &&
        words.length >= 2 &&
        words.length <= 6
      ) {
        candidate = cleaned;
        break;
      }
    }
  }
  if (!candidate) return null;
  if (!/^[A-Za-z][A-Za-z'’.\-\s]+$/.test(candidate)) return null;

  const parts = candidate.split(/\s+/);
  return {
    first: parts[0],
    last: parts.slice(1).join(" "),
    source: lab?.line ?? candidate,
    high,
  };
}

/* ------------------------------------------------------------------ */
/* Education                                                           */
/* ------------------------------------------------------------------ */

function detectLevel(s: string): QualificationLevel | null {
  if (/\b(ph\.?d|doctor(ate)?|doctor of philosophy|dphil)\b/i.test(s)) return "PhD";
  if (/\b(master'?s?|msc|m\.sc|mba|meng|m\.eng|mphil|sarjana(?! muda)|postgraduate)\b/i.test(s)) return "Master";
  if (/\b(bachelor'?s?|bsc|b\.sc|beng|b\.eng|b\.a\.?|ba\s*\(hons\)|\(hons\)|degree|sarjana muda|undergraduate)\b/i.test(s)) return "Degree";
  if (/\b(diploma)\b/i.test(s)) return "Diploma";
  if (/\b(foundation|matriculation|stpm|a-?\s?levels?|pre-?u|asasi|pra-?u|kmpk|kmns|stam|ib diploma|cambridge a)\b/i.test(s)) return "Foundation";
  if (/\b(spm|smk|sekolah menengah|high school|o-?\s?levels?|igcse|uec|secondary school|sijil pelajaran)\b/i.test(s)) return "High School";
  return null;
}

const DATE_RANGE_RE =
  /((?:[A-Za-z]{3,9}\.?\s+)?(?:19|20)\d{2})\s*(?:[-–—]|to|until)\s*((?:[A-Za-z]{3,9}\.?\s+)?(?:(?:19|20)\d{2})|present|current|now|ongoing|expected|in progress)/i;

function yearOf(s: string): number | null {
  const m = s.match(/(19|20)\d{2}/);
  return m ? +m[0] : null;
}

const TRAILING_MONTH_RE =
  /\s+(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?$/i;

const TRAILING_LOCATION_RE =
  /\s+(?:penang|pulau pinang|kuala lumpur|putrajaya|labuan|selangor|johor(?: bahru)?|kedah|kelantan|melaka|negeri sembilan|pahang|perak|perlis|sabah|sarawak|terengganu)$/i;

const KEEP_ACRONYMS = new Set([
  "SMK", "SMA", "SJK", "SMJK", "MRSM", "USM", "UM", "UTM", "UPM", "UKM",
  "UITM", "IIUM", "UIAM", "MMU", "UTAR", "UTP", "UNITEN", "UNIMAS", "UMS",
  "TAR", "UMT", "KMPK", "KMNS", "KMK", "KMPP", "SPM", "STPM", "MUET",
]);

function normalizeInstitutionCase(s: string): string {
  return s
    .split(/\s+/)
    .map((word) => {
      const upper = word.toUpperCase();
      if (KEEP_ACRONYMS.has(upper)) return upper;
      if (word.length >= 3 && word === upper) {
        return word[0] + word.slice(1).toLowerCase();
      }
      return word;
    })
    .join(" ");
}

function extractProgram(line: string): string | null {
  const stripped = line.replace(/\((?:hons|honours?)\)/gi, " ");
  const m =
    stripped.match(
      /\b(?:bachelor'?s?|master'?s?|doctor(?:ate)?|diploma|foundation|sarjana(?: muda)?|b\.?sc\.?|m\.?sc\.?|b\.?eng\.?|m\.?eng\.?|b\.?a\.?|m\.?a\.?|mba)\b[^\n,;|]*?\b(?:of|in|dalam)\s+([A-Za-z][A-Za-z&/\-\s]{2,60})/i
    ) ||
    stripped.match(/\b(?:b\.?sc\.?|b\.?eng\.?|m\.?sc\.?|m\.?eng\.?)\s*(?:\([^)]*\))?\s+([A-Z][A-Za-z&/\-\s]{3,50})/);
  if (!m) return null;
  const cleaned = m[1]
    .split(/\s{2,}|\s[|•–—-]\s|\s(?:at|from|@)\s|,|\(|\d/i)[0]
    .replace(/\s+(?:universiti|university|college|institute)\b.*$/i, "")
    .trim()
    .replace(TRAILING_MONTH_RE, "")
    .trim();
  if (cleaned.length < 3) return null;
  return isMostlyUpper(cleaned) ? titleCase(cleaned) : cleaned;
}

function extractInstitution(line: string): string | null {
  const m = line.match(
    /((?:universiti|university|kolej|college|institut|institute|politeknik|polytechnic|akademi|academy|maktab|sekolah menengah|smk|sma)\b[A-Za-z0-9&'’.\- ]{2,60}|[A-Z][A-Za-z&'’.\-]+(?:\s+[A-Za-z&'’.\-]+){0,5}\s+(?:university|college|institute|polytechnic|academy|school))/i
  );
  if (!m) return null;
  let cleaned = m[1]
    .split(/\s[|•–—]\s|,|\(|\d{4}|\s{2,}/)[0]
    .replace(/\s+(?:bachelor|diploma|master|bsc|degree)\b.*$/i, "")
    .trim();

  // Strip trailing city/state appended from two-column resume headers (e.g. "USM Penang", "Kolej Matrikulasi Kedah Kedah")
  const locMatch = cleaned.match(TRAILING_LOCATION_RE);
  if (locMatch) {
    const withoutLoc = cleaned.slice(0, cleaned.length - locMatch[0].length).trim();
    const locWord = locMatch[0].trim().toLowerCase();
    const isDuplicate = withoutLoc.toLowerCase().endsWith(locWord);
    const isPartOfName = /\b(?:universiti|university|kolej matrikulasi|politeknik|of)\s*$/i.test(
      withoutLoc
    );
    if (withoutLoc.length >= 4 && (isDuplicate || !isPartOfName)) {
      cleaned = withoutLoc;
    }
  }

  if (cleaned.length < 4) return null;
  return normalizeInstitutionCase(cleaned);
}

function extractGradeLine(block: string): string | null {
  const cgpa = block.match(/\b(?:cgpa|gpa|cumulative)\b[^\d\n]{0,12}([0-4](?:\.\d{1,2})?)\s*(?:\/\s*([\d.]+))?/i);
  if (cgpa && (!cgpa[2] || Number(cgpa[2]) === 4 || Number(cgpa[2]) === 4.0)) {
    const v = Number(cgpa[1]);
    if (v >= 0 && v <= 4) return v.toFixed(2);
  }
  return null;
}

function extractSpmSummary(block: string): string | null {
  const m = block.match(/\b(\d{1,2})\s?A\+?[,\s]*(\d{1,2}\s?A-?)?(?:[,\s]*(\d{1,2}\s?B\+?))?/);
  if (m && /spm|stpm|result|grade|uec/i.test(block)) return m[0].replace(/\s+/g, " ").trim();
  const stpm = block.match(/\bpngk\b[^\d\n]{0,8}([0-4]\.\d{1,2})/i);
  return stpm ? `PNGK ${stpm[1]}` : null;
}

function extractSubjects(lines: string[]): AcademicSubjectGrade[] {
  const out: AcademicSubjectGrade[] = [];
  const seen = new Set<string>();
  const re = new RegExp(`^[•\\-*\\s]*([A-Za-z][A-Za-z .&()/'’-]{2,42}?)\\s*[:\\-–—]\\s*(${GRADE_RE}|(?:band\\s*)?\\d{1,3}(?:\\.\\d)?)\\s*$`, "i");
  for (const line of lines) {
    const m = line.trim().match(re);
    if (!m) continue;
    const subject = m[1].trim();
    if (!SUBJECT_RE.test(subject)) continue;
    const grade = m[2].toUpperCase().replace(/^BAND\s*/, "").trim();
    const key = subject.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({ subject: isMostlyUpper(subject) ? titleCase(subject) : subject, grade });
  }
  return out;
}

interface RawEdu {
  lines: string[];
  level: QualificationLevel | null;
  institution: string;
  program: string;
  period: string;
  startYear: number | null;
  endYear: number | null;
  ongoingMarker: boolean;
}

function buildEducationEntries(lines: string[]): RawEdu[] {
  const entries: RawEdu[] = [];
  let cur: RawEdu | null = null;

  const fresh = (): RawEdu => ({
    lines: [],
    level: null,
    institution: "",
    program: "",
    period: "",
    startYear: null,
    endYear: null,
    ongoingMarker: false,
  });

  const flush = () => {
    if (cur && (cur.level || cur.institution)) entries.push(cur);
    cur = null;
  };

  for (const rawLine of lines) {
    const line = rawLine.replace(/^[•\-*\s]+/, "").trim();
    if (!line) continue;

    const hasInst = INSTITUTION_RE.test(line) && Boolean(extractInstitution(line));
    const level = detectLevel(line);
    const isBullet = /^[•\-*]/.test(rawLine.trim());

    // Start a new entry when a new institution appears, or a new level on a non-bullet line.
    const needNew =
      !cur ||
      (!isBullet && hasInst && cur.institution && extractInstitution(line) !== cur.institution) ||
      (!isBullet && level && cur.level && level !== cur.level && cur.institution);

    if (needNew) {
      flush();
      cur = fresh();
    }
    const entry = cur as RawEdu;
    entry.lines.push(line);

    if (level && !entry.level) entry.level = level;
    if (hasInst && !entry.institution) entry.institution = extractInstitution(line) ?? "";
    if (!entry.program && level && level !== "High School") {
      entry.program = extractProgram(line) ?? "";
    }

    const range = line.match(DATE_RANGE_RE);
    if (range && !entry.period) {
      entry.period = `${range[1].trim()} – ${range[2].trim()}`.replace(/\s+/g, " ");
      entry.startYear = yearOf(range[1]);
      entry.endYear = /present|current|now|ongoing|in progress|expected/i.test(range[2])
        ? null
        : yearOf(range[2]);
      if (/present|current|now|ongoing|in progress/i.test(range[2])) entry.ongoingMarker = true;
    } else if (!entry.period) {
      const exp = line.match(/\b(?:expected|exp\.?|anticipated|graduating|graduation)[^\d\n]{0,18}((?:[A-Za-z]{3,9}\.?\s+)?(?:20\d{2}))/i);
      if (exp) {
        entry.period = `Expected ${exp[1].trim()}`;
        entry.endYear = yearOf(exp[1]);
        entry.ongoingMarker = true;
      } else {
        const single = line.match(/\b(?:class of|graduated|completed|year)\s*:?\s*((?:19|20)\d{2})\b/i);
        if (single) {
          entry.period = single[1];
          entry.endYear = +single[1];
        }
      }
    }
    if (/\b(expected|anticipated|in progress|currently|ongoing|present)\b/i.test(line)) {
      entry.ongoingMarker = true;
    }
  }
  flush();
  return entries;
}

/* ------------------------------------------------------------------ */
/* Leadership / co-curricular                                          */
/* ------------------------------------------------------------------ */

const LEAD_ROLE_RE =
  /\b(president|vice[- ]president|chair(?:man|person)?|secretary|treasurer|captain|co-?founder|founder|director|head of|team lead(?:er)?|leader|coordinator|committee|ambassador|mentor|volunteer|representative|dean'?s list|hackathon|finalist|champion|winner|medal|award|scholar|competition|olympiad|debate|club|society)\b/i;

function buildLeadership(sections: Section[], allLines: string[]): LeadershipHighlightItem[] {
  const target = sections.filter((s) => s.name === "leadership" || s.name === "awards");
  const sourceLines = target.length > 0 ? target.flatMap((s) => s.lines) : [];
  const items: LeadershipHighlightItem[] = [];
  let seq = 0;
  const mk = (title: string, organization: string, period: string, bullets: string[]): LeadershipHighlightItem => ({
    id: `lead-doc-${Date.now()}-${seq++}`,
    title: title.slice(0, 90),
    organization: organization.slice(0, 80),
    period,
    formattedDetails: bullets.map((b) => `• ${b}`).join("\n"),
  });

  if (sourceLines.length > 0) {
    let current: { title: string; org: string; period: string; bullets: string[] } | null = null;
    const push = () => {
      if (current && current.title) items.push(mk(current.title, current.org, current.period, current.bullets));
      current = null;
    };
    for (const raw of sourceLines) {
      const line = raw.trim();
      if (!line) continue;
      const isBullet = /^[•\-*·▪]/.test(line);
      const text = line.replace(/^[•\-*·▪\s]+/, "").trim();
      if (isBullet && current) {
        (current as { bullets: string[] }).bullets.push(text.slice(0, 200));
        continue;
      }
      push();
      const range = text.match(DATE_RANGE_RE);
      const yearOnly = !range ? text.match(/\b(20\d{2}|19\d{2})\b/) : null;
      const period = range ? `${range[1].trim()} – ${range[2].trim()}` : yearOnly ? yearOnly[1] : "";
      const withoutDate = text.replace(DATE_RANGE_RE, "").replace(/\((?:19|20)\d{2}\)/, "").trim();
      const parts = withoutDate.split(/\s+(?:at|@)\s+|\s[|–—-]\s|,\s(?=[A-Z])/);
      current = {
        title: (parts[0] || withoutDate).replace(/[,:;\s]+$/g, ""),
        org: parts.slice(1).join(", ").replace(/[,:;\s]+$/g, ""),
        period,
        bullets: [],
      };
    }
    push();
  } else {
    for (const raw of allLines) {
      const line = raw.replace(/^[•\-*·▪\s]+/, "").trim();
      if (line.length < 8 || line.length > 120) continue;
      if (/^(?:dean'?s list|hackathon|president|vice[- ]president|captain|founder|co-?founder|champion|winner|finalist)/i.test(line) || (LEAD_ROLE_RE.test(line) && /\b(20\d{2})\b/.test(line) && !/@/.test(line))) {
        const range = line.match(DATE_RANGE_RE);
        const yr = line.match(/\b(20\d{2}|19\d{2})\b/);
        const withoutDate = line.replace(DATE_RANGE_RE, "").replace(/\((?:19|20)\d{2}\)/, "").trim();
        const parts = withoutDate.split(/\s+(?:at|@)\s+|\s[|–—-]\s/);
        items.push(
          mk(
            parts[0].replace(/[,:;\s]+$/g, ""),
            parts.slice(1).join(", "),
            range ? `${range[1].trim()} – ${range[2].trim()}` : yr?.[1] ?? "",
            []
          )
        );
      }
    }
  }

  const seen = new Set<string>();
  return items
    .filter((it) => {
      const k = it.title.toLowerCase();
      if (k.length < 3 || seen.has(k)) return false;
      seen.add(k);
      return true;
    })
    .slice(0, 8);
}

/* ------------------------------------------------------------------ */
/* Main entry point                                                    */
/* ------------------------------------------------------------------ */

export function parseResumeText(rawText: string, options: ParseOptions = {}): ParsedResume {
  const now = options.now ?? new Date();
  const thisYear = now.getFullYear();
  const text = rawText.replace(/\r\n?/g, "\n");
  const lines = text
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);

  const fields: ParsedField[] = [];
  const add = (key: ResumeFieldKey, value: string, confidence: Confidence, source: string) => {
    const v = value.trim();
    if (!v || fields.some((f) => f.key === key)) return;
    fields.push({ key, label: FIELD_LABELS[key], value: v, confidence, source: snippet(source) });
  };

  const sections = splitSections(lines);
  const header = sections[0];
  const eduSections = sections.filter((s) => s.name === "education");

  /* ---- Name ---- */
  const hasResumeSignals =
    (text.match(EMAIL_RE) ?? []).length > 0 ||
    Boolean(extractPhone(text)) ||
    eduSections.length > 0;
  const name = extractName(text, header.lines.length ? header.lines : lines, hasResumeSignals);
  if (name) {
    add("firstName", name.first, name.high ? "high" : "medium", name.source);
    if (name.last) add("lastName", name.last, name.high ? "high" : "medium", name.source);
  }

  /* ---- Emails ---- */
  const emails = Array.from(new Set((text.match(EMAIL_RE) ?? []).map((e) => e.toLowerCase())));
  if (emails[0]) add("email", emails[0], "high", emails[0]);
  if (emails[1]) add("secondaryEmail", emails[1], "medium", emails[1]);

  /* ---- Phone ---- */
  const phone = extractPhone(text);
  if (phone) {
    add("phoneCountryCode", phone.code, phone.high ? "high" : "medium", phone.source);
    add("phone", phone.digits, phone.high ? "high" : "medium", phone.source);
  }

  /* ---- Link ---- */
  const link = extractLink(text);
  if (link) add("portfolioUrl", link, "high", link);

  /* ---- Date of birth ---- */
  const dobLabel = labeled(text, ["date of birth", "d\\.o\\.b\\.?", "dob", "born", "tarikh lahir"]);
  if (dobLabel) {
    const iso = parseDateToIso(dobLabel.value);
    if (iso) add("dateOfBirth", iso, "high", dobLabel.line);
  }

  /* ---- Nationality / citizenship ---- */
  const natLabel = labeled(text, ["nationality", "kewarganegaraan"]);
  const citLabel = labeled(text, ["citizenship", "citizen"]);
  const matchNationality = (s: string) => NATIONALITY_MAP.find((n) => n.terms.test(s))?.option;

  let nationality = natLabel ? matchNationality(natLabel.value) : undefined;
  let natConf: Confidence = "high";
  let natSource = natLabel?.line ?? "";
  if (!nationality && citLabel) {
    nationality = matchNationality(citLabel.value);
    natSource = citLabel.line;
  }
  if (!nationality) {
    const head = lines.slice(0, 14).join("\n");
    const hit = NATIONALITY_MAP.find((n) => /^(Malaysian|Singaporean|Indonesian|Bruneian)$/.test(n.option) && new RegExp(`\\b${n.option}\\b`, "i").test(head));
    if (hit) {
      nationality = hit.option;
      natConf = "medium";
      natSource = hit.option;
    }
  }
  if (nationality) add("nationality", nationality, natConf, natSource);

  const wholeText = text;
  if (citLabel) {
    const v = citLabel.value;
    if (/permanent resident|\bpr\b/i.test(v)) add("citizenship", "Malaysian Permanent Resident", "high", citLabel.line);
    else if (/international|foreign|non-?malaysian/i.test(v)) add("citizenship", "International Student", "high", citLabel.line);
    else if (/singapore/i.test(v)) add("citizenship", "Singaporean Citizen", "high", citLabel.line);
    else if (/malaysia/i.test(v)) add("citizenship", "Malaysian Citizen", "high", citLabel.line);
  } else if (/permanent resident/i.test(wholeText) && nationality === "Malaysian") {
    add("citizenship", "Malaysian Permanent Resident", "medium", "Permanent resident");
  } else if (nationality === "Malaysian") {
    add("citizenship", "Malaysian Citizen", "medium", natSource);
  }

  /* ---- Address & state ---- */
  const addrLabel = text.match(/(?:^|\n)\s*(?:residential address|home address|permanent address|correspondence address|mailing address|address|alamat)\s*[:\-–]\s*([^\n]+(?:\n(?![A-Za-z ]{2,24}\s*[:\-–])[^\n]+){0,2})/i);
  let addressText = addrLabel ? addrLabel[1].replace(/\n/g, ", ").replace(/\s+/g, " ").trim() : "";
  if (!addressText) {
    const idx = lines.findIndex((l) => /\b\d{5}\b/.test(l) && MALAYSIAN_STATES.some((s) => s.aliases.some((a) => new RegExp(`\\b${a}\\b`, "i").test(l))));
    if (idx >= 0) {
      const prev = lines[idx - 1] && /\b(jalan|jln|lorong|persiaran|lebuh|taman|lot|blok|no\.?\s*\d|kampung|apartment|residensi|bandar)\b/i.test(lines[idx - 1]) ? `${lines[idx - 1]}, ` : "";
      addressText = `${prev}${lines[idx]}`.replace(/\s+/g, " ");
    }
  }
  if (addressText) add("residentialAddress", addressText, addrLabel ? "high" : "medium", addressText);

  const stateLabel = labeled(text, ["state of origin", "hometown", "home town", "home state", "place of origin", "negeri asal", "state"]);
  const findState = (s: string) =>
    MALAYSIAN_STATES.find((st) => st.aliases.some((a) => new RegExp(`(^|[^a-z])${a.replace(/\./g, "\\.")}([^a-z]|$)`, "i").test(s)))?.name;
  const labeledState = stateLabel ? findState(stateLabel.value) : undefined;
  if (labeledState) {
    add("stateOfOrigin", labeledState, "high", stateLabel!.line);
  } else if (addressText) {
    const fromAddr = findState(addressText);
    if (fromAddr) add("stateOfOrigin", fromAddr, "low", `From address: ${addressText}`);
  }

  /* ---- Education ---- */
  const eduLines = eduSections.length > 0 ? eduSections.flatMap((s) => s.lines) : lines;
  const rawEntries = buildEducationEntries(eduLines);

  const qualifications: AcademicQualificationItem[] = rawEntries
    .filter((e) => e.level)
    .map((e, i) => {
      const block = e.lines.join("\n");
      const ongoing = e.ongoingMarker || (e.endYear !== null && e.endYear > thisYear) || (e.endYear === thisYear && /expected/i.test(block));
      const level = e.level as QualificationLevel;
      let examType = "";
      if (level === "High School") {
        if (/\bspm\b/i.test(block)) examType = "SPM";
        else if (/\b(o-?\s?level|igcse)\b/i.test(block)) examType = "O-Level / IGCSE";
        else if (/\buec\b/i.test(block)) examType = "UEC";
      } else if (level === "Foundation") {
        if (/\b(pspm|matriculation|matrikulasi)\b/i.test(block)) examType = "PSPM (Matriculation)";
        else if (/\bstpm\b/i.test(block)) examType = "STPM";
        else if (/\ba-?\s?level\b/i.test(block)) examType = "A-Level";
        else if (/\bstam\b/i.test(block)) examType = "STAM";
        else if (/\b(ib diploma)\b/i.test(block)) examType = "IB Diploma";
        else if (/\b(foundation|asasi)\b/i.test(block)) examType = "Asasi / Foundation";
      }
      const grade =
        level === "High School" || level === "Foundation"
          ? extractSpmSummary(block) ?? extractGradeLine(block) ?? ""
          : extractGradeLine(block) ?? "";
      return {
        id: `qual-doc-${Date.now()}-${i}`,
        level,
        examType,
        examTypeCustom: "",
        status: ongoing ? "Ongoing" : "Completed",
        institution: e.institution,
        program: e.program,
        gradeOrCgpa: grade,
        period: e.period,
        subjects: [],
      } satisfies AcademicQualificationItem;
    });

  // Attach recognised subject grades to the High School / Foundation entry.
  const subjects = extractSubjects(lines);
  if (subjects.length > 0) {
    let target = qualifications.find((q) => q.level === "High School") ?? qualifications.find((q) => q.level === "Foundation");
    if (!target) {
      target = {
        id: `qual-doc-${Date.now()}-subj`,
        level: "High School",
        examType: /\bspm\b/i.test(text) ? "SPM" : "",
        examTypeCustom: "",
        status: "Completed",
        institution: "",
        program: "",
        gradeOrCgpa: "",
        period: "",
        subjects: [],
      };
      qualifications.push(target);
    }
    target.subjects = subjects;
  }

  /* ---- Current study (derived from most relevant qualification) ---- */
  const levelRank: Record<QualificationLevel, number> = {
    "High School": 0, Foundation: 1, Diploma: 2, Degree: 3, Master: 4, PhD: 5,
  };
  const ongoing = qualifications.filter((q) => q.status === "Ongoing").sort((a, b) => levelRank[b.level] - levelRank[a.level]);
  const current = ongoing[0];

  if (current) {
    const studyLevel =
      current.level === "High School"
        ? StudyLevel.SECONDARY
        : current.level === "Foundation"
          ? StudyLevel.PRE_UNIVERSITY
          : current.level === "Master" || current.level === "PhD"
            ? StudyLevel.POSTGRADUATE
            : StudyLevel.UNDERGRADUATE;
    add("studyLevel", studyLevel, "high", `${current.level} – ${current.institution || current.period}`);
    add("enrollmentStatus", "Currently Enrolled", "medium", `${current.level} is ongoing (${current.period || "no end date"})`);
    if (current.program) {
      add("fieldOfStudy", current.program, "high", `${current.level} in ${current.program}`);
      add("intendedField", current.program, "low", `Assumed from ${current.level} in ${current.program}`);
    }
    if (current.institution) add("institution", current.institution, "high", current.institution);
    if (/^\d{1,2}\.\d{2}$/.test(current.gradeOrCgpa)) add("cgpa", current.gradeOrCgpa, "high", `CGPA ${current.gradeOrCgpa}`);
    const endYear = yearOf(current.period.split("–").pop() ?? "") ?? yearOf(current.period);
    if (endYear && endYear >= thisYear) add("graduationYear", String(endYear), "medium", current.period);
  } else {
    const highest = [...qualifications].sort((a, b) => levelRank[b.level] - levelRank[a.level])[0];
    if (highest && /offer|admitted|accepted|will (?:commence|start|begin)|intake|conditional/i.test(text)) {
      add("enrollmentStatus", "Going to Enroll", "low", "Mentions an offer or upcoming intake");
    }
  }

  // Explicit statements override derived values.
  const gradLabel = text.match(/(?:expected graduation|graduation(?: year| date)?|graduating|expected completion)\s*[:\-–]?\s*(?:[A-Za-z]{3,9}\.?\s+)?((?:20)\d{2})/i);
  if (gradLabel) {
    const idx = fields.findIndex((f) => f.key === "graduationYear");
    const f: ParsedField = { key: "graduationYear", label: FIELD_LABELS.graduationYear, value: gradLabel[1], confidence: "high", source: snippet(gradLabel[0]) };
    if (idx >= 0) fields[idx] = f;
    else fields.push(f);
  }
  const cgpaExplicit = text.match(/\b(?:cgpa|gpa)\b[^\d\n]{0,12}([0-4](?:\.\d{1,2})?)\s*(?:\/\s*([\d.]+))?/i);
  if (cgpaExplicit && !fields.some((f) => f.key === "cgpa") && (!cgpaExplicit[2] || Number(cgpaExplicit[2]) === 4)) {
    add("cgpa", Number(cgpaExplicit[1]).toFixed(2), "medium", cgpaExplicit[0]);
  }

  /* ---- Leadership ---- */
  const leadership = buildLeadership(sections, lines);

  const detectedCount = fields.length + qualifications.length + leadership.length;
  return { fields, qualifications, leadership, detectedCount };
}
