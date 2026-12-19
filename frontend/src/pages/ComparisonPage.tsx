import React, { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  ExternalLink,
  Plus,
  Scale,
  Trash2,
} from "lucide-react";
import { ReadinessBar } from "../components/ReadinessBar";
import { CoverageTierBadge } from "../components/StatusBadges";
import { Badge, Button, Card } from "../components/ui";
import { useApplications } from "../features/applications/hooks";
import { useAuth } from "../features/auth/AuthContext";
import { usePublishedScholarships } from "../features/profile/hooks";
import { useComparisonQueue } from "../features/profile/useComparisonQueue";
import { ApplicationStage } from "../types";
import type { DocumentReadinessRead } from "../types/api";
import { MAX_COMPARISON_SCHOLARSHIPS } from "../utils/comparisonStorage";
import {
  type CoverageTier,
  formatFieldsOfStudy,
  formatStudyLevels,
  parseScholarshipCoverage,
  sanitizeExternalPortalUrl,
} from "../utils/scholarshipCoverage";

export interface ComparisonOption {
  id: string;
  title: string;
  provider: string;
  isPersonalOffer?: boolean;
  coverageTier: CoverageTier | null;
  tuitionLabel: string | null;
  tuitionIsFull: boolean | null;
  monthlyAllowanceLabel: string | null;
  coverageSummary: string | null;
  bondYears: number | null;
  bondLabel: string;
  bondNotes: string | null;
  studyLevels: string;
  fieldsOfStudy: string;
  applicationCycle: string;
  officialPortalUrl?: string;
  readiness?: DocumentReadinessRead | null;
  readyDocs: number;
  totalDocs: number;
}

