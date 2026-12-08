import React, { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  ArrowRight,
  Calendar,
  Clock,
  ExternalLink,
  Scale,
  Search,
} from "lucide-react";
import { FreshnessBadge, OverallEligibilityBadge } from "../components/StatusBadges";
import { Button, Input } from "../components/ui";
import { useAuth } from "../features/auth/AuthContext";
import {
  useMyProfile,
  usePublishedEligibility,
  usePublishedScholarships,
} from "../features/profile/hooks";
import {
  MAX_COMPARISON_SCHOLARSHIPS,
  getStoredComparisonIds,
  saveStoredComparisonIds,
} from "../utils/comparisonStorage";
import { FreshnessStatus, OverallEligibility, StudyLevel } from "../types";
import {
  formatFieldsOfStudy,
  formatScholarshipDate,
  formatStudyLevels,
  parseScholarshipCoverage,
} from "../utils/scholarshipCoverage";

export const ScholarshipsPage: React.FC = () => {
  const [searchParams] = useSearchParams();
  const { isAuthenticated } = useAuth();
  const { data: savedProfile } = useMyProfile(isAuthenticated);
  const {
    data: scholarships = [],
    isLoading,
    isError,
    error,
    refetch,
  } = usePublishedScholarships();
  const { data: publishedEligibility } = usePublishedEligibility(
    isAuthenticated && Boolean(savedProfile)
  );

  const [comparisonIds, setComparisonIds] = useState<string[]>(getStoredComparisonIds());

  // Search & Filter state
  const [searchQuery, setSearchQuery] = useState(() => searchParams.get("q") || "");
  const [studyLevelFilter, setStudyLevelFilter] = useState<string>("ALL");
  const [freshnessFilter, setFreshnessFilter] = useState<string>("ALL");

  useEffect(() => {
    setComparisonIds(getStoredComparisonIds());
  }, []);

  useEffect(() => {
    if (isLoading || isError) return;
    const validIds = new Set(scholarships.map((s) => s.id));
    setComparisonIds((prev) => {
      const pruned = prev.filter((id) => validIds.has(id));
      if (pruned.length !== prev.length) {
        saveStoredComparisonIds(pruned);
        return pruned;
      }
      return prev;
    });
  }, [scholarships, isLoading, isError]);

  useEffect(() => {
    const q = searchParams.get("q");
    if (q !== null) {
      setSearchQuery(q);
    }
  }, [searchParams]);

  const eligibilityByScholarshipId = useMemo(() => {
    const map = new Map<string, OverallEligibility>();
    for (const item of publishedEligibility?.items ?? []) {
      map.set(item.scholarship_id, item.overall_result);
    }
    return map;
  }, [publishedEligibility]);

  const handleToggleCompare = (id: string) => {
    let updated: string[];
    if (comparisonIds.includes(id)) {
      updated = comparisonIds.filter((item) => item !== id);
    } else {
      if (comparisonIds.length >= MAX_COMPARISON_SCHOLARSHIPS) {
        alert(
          `Comparison is limited to a maximum of ${MAX_COMPARISON_SCHOLARSHIPS} scholarships at a time.`
        );
        return;
      }
      updated = [...comparisonIds, id];
    }
    setComparisonIds(updated);
    saveStoredComparisonIds(updated);
  };

  const filtered = useMemo(() => {
    const query = searchQuery.trim().toLowerCase();
    return scholarships.filter((sch) => {
      const coverage = parseScholarshipCoverage(sch.coverage_details);
      const matchesSearch =
        query.length === 0 ||
        sch.title.toLowerCase().includes(query) ||
        sch.provider.toLowerCase().includes(query) ||
        (sch.description ?? "").toLowerCase().includes(query) ||
        (sch.fields_of_study ?? []).some((field) => field.toLowerCase().includes(query)) ||
        (coverage.coverageSummary ?? "").toLowerCase().includes(query);

      const matchesLevel =
        studyLevelFilter === "ALL" ||
        (sch.study_levels ?? []).some(
          (level) => level.toLowerCase() === studyLevelFilter.toLowerCase()
        );

      const freshness = (sch.freshness as FreshnessStatus | undefined) ?? FreshnessStatus.FRESH;
      const matchesFreshness = freshnessFilter === "ALL" || freshness === freshnessFilter;

      return matchesSearch && matchesLevel && matchesFreshness;
    });
  }, [scholarships, searchQuery, studyLevelFilter, freshnessFilter]);

  return (
    <div className="page-scholarships">
      <div className="page-header-row">
        <div>
          <h2>Malaysian Scholarship Directory</h2>
          <p className="page-subtitle">
            Published scholarships from verified official portals (Yayasan Khazanah, PETRONAS, JPA,
            Bank Negara Malaysia) with live freshness and deterministic criteria.
          </p>
        </div>

        {/* Floating / Header Compare Tray */}
        <div className="compare-tray-pill">
          <Scale size={16} />
          <span>
            Compare Queue: <strong>{comparisonIds.length}/3</strong>
          </span>
          {comparisonIds.length > 0 && (
            <Link to="/comparison">
              <Button size="sm">Compare Now ({comparisonIds.length})</Button>
            </Link>
          )}
        </div>
      </div>

      {/* Search and Filters Bar */}
      <div className="filter-bar-card">
        <div className="search-input-wrapper">
          <Search size={18} className="search-icon" />
          <Input
            placeholder="Search by scholarship title, sponsor, or field of study…"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
          />
        </div>

        <div className="filters-row">
          <div className="filter-item">
            <label htmlFor="scholarships-study-level" className="filter-label">
              Study Level:
            </label>
            <select
              id="scholarships-study-level"
              className="filter-select"
              value={studyLevelFilter}
              onChange={(e) => setStudyLevelFilter(e.target.value)}
            >
              <option value="ALL">All Levels</option>
              <option value={StudyLevel.UNDERGRADUATE}>Undergraduate</option>
              <option value={StudyLevel.POSTGRADUATE}>Postgraduate</option>
              <option value={StudyLevel.PRE_UNIVERSITY}>Pre-University</option>
              <option value={StudyLevel.SECONDARY}>Secondary</option>
            </select>
          </div>

          <div className="filter-item">
            <label htmlFor="scholarships-freshness" className="filter-label">
              Freshness Status:
            </label>
            <select
              id="scholarships-freshness"
              className="filter-select"
              value={freshnessFilter}
              onChange={(e) => setFreshnessFilter(e.target.value)}
            >
              <option value="ALL">All Freshness</option>
              <option value={FreshnessStatus.FRESH}>Fresh &amp; Verified Only</option>
              <option value={FreshnessStatus.UNCERTAIN}>Uncertain Freshness</option>
            </select>
          </div>

          <span className="results-count">
            Showing {filtered.length} of {scholarships.length} scholarships
          </span>
        </div>
      </div>

      {isLoading ? (
        <div className="filter-bar-card">
          <p className="text-muted">Loading published scholarships…</p>
        </div>
      ) : isError ? (
        <div className="filter-bar-card">
          <p className="text-muted">
            Unable to load published scholarships
            {error instanceof Error ? `: ${error.message}` : "."}
          </p>
          <Button size="sm" variant="outline" onClick={() => refetch()}>
            Retry
          </Button>
        </div>
      ) : filtered.length === 0 ? (
        <div className="filter-bar-card">
          <p className="text-muted">
            {scholarships.length === 0
              ? "No published scholarships are available yet. Approve an extracted scholarship in the Admin Console to publish it here."
              : "No scholarships match your current search and filter criteria."}
          </p>
        </div>
      ) : (
        /* Scholarship Cards Grid */
        <div className="scholarships-grid">
          {filtered.map((sch) => {
            const coverage = parseScholarshipCoverage(sch.coverage_details);
            const isComparing = comparisonIds.includes(sch.id);
            const overallResult = eligibilityByScholarshipId.get(sch.id);
            const freshness =
              (sch.freshness as FreshnessStatus | undefined) ?? FreshnessStatus.FRESH;

            return (
              <div key={sch.id} className="scholarship-card">
                <div className="card-top-meta">
                  <div className="meta-left">
                    <span className="provider-name">{sch.provider}</span>
                    {sch.application_cycle && (
                      <span className="cycle-badge">{sch.application_cycle}</span>
                    )}
                  </div>
                  <FreshnessBadge status={freshness} />
                </div>

                <h3 className="scholarship-title">
                  <Link to={`/scholarships/${sch.id}`}>{sch.title}</Link>
                </h3>

                <div className="card-attributes">
                  <div className="attr-row">
                    <span className="attr-label">Study Level:</span>
                    <span className="attr-val">{formatStudyLevels(sch)}</span>
                  </div>
                  <div className="attr-row">
                    <span className="attr-label">Target Fields:</span>
                    <span className="attr-val line-clamp-1">{formatFieldsOfStudy(sch)}</span>
                  </div>
                  <div className="attr-row">
                    <span className="attr-label">Financial Value:</span>
                    <span className="attr-val line-clamp-1">
                      {coverage.coverageSummary ?? sch.description ?? "Not specified"}
                    </span>
                  </div>
                  <div className="attr-row">
                    <span className="attr-label">Service Bond:</span>
                    <span className="attr-val">{coverage.bondLabel}</span>
                  </div>
                </div>

                <div className="timestamps-box">
                  <div className="timestamp-row">
                    <Clock size={12} />
                    <span>
                      Last Checked:{" "}
                      {formatScholarshipDate(sch.last_checked_at ?? sch.last_verified_at)}
                    </span>
                  </div>
                  <div className="timestamp-row">
                    <Calendar size={12} />
                    <span>
                      Last Human Review:{" "}
                      {formatScholarshipDate(sch.last_reviewed_at ?? sch.last_verified_at)}
                    </span>
                  </div>
                </div>

                <div className="eligibility-eval-box">
                  <span className="eval-heading">Rule 2 Match with Your Profile:</span>
                  {overallResult ? (
                    <OverallEligibilityBadge status={overallResult} />
                  ) : !isAuthenticated ? (
                    <span className="text-muted text-sm">Sign in to evaluate</span>
                  ) : !savedProfile ? (
                    <span className="text-muted text-sm">Complete profile to evaluate</span>
                  ) : (
                    <span className="text-muted text-sm">Open details to evaluate</span>
                  )}
                </div>

                <div className="card-footer-actions">
                  <button
                    type="button"
                    className={`btn-compare ${isComparing ? "selected" : ""}`}
                    onClick={() => handleToggleCompare(sch.id)}
                  >
                    <Scale size={14} />
                    <span>{isComparing ? "Comparing ✓" : "Compare"}</span>
                  </button>

                  <div className="footer-right-links">
                    <a
                      href={sch.official_portal_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="portal-link-btn"
                      title="External Official Submission Portal (Rule 7)"
                    >
                      Portal <ExternalLink size={12} />
                    </a>

                    <Link to={`/scholarships/${sch.id}`}>
                      <Button size="sm">
                        Details &amp; What-If <ArrowRight size={14} style={{ marginLeft: 4 }} />
                      </Button>
                    </Link>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
