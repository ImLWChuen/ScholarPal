import { describe, expect, it } from "vitest";
import {
  extractSpmBreakdownFromAcademicResults,
  parseScholarshipCoverage,
  resolveBondPresentation,
} from "./scholarshipCoverage";

it("distinguishes legacy nulls, deliberate clears and total-only overrides", () => {
  const record = { exam: "SPM", subjects: [{ name: "BM", grade: "A+" }], spm_a_count: null };
  expect(extractSpmBreakdownFromAcademicResults(record)).toEqual({ a_plus: 1, a: 0, a_minus: 0 });
  expect(extractSpmBreakdownFromAcademicResults({ ...record, spm_a_count_cleared: true })).toBeNull();
  expect(extractSpmBreakdownFromAcademicResults({ ...record, spm_a_count: 7 })).toBeNull();
});

describe("parseScholarshipCoverage bond presentation (R5)", () => {
  it("classifies conditional, contradictory, bond-free, required, and unknown bonds accurately", () => {
    expect(parseScholarshipCoverage({ bond_required: false })).toMatchObject({
      bondRequired: false,
      bondLabel: "Bond-Free",
      bondStatus: "bond_free",
    });

    expect(parseScholarshipCoverage({ bond_years: 0 })).toMatchObject({
      bondYears: 0,
      bondLabel: "Bond-Free",
      bondStatus: "bond_free",
    });

    expect(parseScholarshipCoverage({ bond_required: true, bond_years: 3 })).toMatchObject({
      bondRequired: true,
      bondYears: 3,
      bondStatus: "required",
    });

    expect(parseScholarshipCoverage({ bond_required: true, bond_years: null })).toMatchObject({
      bondRequired: true,
      bondYears: null,
      bondLabel: "Bond Required",
      bondStatus: "required",
    });

    // Conditional summary alone must NOT produce "Bond Required"
    expect(
      parseScholarshipCoverage({
        bond_required: null,
        bond_years: null,
        bond_summary: "A service bond may be waived subject to approval.",
      }),
    ).toMatchObject({
      bondRequired: null,
      bondYears: null,
      bondLabel: "Requires Clarification",
      bondStatus: "clarification",
    });

    // Contradictory explicit bond_required=false with positive bond_years=3 -> Requires Clarification
    expect(
      parseScholarshipCoverage({
        bond_required: false,
        bond_years: 3,
        bond_summary: "Conflicting bond values.",
      }),
    ).toMatchObject({
      bondLabel: "Requires Clarification",
      bondStatus: "clarification",
    });

    // Unknown with no evidence -> Not specified
    expect(parseScholarshipCoverage({ bond_required: null, bond_years: null })).toMatchObject({
      bondRequired: null,
      bondYears: null,
      bondLabel: "Not specified",
      bondStatus: "not_disclosed",
    });

    // Mandatory bond with zero duration -> Requires Clarification (contradictory)
    expect(parseScholarshipCoverage({ bond_required: true, bond_years: 0 })).toMatchObject({
      bondRequired: null,
      bondLabel: "Requires Clarification",
      bondStatus: "clarification",
      hasContradictoryBond: true,
    });

    // Conflicting scoped durations with bond_required=true and bond_years=null -> Requires Clarification
    expect(
      parseScholarshipCoverage({
        bond_required: true,
        bond_years: null,
        bond_summary: "Service bond: 2 years for local students and 4 years for overseas students.",
      }),
    ).toMatchObject({
      bondLabel: "Requires Clarification",
      bondStatus: "clarification",
    });

    // Conditional waiver even when bond_required=true -> Requires Clarification
    expect(
      parseScholarshipCoverage({
        bond_required: true,
        bond_years: null,
        bond_summary: "A service bond is required but may be waived subject to approval.",
      }),
    ).toMatchObject({
      bondLabel: "Requires Clarification",
      bondStatus: "clarification",
    });

    // Conditional negation even when bond_required=false -> Requires Clarification (never Bond-Free)
    expect(
      parseScholarshipCoverage({
        bond_required: false,
        bond_years: null,
        bond_summary: "No service bond is required unless the recipient studies overseas.",
      }),
    ).toMatchObject({
      bondLabel: "Requires Clarification",
      bondStatus: "clarification",
    });

    // Generic non-bond note (Study location: Malaysia) must NOT trigger bond clarification
    expect(
      parseScholarshipCoverage({
        bond_required: null,
        bond_years: null,
        notes: "Study location: Malaysia",
      }),
    ).toMatchObject({
      bondLabel: "Not specified",
      bondStatus: "not_disclosed",
    });

    expect(
      parseScholarshipCoverage({
        bond_required: null,
        bond_years: null,
        bond_summary: "Study location: Malaysia",
      }),
    ).toMatchObject({
      bondLabel: "Not specified",
      bondStatus: "not_disclosed",
    });
  });

  it("prioritises conditional bond evidence even when duration is known and ignores tuition waivers (Phase 1C C2)", () => {
    // Mandatory bond with known duration (unconditional)
    expect(
      resolveBondPresentation({
        bondRequired: true,
        bondYears: 2,
        bondSummary: "Recipients must serve 2 years after graduation.",
      }),
    ).toMatchObject({
      status: "required",
      label: "2 years obligation",
    });

    // Conditional bond with known duration -> clarification MUST take priority
    expect(
      resolveBondPresentation({
        bondRequired: true,
        bondYears: 2,
        bondSummary: "Service bond may be waived subject to approval",
      }),
    ).toMatchObject({
      status: "clarification",
      label: "Requires Clarification",
    });

    // Conditional bond without duration
    expect(
      resolveBondPresentation({
        bondRequired: null,
        bondYears: null,
        bondSummary: "No service bond is required unless the recipient studies overseas.",
      }),
    ).toMatchObject({
      status: "clarification",
      label: "Requires Clarification",
    });

    // Bond waiver with approval (boolean true, null years)
    expect(
      resolveBondPresentation({
        bondRequired: true,
        bondYears: null,
        bondSummary: "A service bond is required but may be waived upon approval.",
      }),
    ).toMatchObject({
      status: "clarification",
      label: "Requires Clarification",
    });

    // Tuition waiver without bond evidence -> MUST NOT trigger bond clarification
    expect(
      resolveBondPresentation({
        bondSummary: "Tuition waiver subject to approval",
      }),
    ).toMatchObject({
      status: "not_disclosed",
      label: "Not specified",
    });

    expect(
      parseScholarshipCoverage({
        bond_summary: "Tuition waiver subject to approval",
      }),
    ).toMatchObject({
      bondStatus: "not_disclosed",
      bondLabel: "Not specified",
    });

    // Generic study-location note -> not_disclosed
    expect(
      resolveBondPresentation({
        bondSummary: "Study location: Malaysia",
      }),
    ).toMatchObject({
      status: "not_disclosed",
      label: "Not specified",
    });

    // Contradictory bond values -> clarification
    expect(
      resolveBondPresentation({
        bondRequired: false,
        bondYears: 3,
      }),
    ).toMatchObject({
      status: "clarification",
      label: "Requires Clarification",
      hasContradictoryBond: true,
    });

    // Explicit bond-free -> bond_free
    expect(
      resolveBondPresentation({
        bondRequired: false,
        bondYears: null,
        bondSummary: "No service bond is required.",
      }),
    ).toMatchObject({
      status: "bond_free",
      label: "Bond-Free",
    });
  });
});
