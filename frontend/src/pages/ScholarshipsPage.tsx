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
import { useMyProfile } from "../features/profile/hooks";
import {
  evaluateEligibility,
  getStoredComparisonIds,
  getStoredScholarships,
  MockScholarship,
  MockStudentProfile,
  saveStoredComparisonIds,
} from "../mock/mockData";
import { FreshnessStatus, StudyLevel } from "../types";

export const ScholarshipsPage: React.FC = () => {
  const [searchParams] = useSearchParams();
  const { user, isAuthenticated } = useAuth();
  const { data: savedProfile } = useMyProfile(isAuthenticated);

  const [scholarships, setScholarships] = useState<MockScholarship[]>(getStoredScholarships());
  const [comparisonIds, setComparisonIds] = useState<string[]>(getStoredComparisonIds());

  // Search & Filter state
  const [searchQuery, setSearchQuery] = useState(() => searchParams.get("q") || "");
  const [studyLevelFilter, setStudyLevelFilter] = useState<string>("ALL");
  const [freshnessFilter, setFreshnessFilter] = useState<string>("ALL");

  useEffect(() => {
    setScholarships(getStoredScholarships());
    setComparisonIds(getStoredComparisonIds());
  }, []);

  useEffect(() => {
    const q = searchParams.get("q");
    if (q !== null) {
      setSearchQuery(q);
    }
  }, [searchParams]);

  const evalProfile = useMemo<MockStudentProfile>(
    () => ({
      id: savedProfile?.id ?? "guest-profile",
      user_id: savedProfile?.user_id ?? "guest",
      full_name: user?.full_name ?? "Guest",
      email: user?.email ?? "",
      study_level: savedProfile?.study_level ?? StudyLevel.UNDERGRADUATE,
      nationality: savedProfile?.nationality ?? savedProfile?.citizenship ?? "",
      citizenship: savedProfile?.citizenship ?? savedProfile?.nationality ?? "",
      state_of_origin: savedProfile?.state_of_origin ?? "",
      field_of_study: savedProfile?.field_of_study ?? "",
      intended_field: savedProfile?.intended_field ?? "",
      cgpa: savedProfile?.cgpa != null ? savedProfile.cgpa : Number.NaN,
      household_income: savedProfile?.household_income ?? null,
      academic_results: (savedProfile?.academic_results as Record<string, string>) ?? {},
    }),
    [savedProfile, user?.full_name, user?.email]
  );

  const handleToggleCompare = (id: string) => {
    let updated: string[];
    if (comparisonIds.includes(id)) {
      updated = comparisonIds.filter((item) => item !== id);
    } else {
      if (comparisonIds.length >= 3) {
        alert("Comparison is limited to a maximum of 3 scholarships at a time.");
        return;
      }
      updated = [...comparisonIds, id];
    }
    setComparisonIds(updated);
    saveStoredComparisonIds(updated);
  };

  const filtered = scholarships.filter((s) => {
    const matchesSearch =
      s.title.toLowerCase().includes(searchQuery.toLowerCase()) ||
      s.provider.toLowerCase().includes(searchQuery.toLowerCase()) ||
      s.field_of_study.toLowerCase().includes(searchQuery.toLowerCase());

    const matchesLevel = studyLevelFilter === "ALL" || s.study_level === studyLevelFilter;
    const matchesFreshness = freshnessFilter === "ALL" || s.freshness === freshnessFilter;

    return matchesSearch && matchesLevel && matchesFreshness;
  });

  return (
    <div className="page-scholarships">
      <div className="page-header-row">
        <div>
          <h2>Malaysian Scholarship Directory</h2>
          <p className="page-subtitle">
            Curated from official portals (Yayasan Khazanah, Yayasan PETRONAS, JPA, BNM) with
            verified freshness and deterministic criteria.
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

      {/* Scholarship Cards Grid */}
      <div className="scholarships-grid">
        {filtered.map((sch) => {
          const evalResult = evaluateEligibility(sch, evalProfile);
          const isComparing = comparisonIds.includes(sch.id);

          return (
            <div key={sch.id} className="scholarship-card">
              <div className="card-top-meta">
                <div className="meta-left">
                  <span className="provider-name">{sch.provider}</span>
                  <span className="cycle-badge">{sch.application_cycle}</span>
                </div>
                <FreshnessBadge status={sch.freshness} />
              </div>

              <h3 className="scholarship-title">
                <Link to={`/scholarships/${sch.id}`}>{sch.title}</Link>
              </h3>

              <div className="card-attributes">
                <div className="attr-row">
                  <span className="attr-label">Study Level:</span>
                  <span className="attr-val">{sch.study_level}</span>
                </div>
                <div className="attr-row">
                  <span className="attr-label">Target Fields:</span>
                  <span className="attr-val line-clamp-1">{sch.field_of_study}</span>
                </div>
                <div className="attr-row">
                  <span className="attr-label">Financial Value:</span>
                  <span className="attr-val line-clamp-1">{sch.coverage_summary}</span>
                </div>
                <div className="attr-row">
                  <span className="attr-label">Service Bond:</span>
                  <span className="attr-val">{sch.bond_duration_years} years obligation</span>
                </div>
              </div>

              <div className="timestamps-box">
                <div className="timestamp-row">
                  <Clock size={12} />
                  <span>Last Checked: {sch.last_successful_check}</span>
                </div>
                <div className="timestamp-row">
                  <Calendar size={12} />
                  <span>Last Human Review: {sch.last_review_at}</span>
                </div>
              </div>

              <div className="eligibility-eval-box">
                <span className="eval-heading">Rule 2 Match with Your Profile:</span>
                <OverallEligibilityBadge status={evalResult.overall} />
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
    </div>
  );
};
