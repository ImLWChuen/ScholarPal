import { expect, it } from "vitest";
import { extractSpmBreakdownFromAcademicResults } from "./scholarshipCoverage";

it("distinguishes legacy nulls, deliberate clears and total-only overrides", () => {
  const record = { exam: "SPM", subjects: [{ name: "BM", grade: "A+" }], spm_a_count: null };
  expect(extractSpmBreakdownFromAcademicResults(record)).toEqual({ a_plus: 1, a: 0, a_minus: 0 });
  expect(extractSpmBreakdownFromAcademicResults({ ...record, spm_a_count_cleared: true })).toBeNull();
  expect(extractSpmBreakdownFromAcademicResults({ ...record, spm_a_count: 7 })).toBeNull();
});
