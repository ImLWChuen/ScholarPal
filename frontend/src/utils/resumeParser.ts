import { StudyLevel } from "../types";
import type {
  AcademicQualificationItem,
  LeadershipHighlightItem,
  QualificationLevel,
} from "./profileMedia";

export interface ExtractedResumeFields {
  firstName?: string;
  lastName?: string;
  email?: string;
  phoneCountryCode?: string;
  phone?: string;
  portfolioUrl?: string;
  nationality?: string;
  citizenship?: string;
  stateOfOrigin?: string;
  studyLevel?: string;
  cgpa?: string;
  fieldOfStudy?: string;
  intendedField?: string;
  institution?: string;
  graduationYear?: string;
  qualifications: AcademicQualificationItem[];
  leadershipItems: LeadershipHighlightItem[];
  extractedFieldCount: number;
}

const MALAYSIAN_STATES = [
  "Johor",
  "Kedah",
  "Kelantan",
  "Melaka",
  "Negeri Sembilan",
  "Pahang",
  "Perak",
  "Perlis",
  "Pulau Pinang",
  "Penang",
  "Sabah",
  "Sarawak",
  "Selangor",
  "Terengganu",
  "Kuala Lumpur",
  "Labuan",
  "Putrajaya",
];

/**
 * Extracts readable text from plain-text files (.txt, .md, .csv, .json)
 * or pulls UTF-8/ASCII text runs from PDF/DOCX binary files in-browser.
 */
export async function extractTextFromUploadedDocument(file: File): Promise<string> {
  const lower = file.name.toLowerCase();
  if (
    lower.endsWith(".txt") ||
    lower.endsWith(".md") ||
    lower.endsWith(".csv") ||
    lower.endsWith(".json")
  ) {
    return await file.text();
  }

  const buffer = await file.arrayBuffer();
  const bytes = new Uint8Array(buffer);
  const decoder = new TextDecoder("utf-8", { fatal: false });
  const raw = decoder.decode(bytes);

  // Strip XML tags (helpful for uncompressed DOCX parts) and keep printable runs
  const stripped = raw
    .replace(/<[^>]+>/g, " ")
    .replace(/[^\x20-\x7E\r\n]/g, " ")
    .replace(/[ \t]{2,}/g, " ");

  return stripped;
}

