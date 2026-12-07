import assert from "node:assert/strict";
import { after, before, describe, it } from "node:test";
import { createServer } from "vite";

let viteServer;
let parser;

before(async () => {
  viteServer = await createServer({
    root: process.cwd(),
    logLevel: "error",
    server: { middlewareMode: true },
    appType: "custom",
  });
  parser = await viteServer.ssrLoadModule("/src/utils/resumeParser.ts");
});

after(async () => {
  if (viteServer) await viteServer.close();
});

const NOW = new Date("2026-12-06T00:00:00Z");

const SAMPLE_RESUME = `LOH WEI CHUEN
Email: alan.loh@example.com | alt: wei.chuen@gmail.com
Mobile: +60 12-345 6789
LinkedIn: linkedin.com/in/loh-wei-chuen
Date of Birth: 14/03/2005
Nationality: Malaysian
Address: No 12, Jalan Bukit Jambul, 11900 Bayan Lepas, Pulau Pinang
State of Origin: Penang

EDUCATION
Universiti Sains Malaysia
Bachelor of Computer Science (Hons)
2024 - Present | Expected Graduation: June 2027
CGPA: 3.78 / 4.00

Penang Matriculation College
Foundation in Science
2022 - 2023
CGPA: 3.90

SMK Penang Free School
SPM 2021
Mathematics: A+
Additional Mathematics: A
English - B+
Bahasa Melayu: A-

LEADERSHIP & ACTIVITIES
President, Computer Science Society, USM (2025 - Present)
• Led a 40-member committee and organised 12 events
• Grew membership by 35%
National Hackathon Finalist, MyDigital 2025

AWARDS
Dean's List, 2024
`;

