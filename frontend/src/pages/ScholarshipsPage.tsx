import React, { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  ArrowRight,
  Calendar,
  Clock,
  ExternalLink,
  Scale,
  Search,
} from "lucide-react";
import {
  CoverageTierBadge,
  FreshnessBadge,
  OverallEligibilityBadge,
} from "../components/StatusBadges";
import { Badge, Button, Input } from "../components/ui";
import { useAuth } from "../features/auth/AuthContext";
import {
  useMyProfile,
  usePublishedEligibility,
  usePublishedScholarships,
} from "../features/profile/hooks";
import { useComparisonQueue } from "../features/profile/useComparisonQueue";
import { FreshnessStatus, OverallEligibility, StudyLevel } from "../types";
import { MAX_COMPARISON_SCHOLARSHIPS } from "../utils/comparisonStorage";
import {
  CANONICAL_STUDY_LEVELS,
  formatFieldsOfStudy,
  formatScholarshipDate,
  getNormalizedStudyLevels,
  parseScholarshipCoverage,
  sanitizeExternalPortalUrl,
} from "../utils/scholarshipCoverage";

function parseStudyLevelParam(raw: string | null): string {
  if (!raw) return "ALL";
  const match = CANONICAL_STUDY_LEVELS.find(
    (level) => level.toLowerCase() === raw.trim().toLowerCase()
  );
  return match ?? "ALL";
}