export function parseResumeText(rawText: string): ExtractedResumeFields {
  const text = rawText.replace(/\r/g, "");
  const lines = text
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);

  const result: ExtractedResumeFields = {
    qualifications: [],
    leadershipItems: [],
    extractedFieldCount: 0,
  };

  // 1. Email
  const emailMatch = text.match(/[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/i);
  if (emailMatch) {
    result.email = emailMatch[0];
    result.extractedFieldCount += 1;
  }

  // 2. Phone + Country Code
  const phoneMatch = text.match(/(\+60|\+65|\+62|\+673|\+44|\+61|\+1)?[\s-]*(\d[\d\s-]{7,12}\d)/);
  if (phoneMatch) {
    const code = phoneMatch[1] || "+60";
    const digits = phoneMatch[2].replace(/\D/g, "");
    if (digits.length >= 8) {
      result.phoneCountryCode = code;
      result.phone = digits;
      result.extractedFieldCount += 1;
    }
  }

  // 3. Portfolio / LinkedIn
  const linkMatch = text.match(
    /(?:https?:\/\/)?(?:www\.)?(?:linkedin\.com\/in\/[^\s,;]+|github\.com\/[^\s,;]+)/i
  );
  if (linkMatch) {
    result.portfolioUrl = linkMatch[0];
    result.extractedFieldCount += 1;
  }

  // 4. Name (explicit "Name:" line or first clean 2-4 word line)
  const explicitName = text.match(/(?:Full\s*Name|Name)\s*[:\-]\s*([A-Za-z][A-Za-z\s'.-]{2,48})/i);
  let candidateName = explicitName?.[1]?.trim();
  if (!candidateName) {
    for (const line of lines.slice(0, 6)) {
      if (
        !line.includes("@") &&
        !/\d{3,}/.test(line) &&
        /^[A-Za-z][A-Za-z\s'.-]{2,40}$/.test(line) &&
        line.split(/\s+/).length >= 2 &&
        line.split(/\s+/).length <= 5
      ) {
        candidateName = line;
        break;
      }
    }
  }
  if (candidateName) {
    const parts = candidateName.split(/\s+/);
    result.firstName = parts[0];
    result.lastName = parts.slice(1).join(" ");
    result.extractedFieldCount += 1;
  }

  // 5. Nationality & Citizenship
  if (/\bMalaysian\b/i.test(text)) {
    result.nationality = "Malaysian";
    result.citizenship = /Permanent Resident/i.test(text)
      ? "Malaysian Permanent Resident"
      : "Malaysian Citizen";
    result.extractedFieldCount += 2;
  } else if (/\bSingaporean\b/i.test(text)) {
    result.nationality = "Singaporean";
    result.citizenship = "Singaporean Citizen";
    result.extractedFieldCount += 2;
  }

  // 6. State of Origin
  for (const st of MALAYSIAN_STATES) {
    if (new RegExp(`\\b${st}\\b`, "i").test(text)) {
      result.stateOfOrigin =
        st === "Penang"
          ? "Pulau Pinang"
          : st === "Kuala Lumpur"
            ? "W.P. Kuala Lumpur"
            : st === "Labuan"
              ? "W.P. Labuan"
              : st === "Putrajaya"
                ? "W.P. Putrajaya"
                : st;
      result.extractedFieldCount += 1;
      break;
    }
  }

  // 7. CGPA
  const cgpaMatch = text.match(/(?:CGPA|GPA)\s*[:\-]?\s*([0-3]\.\d{1,2}|4\.00?)/i);
  if (cgpaMatch) {
    result.cgpa = cgpaMatch[1];
    result.extractedFieldCount += 1;
  }

  // 8. Study Level
  if (/\b(PhD|Doctorate|Doctor of Philosophy)\b/i.test(text)) {
    result.studyLevel = StudyLevel.POSTGRADUATE;
    result.extractedFieldCount += 1;
  } else if (/\b(Master|MSc|MBA|MEng)\b/i.test(text)) {
    result.studyLevel = StudyLevel.POSTGRADUATE;
    result.extractedFieldCount += 1;
  } else if (/\b(Bachelor|BSc|BEng|BA|Degree|Undergraduate)\b/i.test(text)) {
    result.studyLevel = StudyLevel.UNDERGRADUATE;
    result.extractedFieldCount += 1;
  } else if (/\b(Foundation|Matriculation|STPM|A-Level|Diploma)\b/i.test(text)) {
    result.studyLevel = StudyLevel.PRE_UNIVERSITY;
    result.extractedFieldCount += 1;
  }

  // 9. Institution
  const instMatch = text.match(
    /(?:Universiti\s+[A-Za-z\s]+|University\s+of\s+[A-Za-z\s]+|[A-Za-z\s]+University|Monash\s+University|Taylor's\s+University|Sunway\s+University|TAR\s+UMT)/i
  );
  if (instMatch) {
    result.institution = instMatch[0].trim().slice(0, 65);
    result.extractedFieldCount += 1;
  }

  // 10. Field of Study / Major
  const fieldMatch = text.match(
    /(?:Bachelor|BSc|BEng|Diploma|Master|PhD)\s+(?:of|in)\s+([A-Za-z\s&]{3,45})/i
  );
  if (fieldMatch) {
    const cleanField = fieldMatch[1].split(/[\n,|]/)[0].trim();
    result.fieldOfStudy = cleanField;
    result.intendedField = cleanField;
    result.extractedFieldCount += 1;
  }

  // 11. Expected Graduation
  const gradMatch = text.match(/(?:Expected|Graduat(?:ing|ion))[^\d]{0,16}(202[5-9]|203[0-5])/i);
  if (gradMatch) {
    result.graduationYear = gradMatch[1];
    result.extractedFieldCount += 1;
  }

  // 12. Academic Qualifications sections
  const levelChecks: { level: QualificationLevel; regex: RegExp }[] = [
    { level: "Degree", regex: /\b(Bachelor|BSc|BEng|Degree)\b/i },
    { level: "Diploma", regex: /\bDiploma\b/i },
    { level: "Foundation", regex: /\b(Foundation|Matriculation|STPM|A-Level)\b/i },
    { level: "High School", regex: /\b(SPM|SMK|High School|O-Level|UEC)\b/i },
    { level: "Master", regex: /\b(Master|MSc|MBA)\b/i },
    { level: "PhD", regex: /\b(PhD|Doctorate)\b/i },
  ];

  for (const { level, regex } of levelChecks) {
    if (regex.test(text)) {
      result.qualifications.push({
        id: `qual-res-${level}-${Date.now()}`,
        level,
        status: level === "Degree" ? "Ongoing" : "Completed",
        institution: result.institution || "",
        program: level === "Degree" ? result.fieldOfStudy || "" : "",
        gradeOrCgpa: level === "Degree" && result.cgpa ? result.cgpa : "",
        period: result.graduationYear ? `–${result.graduationYear}` : "",
        subjects: [],
      });
    }
  }

  // 13. Leadership & Co-Curricular highlights
  const leadLines = lines.filter((l) =>
    /\b(President|Vice President|Captain|Dean's List|Hackathon|Committee|Volunteer|Lead)\b/i.test(
      l
    )
  );
  for (const line of leadLines.slice(0, 3)) {
    result.leadershipItems.push({
      id: `lead-res-${Date.now()}-${Math.random().toString(36).slice(2, 5)}`,
      title: line.slice(0, 70),
      organization: "",
      period: "",
      formattedDetails: "",
    });
  }

  return result;
}