describe("Resume parser", () => {
  it("extracts contact, identity and personal fields with confidence", () => {
    const r = parser.parseResumeText(SAMPLE_RESUME, { now: NOW });
    const get = (k) => r.fields.find((f) => f.key === k);

    assert.equal(get("firstName").value, "LOH");
    assert.equal(get("lastName").value, "WEI CHUEN");
    assert.equal(get("email").value, "alan.loh@example.com");
    assert.equal(get("secondaryEmail").value, "wei.chuen@gmail.com");
    assert.equal(get("phoneCountryCode").value, "+60");
    assert.equal(get("phone").value, "123456789");
    assert.equal(get("portfolioUrl").value, "https://linkedin.com/in/loh-wei-chuen");
    assert.equal(get("dateOfBirth").value, "2005-03-14");
    assert.equal(get("nationality").value, "Malaysian");
    assert.equal(get("citizenship").value, "Malaysian Citizen");
    assert.equal(get("stateOfOrigin").value, "Pulau Pinang");
    assert.equal(get("stateOfOrigin").confidence, "high");
    assert.match(get("residentialAddress").value, /Jalan Bukit Jambul/);
  });

  it("derives current study details from the ongoing qualification", () => {
    const r = parser.parseResumeText(SAMPLE_RESUME, { now: NOW });
    const get = (k) => r.fields.find((f) => f.key === k);

    assert.equal(get("studyLevel").value, "Undergraduate");
    assert.equal(get("enrollmentStatus").value, "Currently Enrolled");
    assert.equal(get("institution").value, "Universiti Sains Malaysia");
    assert.match(get("fieldOfStudy").value, /Computer Science/);
    assert.equal(get("cgpa").value, "3.78");
    assert.equal(get("graduationYear").value, "2027");
    // Assumed values must never be high confidence.
    assert.equal(get("intendedField").confidence, "low");
  });

  it("builds separate qualification sections with subject grades", () => {
    const r = parser.parseResumeText(SAMPLE_RESUME, { now: NOW });
    const levels = r.qualifications.map((q) => q.level).sort();
    assert.deepEqual(levels, ["Degree", "Foundation", "High School"]);

    const degree = r.qualifications.find((q) => q.level === "Degree");
    assert.equal(degree.status, "Ongoing");
    assert.equal(degree.gradeOrCgpa, "3.78");

    const foundation = r.qualifications.find((q) => q.level === "Foundation");
    assert.equal(foundation.status, "Completed");

    const hs = r.qualifications.find((q) => q.level === "High School");
    const grades = Object.fromEntries(hs.subjects.map((s) => [s.subject, s.grade]));
    assert.equal(grades["Mathematics"], "A+");
    assert.equal(grades["Additional Mathematics"], "A");
    assert.equal(grades["English"], "B+");
    assert.equal(grades["Bahasa Melayu"], "A-");
  });

  it("extracts leadership entries with organization, period and bullet details", () => {
    const r = parser.parseResumeText(SAMPLE_RESUME, { now: NOW });
    const president = r.leadership.find((l) => /President/i.test(l.title));
    assert.ok(president, "president entry detected");
    assert.match(president.organization, /Computer Science Society/);
    assert.match(president.period, /2025/);
    assert.match(president.formattedDetails, /40-member committee/);
    assert.ok(r.leadership.some((l) => /Hackathon/i.test(l.title)));
    assert.ok(r.leadership.some((l) => /Dean's List/i.test(l.title)));
  });

  it("never invents values for an empty or unrelated document", () => {
    const r = parser.parseResumeText("Grocery list\nmilk\neggs\n", { now: NOW });
    assert.equal(r.fields.length, 0);
    assert.equal(r.qualifications.length, 0);
    assert.equal(r.detectedCount, 0);
  });

  it("rejects CGPA values on a non-4.0 scale and invalid dates", () => {
    const r = parser.parseResumeText("Education\nUniversity of Foo\nBachelor of Arts in History 2021 - 2024\nCGPA: 8.5 / 10\nDate of Birth: 31/02/2000", { now: NOW });
    assert.equal(r.fields.find((f) => f.key === "cgpa"), undefined);
    assert.equal(r.fields.find((f) => f.key === "dateOfBirth"), undefined);
  });

  it("normalizes phone numbers across formats", () => {
    assert.deepEqual(parser.normalizePhone("012-345 6789"), { code: "+60", digits: "123456789" });
    assert.deepEqual(parser.normalizePhone("+65 9123 4567"), { code: "+65", digits: "91234567" });
    assert.deepEqual(parser.normalizePhone("60123456789"), { code: "+60", digits: "123456789" });
    assert.equal(parser.normalizePhone("12345"), null);
  });

  it("parses dates in multiple formats to ISO", () => {
    assert.equal(parser.parseDateToIso("14 March 2005"), "2005-03-14");
    assert.equal(parser.parseDateToIso("March 14, 2005"), "2005-03-14");
    assert.equal(parser.parseDateToIso("2005-03-14"), "2005-03-14");
    assert.equal(parser.parseDateToIso("14-03-2005"), "2005-03-14");
    assert.equal(parser.parseDateToIso("not a date"), null);
  });

  it("cleans ALL-CAPS institutions, trailing states, and month leaks in program names", () => {
    const sample = `EDUCATION
UNIVERSITI SAINS MALAYSIA Penang
Bachelor of Software Engineering
Expected 2028 | CGPA: 3.74

KOLEJ MATRIKULASI KEDAH Kedah
Foundation in Physical Sciences Jul 2023 - May 2024
CGPA: 4.00

SMK TAMAN INDERAWASIH Penang
SPM 9A Jan 2018 - Mar 2023`;

    const r = parser.parseResumeText(sample, { now: NOW });
    const deg = r.qualifications.find((q) => q.level === "Degree");
    const fnd = r.qualifications.find((q) => q.level === "Foundation");
    const hs = r.qualifications.find((q) => q.level === "High School");

    assert.equal(deg.institution, "Universiti Sains Malaysia");
    assert.equal(deg.program, "Software Engineering");
    assert.equal(fnd.institution, "Kolej Matrikulasi Kedah");
    assert.equal(fnd.program, "Physical Sciences");
    assert.equal(hs.institution, "SMK Taman Inderawasih");
  });
});