export const ScholarshipsPage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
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

  const { comparisonIds, setComparisonIds } = useComparisonQueue(
    scholarships,
    isLoading,
    isError
  );

  // Search & Filter state
  const [searchQuery, setSearchQuery] = useState(() => searchParams.get("q") || "");
  const [studyLevelFilter, setStudyLevelFilter] = useState<string>(() =>
    parseStudyLevelParam(searchParams.get("study_level"))
  );
  const [freshnessFilter, setFreshnessFilter] = useState<string>("ALL");
  const lastUrlQueryRef = useRef<string | null>(searchParams.get("q"));

  useEffect(() => {
    const q = searchParams.get("q");
    if (q !== lastUrlQueryRef.current) {
      lastUrlQueryRef.current = q;
      setSearchQuery(q ?? "");
    }
    setStudyLevelFilter(parseStudyLevelParam(searchParams.get("study_level")));
  }, [searchParams]);

  const handleStudyLevelChange = (nextLevel: string) => {
    setStudyLevelFilter(nextLevel);
    const nextParams = new URLSearchParams(searchParams);
    const trimmedQuery = searchQuery.trim();
    if (trimmedQuery) {
      nextParams.set("q", trimmedQuery);
    } else {
      nextParams.delete("q");
    }
    lastUrlQueryRef.current = trimmedQuery || null;
    if (nextLevel === "ALL") {
      nextParams.delete("study_level");
    } else {
      nextParams.set("study_level", nextLevel);
    }
    setSearchParams(nextParams, { replace: true });
  };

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
  };

  const scholarshipMetaById = useMemo(
    () =>
      new Map(
        scholarships.map((sch) => [
          sch.id,
          {
            coverage: parseScholarshipCoverage(sch.coverage_details),
            studyLevels: getNormalizedStudyLevels(sch),
          },
        ])
      ),
    [scholarships]
  );

  const studyLevelCounts = useMemo(() => {
    const counts: Record<StudyLevel, number> = {
      [StudyLevel.SECONDARY]: 0,
      [StudyLevel.PRE_UNIVERSITY]: 0,
      [StudyLevel.UNDERGRADUATE]: 0,
      [StudyLevel.POSTGRADUATE]: 0,
    };
    for (const meta of scholarshipMetaById.values()) {
      for (const level of meta.studyLevels) {
        counts[level] += 1;
      }
    }
    return counts;
  }, [scholarshipMetaById]);

  const filtered = useMemo(() => {
    const query = searchQuery.trim().toLowerCase();
    return scholarships.filter((sch) => {
      const meta = scholarshipMetaById.get(sch.id);
      const coverage = meta?.coverage ?? parseScholarshipCoverage(sch.coverage_details);
      const levels = meta?.studyLevels ?? getNormalizedStudyLevels(sch);
      const matchesSearch =
        query.length === 0 ||
        sch.title.toLowerCase().includes(query) ||
        sch.provider.toLowerCase().includes(query) ||
        (sch.description ?? "").toLowerCase().includes(query) ||
        levels.some((level) => level.toLowerCase().includes(query)) ||
        (sch.fields_of_study ?? []).some((field) => field.toLowerCase().includes(query)) ||
        (coverage.coverageTierLabel ?? "").toLowerCase().includes(query) ||
        (coverage.coverageSummary ?? "").toLowerCase().includes(query) ||
        (coverage.sourceExcerpt ?? "").toLowerCase().includes(query);

      const matchesLevel =
        studyLevelFilter === "ALL" ||
        levels.some((level) => level.toLowerCase() === studyLevelFilter.toLowerCase());

      const freshness = (sch.freshness as FreshnessStatus | undefined) ?? FreshnessStatus.FRESH;
      const matchesFreshness = freshnessFilter === "ALL" || freshness === freshnessFilter;

      return matchesSearch && matchesLevel && matchesFreshness;
    });
  }, [scholarships, scholarshipMetaById, searchQuery, studyLevelFilter, freshnessFilter]);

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
              onChange={(e) => handleStudyLevelChange(e.target.value)}
            >
              <option value="ALL">All Levels ({scholarships.length})</option>
              {CANONICAL_STUDY_LEVELS.map((level) => (
                <option key={level} value={level}>
                  {level} ({studyLevelCounts[level]})
                </option>
              ))}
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

        <div
          className="selectors-list"
          role="group"
          aria-label="Quick filter by study level"
          style={{ marginTop: "0.75rem" }}
        >
          <button
            type="button"
            className={`selector-chip ${studyLevelFilter === "ALL" ? "selected" : ""}`}
            aria-pressed={studyLevelFilter === "ALL"}
            onClick={() => handleStudyLevelChange("ALL")}
          >
            All Levels ({scholarships.length})
          </button>
          {CANONICAL_STUDY_LEVELS.map((level) => {
            const active = studyLevelFilter === level;
            return (
              <button
                key={level}
                type="button"
                className={`selector-chip ${active ? "selected" : ""}`}
                aria-pressed={active}
                onClick={() => handleStudyLevelChange(active ? "ALL" : level)}
              >
                {level} ({studyLevelCounts[level]})
              </button>
            );
          })}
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
            const meta = scholarshipMetaById.get(sch.id);
            const coverage = meta?.coverage ?? parseScholarshipCoverage(sch.coverage_details);
            const studyLevels = meta?.studyLevels ?? [];
            const safePortalUrl = sanitizeExternalPortalUrl(sch.official_portal_url);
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
                    <span
                      className="attr-val"
                      style={{ display: "inline-flex", flexWrap: "wrap", gap: "0.35rem" }}
                    >
                      {studyLevels.length > 0
                        ? studyLevels.map((level) => (
                            <Badge key={level} variant="neutral">
                              {level}
                            </Badge>
                          ))
                        : "Not specified"}
                    </span>
                  </div>
                  <div className="attr-row">
                    <span className="attr-label">Target Fields:</span>
                    <span className="attr-val line-clamp-1">{formatFieldsOfStudy(sch)}</span>
                  </div>
                  <div className="attr-row">
                    <span className="attr-label">Financial Value:</span>
                    <span
                      className="attr-val"
                      style={{
                        display: "inline-flex",
                        flexWrap: "wrap",
                        alignItems: "center",
                        gap: "0.35rem",
                      }}
                    >
                      <CoverageTierBadge tier={coverage.coverageTier} fallback="Not specified" />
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
                    {safePortalUrl && (
                      <a
                        href={safePortalUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="portal-link-btn"
                        title="External Official Submission Portal (Rule 7)"
                      >
                        Portal <ExternalLink size={12} />
                      </a>
                    )}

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