export const ComparisonPage: React.FC = () => {
  const { isAuthenticated } = useAuth();
  const { data: applications = [] } = useApplications(isAuthenticated);
  const {
    data: allScholarships = [],
    isLoading: isLoadingScholarships,
    isError: isErrorScholarships,
  } = usePublishedScholarships();

  const { comparisonIds, setComparisonIds, extraScholarshipsById } = useComparisonQueue(
    allScholarships,
    isLoadingScholarships,
    isErrorScholarships
  );

  const selectableScholarships = useMemo(() => {
    const seen = new Set(allScholarships.map((s) => s.id));
    const extras = Object.values(extraScholarshipsById).filter((s) => !seen.has(s.id));
    return extras.length > 0 ? [...allScholarships, ...extras] : allScholarships;
  }, [allScholarships, extraScholarshipsById]);

  // Personal Custom Award Offer state
  const [includePersonalOffer, setIncludePersonalOffer] = useState<boolean>(false);
  const [personalOfferTitle] = useState<string>("USM Vice-Chancellor Merit Grant");
  const [personalOfferProvider] = useState<string>("Universiti Sains Malaysia");
  const [personalTuitionLabel] = useState<string>("100% Tuition Covered");
  const [personalAllowance] = useState<number>(1200);
  const [personalBondYears] = useState<number>(0);
  const [personalBondNotes] = useState<string>(
    "No bond obligation. Must assist faculty 4 hours/week."
  );

  const handleTogglePersonalOffer = (checked: boolean) => {
    if (checked && comparisonIds.length >= MAX_COMPARISON_SCHOLARSHIPS) {
      alert(
        "Comparison is limited to a maximum of 3 options. Please remove at least one scholarship first before adding your personal offer."
      );
      return;
    }
    setIncludePersonalOffer(checked);
  };

  const handleRemoveScholarship = (id: string) => {
    const updated = comparisonIds.filter((item) => item !== id);
    setComparisonIds(updated);
  };

  const handleAddScholarship = (id: string) => {
    const maxScholarships = includePersonalOffer
      ? MAX_COMPARISON_SCHOLARSHIPS - 1
      : MAX_COMPARISON_SCHOLARSHIPS;
    if (comparisonIds.length >= maxScholarships) {
      alert(
        includePersonalOffer
          ? "A maximum of 3 options (2 scholarships + 1 personal offer) can be compared simultaneously. Please remove a scholarship or uncheck the personal offer first."
          : "A maximum of 3 scholarships can be compared simultaneously."
      );
      return;
    }
    if (!comparisonIds.includes(id)) {
      const updated = [...comparisonIds, id];
      setComparisonIds(updated);
    }
  };

  const comparedOptions = useMemo<ComparisonOption[]>(() => {
    const scholarshipById = new Map(allScholarships.map((s) => [s.id, s]));
    const activeAppByScholarshipId = new Map(
      applications
        .filter((a) => a.stage !== ApplicationStage.WITHDRAWN)
        .map((a) => [a.scholarship_id, a])
    );

    const options: ComparisonOption[] = [];
    const effectiveScholarshipIds = comparisonIds.slice(0, includePersonalOffer ? 2 : 3);

    for (const schId of effectiveScholarshipIds) {
      const sch = scholarshipById.get(schId) ?? extraScholarshipsById[schId];
      if (!sch) continue;
      const app = activeAppByScholarshipId.get(sch.id);
      const readiness = app?.readiness ?? null;
      const coverage = parseScholarshipCoverage(sch.coverage_details);

      options.push({
        id: sch.id,
        title: sch.title,
        provider: sch.provider,
        isPersonalOffer: false,
        coverageTier: coverage.coverageTier,
        tuitionLabel: coverage.tuitionLabel,
        tuitionIsFull: coverage.tuitionIsFull,
        monthlyAllowanceLabel: coverage.monthlyAllowanceLabel,
        coverageSummary: coverage.coverageSummary ?? sch.description ?? null,
        bondYears: coverage.bondYears,
        bondLabel: coverage.bondLabel,
        bondNotes: coverage.notes,
        studyLevels: formatStudyLevels(sch),
        fieldsOfStudy: formatFieldsOfStudy(sch),
        applicationCycle: sch.application_cycle ?? "Current",
        officialPortalUrl: sanitizeExternalPortalUrl(sch.official_portal_url) ?? undefined,
        readiness,
        readyDocs: readiness?.ready_count ?? 0,
        totalDocs: readiness?.total_required ?? 0,
      });
    }

    if (includePersonalOffer && options.length < 3) {
      options.push({
        id: "personal-offer-custom",
        title: personalOfferTitle,
        provider: personalOfferProvider,
        isPersonalOffer: true,
        coverageTier: "full",
        tuitionLabel: personalTuitionLabel,
        tuitionIsFull: true,
        monthlyAllowanceLabel: `RM ${personalAllowance.toLocaleString()} / month`,
        coverageSummary: `Tuition + RM ${personalAllowance.toLocaleString()}/month allowance`,
        bondYears: personalBondYears,
        bondLabel: "Bond-Free",
        bondNotes: personalBondNotes,
        studyLevels: "Undergraduate",
        fieldsOfStudy: "All fields",
        applicationCycle: "Direct Faculty Offer",
        readiness: null,
        readyDocs: 3,
        totalDocs: 3,
      });
    }

    return options;
  }, [
    allScholarships,
    applications,
    comparisonIds,
    extraScholarshipsById,
    includePersonalOffer,
    personalAllowance,
    personalBondNotes,
    personalBondYears,
    personalOfferProvider,
    personalOfferTitle,
    personalTuitionLabel,
  ]);

  return (
    <div className="page-comparison">
      <div className="page-header-row">
        <div>
          <h2>Multi-Option Comparison Matrix</h2>
          <p className="page-subtitle">
            Side-by-side analysis for up to three published scholarships or personal award offers.
            Evaluate tuition coverage, living allowances, and service bonds.
          </p>
        </div>
        <div className="page-header-actions">
          <label className="toggle-switch-label">
            <input
              type="checkbox"
              checked={includePersonalOffer}
              onChange={(e) => handleTogglePersonalOffer(e.target.checked)}
            />
            <span>Include Personal Offer Letter</span>
          </label>
        </div>
      </div>

      {/* Selectors Bar */}
      <div className="comparison-selectors-card">
        <span className="selector-title">
          Add Scholarship to Compare ({comparedOptions.length}/3):
        </span>
        <div className="selectors-list">
          {isLoadingScholarships ? (
            <span className="text-muted text-sm">Loading published scholarships…</span>
          ) : selectableScholarships.length === 0 ? (
            <span className="text-muted text-sm">No published scholarships available yet.</span>
          ) : (
            selectableScholarships.map((sch) => {
              const isSelected = comparisonIds.includes(sch.id);
              return (
                <button
                  key={sch.id}
                  type="button"
                  className={`selector-chip ${isSelected ? "selected" : ""}`}
                  onClick={() =>
                    isSelected ? handleRemoveScholarship(sch.id) : handleAddScholarship(sch.id)
                  }
                >
                  <span>{sch.title}</span>
                  {isSelected ? <Trash2 size={12} /> : <Plus size={12} />}
                </button>
              );
            })
          )}
        </div>
      </div>

      {comparedOptions.length === 0 ? (
        <Card>
          <div className="empty-comparison-state">
            <Scale size={40} className="text-muted" />
            <h4>No Scholarships Selected for Comparison</h4>
            <p>
              Select at least one scholarship above or from the directory to inspect side-by-side
              metrics.
            </p>
            <Link to="/scholarships">
              <Button size="sm">Browse Scholarship Directory</Button>
            </Link>
          </div>
        </Card>
      ) : (
        <div className="matrix-table-container">
          <table className="matrix-table">
            <thead>
              <tr>
                <th className="feature-col">Evaluation Metric</th>
                {comparedOptions.map((opt) => (
                  <th key={opt.id} className="option-col">
                    <div className="opt-header">
                      {opt.isPersonalOffer ? (
                        <Badge variant="warning">Personal Offer</Badge>
                      ) : (
                        <Badge variant="neutral">{opt.applicationCycle}</Badge>
                      )}
                      <h4>{opt.title}</h4>
                      <span className="opt-sponsor">{opt.provider}</span>
                      {!opt.isPersonalOffer && (
                        <button
                          type="button"
                          className="btn-remove-col"
                          onClick={() => handleRemoveScholarship(opt.id)}
                          title="Remove column"
                        >
                          <Trash2 size={14} /> Remove
                        </button>
                      )}
                    </div>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              <tr>
                <td className="feature-label">
                  <strong>Coverage Type</strong>
                  <span className="feature-sub">Sponsorship classification from official portal</span>
                </td>
                {comparedOptions.map((opt) => (
                  <td key={opt.id}>
                    <CoverageTierBadge
                      tier={opt.coverageTier}
                      fallback={<span className="text-muted">Not specified</span>}
                    />
                  </td>
                ))}
              </tr>

              <tr>
                <td className="feature-label">
                  <strong>Tuition Coverage</strong>
                  <span className="feature-sub">Published tuition sponsorship terms</span>
                </td>
                {comparedOptions.map((opt) => (
                  <td key={opt.id}>
                    {opt.tuitionIsFull === true ? (
                      <Badge variant="success">{opt.tuitionLabel ?? "Full Tuition Covered"}</Badge>
                    ) : opt.tuitionLabel ? (
                      <span className="metric-figure">{opt.tuitionLabel}</span>
                    ) : (
                      <span className="text-muted">Not specified</span>
                    )}
                  </td>
                ))}
              </tr>

              <tr>
                <td className="feature-label">
                  <strong>Monthly Living Allowance</strong>
                  <span className="feature-sub">Stipend / allowance from approved specification</span>
                </td>
                {comparedOptions.map((opt) => (
                  <td key={opt.id}>
                    {opt.monthlyAllowanceLabel ? (
                      <span className="metric-figure highlight-green">
                        {opt.monthlyAllowanceLabel}
                      </span>
                    ) : (
                      <span className="text-muted">Not specified</span>
                    )}
                  </td>
                ))}
              </tr>

              <tr>
                <td className="feature-label">
                  <strong>Coverage Summary</strong>
                  <span className="feature-sub">Extracted package highlights &amp; benefits</span>
                </td>
                {comparedOptions.map((opt) => (
                  <td key={opt.id}>
                    <span>{opt.coverageSummary ?? "Not specified"}</span>
                  </td>
                ))}
              </tr>

              <tr>
                <td className="feature-label">
                  <strong>Service Bond Obligation</strong>
                  <span className="feature-sub">Mandatory service years upon graduation</span>
                </td>
                {comparedOptions.map((opt) => (
                  <td key={opt.id}>
                    {opt.bondYears !== null && opt.bondYears > 0 ? (
                      <div>
                        <strong style={{ color: "var(--warning)" }}>{opt.bondLabel}</strong>
                        {opt.bondNotes && <p className="cell-note">{opt.bondNotes}</p>}
                      </div>
                    ) : opt.bondYears === 0 ? (
                      <div>
                        <Badge variant="success">Bond-Free (0 Years)</Badge>
                        {opt.bondNotes && <p className="cell-note">{opt.bondNotes}</p>}
                      </div>
                    ) : (
                      <div>
                        <span className="text-muted">Not specified</span>
                        {opt.bondNotes && <p className="cell-note">{opt.bondNotes}</p>}
                      </div>
                    )}
                  </td>
                ))}
              </tr>

              <tr>
                <td className="feature-label">
                  <strong>Study Level &amp; Fields</strong>
                  <span className="feature-sub">Published eligibility scope</span>
                </td>
                {comparedOptions.map((opt) => (
                  <td key={opt.id}>
                    <div>{opt.studyLevels}</div>
                    <p className="cell-note">{opt.fieldsOfStudy}</p>
                  </td>
                ))}
              </tr>

              <tr>
                <td className="feature-label">
                  <strong>Document Readiness</strong>
                  <span className="feature-sub">Formula: Ready / Total Known * 100%</span>
                </td>
                {comparedOptions.map((opt) => (
                  <td key={opt.id}>
                    {opt.isPersonalOffer ? (
                      <ReadinessBar readyCount={opt.readyDocs} totalCount={opt.totalDocs} compact />
                    ) : (
                      <ReadinessBar readiness={opt.readiness ?? null} compact />
                    )}
                  </td>
                ))}
              </tr>

              <tr>
                <td className="feature-label">
                  <strong>Actions</strong>
                </td>
                {comparedOptions.map((opt) => (
                  <td key={opt.id}>
                    {!opt.isPersonalOffer ? (
                      <div className="action-buttons-cell">
                        <Link to={`/scholarships/${opt.id}`}>
                          <Button size="sm">View Detail &amp; What-If</Button>
                        </Link>
                        {opt.officialPortalUrl && (
                          <a
                            href={opt.officialPortalUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-link text-sm"
                          >
                            Official Portal <ExternalLink size={12} />
                          </a>
                        )}
                      </div>
                    ) : (
                      <Badge variant="neutral">Personal Fixture</Badge>
                    )}
                  </td>
                ))}
              </tr>
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
