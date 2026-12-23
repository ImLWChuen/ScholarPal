import React, { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  AlertCircle,
  ArrowRight,
  Banknote,
  Calendar,
  Check,
  ChevronDown,
  Clock,
  ExternalLink,
  FileText,
  Gift,
  Globe,
  GraduationCap,
  MapPin,
  RotateCcw,
  Scale,
  Search,
  SlidersHorizontal,
  Wallet,
  X,
} from "lucide-react";
import { extractComparisonConflict } from "../api/comparisons";
import { parseProfileApiError } from "../api/profiles";
import { ApplicationStatusBadge, FreshnessBadge } from "../components/StatusBadges";
import { Button, ToggleSwitch } from "../components/ui";
import { useAuth } from "../features/auth/AuthContext";
import {
  useAddComparisonBoardItem,
  useComparisonBoard,
  useRemoveComparisonBoardItem,
} from "../features/comparison/hooks";
import {
  useMyProfile,
  usePublishedEligibility,
  usePublishedScholarships,
} from "../features/profile/hooks";
import { FreshnessStatus, OverallEligibility, RequirementOutcome, StudyLevel } from "../types";
import type { EligibilityEvaluationResult } from "../types/api";
import {
  CANONICAL_DESTINATIONS,
  CANONICAL_STUDY_LEVELS,
  formatDeadlineDisplay,
  formatFieldsOfStudy,
  formatScholarshipDate,
  getNormalizedStudyLevels,
  matchesStudyDestination,
  normalizeDestinationLabel,
  parseScholarshipCoverage,
  resolveEffectiveApplicationStatus,
  sanitizeExternalPortalUrl,
} from "../utils/scholarshipCoverage";

type SortMode = "default" | "deadline_asc" | "title_asc";

function parseDestinationParam(raw: string | null): string {
  const normalized = normalizeDestinationLabel(raw);
  return normalized || "ALL";
}

function parseStudyLevelParam(raw: string | null): string {
  if (!raw) return "ALL";
  const match = CANONICAL_STUDY_LEVELS.find(
    (level) => level.toLowerCase() === raw.trim().toLowerCase()
  );
  return match ?? "ALL";
}

function formatRelativePosted(iso: string | null | undefined): string {
  if (!iso) return "Posted recently";
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return "Posted recently";
  const diffMs = Date.now() - ms;
  if (diffMs < 0) return "Posted recently";
  const mins = Math.floor(diffMs / 60_000);
  if (mins < 60) return mins <= 1 ? "Posted just now" : `Posted ${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `Posted ${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days === 1) return "Posted 1 day ago";
  if (days < 7) return `Posted ${days} days ago`;
  const weeks = Math.floor(days / 7);
  if (weeks < 5) return weeks === 1 ? "Posted 1 week ago" : `Posted ${weeks} weeks ago`;
  if (days < 365) {
    const months = Math.max(1, Math.floor(days / 30));
    return months === 1 ? "Posted 1 month ago" : `Posted ${months} months ago`;
  }
  const years = Math.floor(days / 365);
  return years === 1 ? "Posted 1 year ago" : `Posted ${years} years ago`;
}

interface ProviderBannerTheme {
  variant: "khazanah" | "jpa" | "petronas" | "bnm" | "sarawak" | "default";
  monogram: string;
  label: string;
}

function getProviderBannerTheme(provider: string): ProviderBannerTheme {
  const lower = provider.toLowerCase();
  if (lower.includes("khazanah")) {
    return { variant: "khazanah", monogram: "YK", label: "Yayasan Khazanah" };
  }
  if (lower.includes("jpa") || lower.includes("perkhidmatan awam")) {
    return { variant: "jpa", monogram: "JPA", label: "Jabatan Perkhidmatan Awam" };
  }
  if (lower.includes("petronas")) {
    return { variant: "petronas", monogram: "PETRONAS", label: "PETRONAS" };
  }
  if (lower.includes("bank negara") || lower.includes("bnm")) {
    return { variant: "bnm", monogram: "BNM", label: "Bank Negara Malaysia" };
  }
  if (lower.includes("sarawak")) {
    return { variant: "sarawak", monogram: "YS", label: "Yayasan Sarawak" };
  }
  const words = provider.trim().split(/\s+/).filter(Boolean);
  const monogram =
    words.length >= 2
      ? `${words[0][0]}${words[1][0]}`.toUpperCase()
      : (provider.slice(0, 3) || "SP").toUpperCase();
  return { variant: "default", monogram, label: provider || "Scholarship Sponsor" };
}

export const ScholarshipsPage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const { isAuthenticated, user } = useAuth();
  const isAdmin = user?.role === "administrator";
  const isStudent = isAuthenticated && !isAdmin;

  const [showClosed, setShowClosed] = useState<boolean>(false);

  const { data: savedProfile } = useMyProfile(isStudent);
  const {
    data: scholarships = [],
    isLoading,
    isError,
    error,
    refetch,
  } = usePublishedScholarships(true, showClosed);
  const { data: publishedEligibility } = usePublishedEligibility(
    isStudent && Boolean(savedProfile),
    showClosed
  );
  const { data: comparisonBoard } = useComparisonBoard(undefined, isStudent);
  const addComparisonMutation = useAddComparisonBoardItem();
  const removeComparisonMutation = useRemoveComparisonBoardItem();

  const comparisonIds = useMemo(
    () =>
      (comparisonBoard?.items ?? [])
        .filter((item) => item.item_type === "scholarship")
        .map((item) => item.item_id),
    [comparisonBoard]
  );
  const totalBoardSlots = comparisonBoard?.items?.length ?? 0;

  // Search, Filter & Sort state
  const [destinationFilter, setDestinationFilter] = useState<string>(() =>
    parseDestinationParam(searchParams.get("destination"))
  );
  const [filtersOpen, setFiltersOpen] = useState<boolean>(false);
  const [searchQuery, setSearchQuery] = useState(() => searchParams.get("q") || "");
  const [studyLevelFilter, setStudyLevelFilter] = useState<string>(() =>
    parseStudyLevelParam(searchParams.get("study_level"))
  );
  const [freshnessFilter, setFreshnessFilter] = useState<string>("ALL");
  const skipNextSearchSyncRef = useRef(false);
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const filterToggleBtnRef = useRef<HTMLButtonElement | null>(null);
  const [eligibilityFilter, setEligibilityFilter] = useState<string>("ALL");
  const [sortMode, setSortMode] = useState<SortMode>("default");
  const [compareNotice, setCompareNotice] = useState<string | null>(null);

  const activeFilterCount =
    (destinationFilter !== "ALL" ? 1 : 0) +
    (studyLevelFilter !== "ALL" ? 1 : 0) +
    (freshnessFilter !== "ALL" ? 1 : 0) +
    (eligibilityFilter !== "ALL" ? 1 : 0) +
    (sortMode !== "default" ? 1 : 0) +
    (showClosed ? 1 : 0);

  const updateUrlParams = (mutate: (params: URLSearchParams) => void) => {
    const nextParams = new URLSearchParams(searchParams);
    mutate(nextParams);
    if (nextParams.toString() !== searchParams.toString()) {
      skipNextSearchSyncRef.current = true;
      setSearchParams(nextParams, { replace: true });
    }
  };

  const handleResetFilters = () => {
    setDestinationFilter("ALL");
    setStudyLevelFilter("ALL");
    updateUrlParams((params) => {
      params.delete("study_level");
      params.delete("destination");
    });
    setFreshnessFilter("ALL");
    setEligibilityFilter("ALL");
    setSortMode("default");
    setShowClosed(false);
    filterToggleBtnRef.current?.focus();
  };

  useEffect(() => {
    if (skipNextSearchSyncRef.current) {
      skipNextSearchSyncRef.current = false;
    } else {
      setSearchQuery(searchParams.get("q") ?? "");
    }
    setStudyLevelFilter(parseStudyLevelParam(searchParams.get("study_level")));
    setDestinationFilter(parseDestinationParam(searchParams.get("destination")));
  }, [searchParams]);

  const handleDestinationChange = (nextDestination: string) => {
    const normalized = nextDestination === "ALL" ? "ALL" : normalizeDestinationLabel(nextDestination) || "ALL";
    setDestinationFilter(normalized);
    updateUrlParams((params) => {
      if (normalized === "ALL") params.delete("destination");
      else params.set("destination", normalized);
    });
  };

  const handleSearchQueryChange = (nextValue: string) => {
    setSearchQuery(nextValue);
    updateUrlParams((params) => {
      const trimmed = nextValue.trim();
      if (trimmed) params.set("q", trimmed);
      else params.delete("q");
    });
  };

  const handleStudyLevelChange = (nextLevel: string) => {
    setStudyLevelFilter(nextLevel);
    updateUrlParams((params) => {
      const trimmedQuery = searchQuery.trim();
      if (trimmedQuery) params.set("q", trimmedQuery);
      else params.delete("q");
      if (nextLevel === "ALL") params.delete("study_level");
      else params.set("study_level", nextLevel);
    });
  };

  const eligibilityEvalByScholarshipId = useMemo(() => {
    const map = new Map<string, EligibilityEvaluationResult>();
    if (!isStudent || !savedProfile) {
      return map;
    }
    for (const item of publishedEligibility?.items ?? []) {
      map.set(item.scholarship_id, item);
    }
    return map;
  }, [isStudent, savedProfile, publishedEligibility]);

  const eligibilityByScholarshipId = useMemo(() => {
    const map = new Map<string, OverallEligibility>();
    for (const [schId, item] of eligibilityEvalByScholarshipId.entries()) {
      map.set(schId, item.overall_result);
    }
    return map;
  }, [eligibilityEvalByScholarshipId]);

  const [burstingIds, setBurstingIds] = useState<Record<string, boolean>>({});
  const burstTimersRef = useRef<Record<string, number>>({});

  useEffect(() => {
    return () => {
      Object.values(burstTimersRef.current).forEach((t) => window.clearTimeout(t));
    };
  }, []);

  const triggerSaveBurst = (id: string) => {
    setBurstingIds((prev) => ({ ...prev, [id]: true }));
    if (burstTimersRef.current[id]) window.clearTimeout(burstTimersRef.current[id]);
    burstTimersRef.current[id] = window.setTimeout(() => {
      setBurstingIds((prev) => {
        const next = { ...prev };
        delete next[id];
        return next;
      });
      delete burstTimersRef.current[id];
    }, 420);
  };

  const handleToggleCompare = async (id: string) => {
    if (!isStudent) return;
    setCompareNotice(null);
    if (comparisonIds.includes(id)) {
      try {
        await removeComparisonMutation.mutateAsync({ itemType: "scholarship", itemId: id });
      } catch (err) {
        setCompareNotice(parseProfileApiError(err).message);
      }
      return;
    }
    triggerSaveBurst(id);
    try {
      await addComparisonMutation.mutateAsync({ item_type: "scholarship", item_id: id });
    } catch (err) {
      const conflict = extractComparisonConflict(err);
      if (conflict?.code === "comparison_limit_reached") {
        setCompareNotice(
          "Your comparison board already has 3 items. Open the Compare page to replace a slot."
        );
        return;
      }
      setCompareNotice(parseProfileApiError(err).message);
    }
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

  const { destinationOptions, selectedDestinationValue } = useMemo(() => {
    const displayByLower = new Map<string, string>();
    for (const label of CANONICAL_DESTINATIONS) {
      displayByLower.set(label.toLowerCase(), label);
    }
    for (const sch of scholarships) {
      for (const raw of sch.study_destinations ?? []) {
        const label = normalizeDestinationLabel(raw);
        if (!label) continue;
        const key = label.toLowerCase();
        if (!displayByLower.has(key)) {
          displayByLower.set(key, label);
        }
      }
    }
    let resolvedSelected = destinationFilter;
    if (destinationFilter !== "ALL") {
      const key = destinationFilter.toLowerCase();
      const existingLabel = displayByLower.get(key);
      if (existingLabel) {
        resolvedSelected = existingLabel;
      } else {
        displayByLower.set(key, destinationFilter);
      }
    }

    const ordered: { value: string; count: number }[] = [];
    const selectedLower = destinationFilter !== "ALL" ? destinationFilter.toLowerCase() : "";
    for (const [key, displayLabel] of displayByLower.entries()) {
      const count = scholarships.filter((sch) =>
        matchesStudyDestination(sch.study_destinations, displayLabel)
      ).length;
      if (count > 0 || key === selectedLower) {
        ordered.push({ value: displayLabel, count });
      }
    }
    return { destinationOptions: ordered, selectedDestinationValue: resolvedSelected };
  }, [scholarships, destinationFilter]);

  const filtered = useMemo(() => {
    const query = searchQuery.trim().toLowerCase();
    const list = scholarships.filter((sch) => {
      const meta = scholarshipMetaById.get(sch.id);
      const coverage = meta?.coverage ?? parseScholarshipCoverage(sch.coverage_details);
      const levels = meta?.studyLevels ?? getNormalizedStudyLevels(sch);
      const matchesSearch =
        query.length === 0 ||
        sch.title.toLowerCase().includes(query) ||
        sch.provider.toLowerCase().includes(query) ||
        (sch.description ?? "").toLowerCase().includes(query) ||
        levels.some((level) => level.toLowerCase().includes(query)) ||
        (sch.study_destinations ?? []).some((dest) => dest.toLowerCase().includes(query)) ||
        (sch.fields_of_study ?? []).some((field) => field.toLowerCase().includes(query)) ||
        (coverage.coverageTierLabel ?? "").toLowerCase().includes(query) ||
        (coverage.coverageSummary ?? "").toLowerCase().includes(query) ||
        (coverage.sourceExcerpt ?? "").toLowerCase().includes(query);

      const matchesDestination =
        destinationFilter === "ALL" ||
        matchesStudyDestination(sch.study_destinations, destinationFilter);

      const matchesLevel =
        studyLevelFilter === "ALL" ||
        levels.some((level) => level.toLowerCase() === studyLevelFilter.toLowerCase());

      const freshness = (sch.freshness as FreshnessStatus | undefined) ?? FreshnessStatus.FRESH;
      const matchesFreshness = freshnessFilter === "ALL" || freshness === freshnessFilter;

      const overall = eligibilityByScholarshipId.get(sch.id);
      const matchesEligibility =
        eligibilityFilter === "ALL" || overall === eligibilityFilter;

      return (
        matchesSearch &&
        matchesDestination &&
        matchesLevel &&
        matchesFreshness &&
        matchesEligibility
      );
    });
    if (sortMode === "title_asc") {
      return [...list].sort((a, b) => a.title.localeCompare(b.title));
    }
    if (sortMode === "deadline_asc") {
      return [...list].sort((a, b) => {
        const aMs = a.deadline ? Date.parse(a.deadline) : Number.POSITIVE_INFINITY;
        const bMs = b.deadline ? Date.parse(b.deadline) : Number.POSITIVE_INFINITY;
        return aMs - bMs;
      });
    }
    return list;
  }, [
    scholarships,
    scholarshipMetaById,
    eligibilityByScholarshipId,
    searchQuery,
    destinationFilter,
    studyLevelFilter,
    freshnessFilter,
    eligibilityFilter,
    sortMode,
  ]);

  return (
    <div className="page-scholarships">
      <div className="page-header-row sp-dir-header">
        <div className="sp-dir-title-group">
          <h2>Scholarship Directory</h2>
        </div>

        {/* Floating / Header Compare Tray (students only) */}
        {isStudent && (
          <div className="compare-tray-pill">
            <Scale size={16} />
            <span>
              Compare Board: <strong>{totalBoardSlots}/3</strong>
            </span>
            {totalBoardSlots > 0 && (
              <Link to="/comparison">
                <Button size="sm">Compare Now ({totalBoardSlots})</Button>
              </Link>
            )}
          </div>
        )}
      </div>

      {compareNotice && (
        <div className="alert-banner warning-banner" role="status" style={{ marginBottom: "1rem" }}>
          <AlertCircle size={16} />
          <span>{compareNotice}</span>
          <Link to="/comparison" className="portal-link text-sm" style={{ marginLeft: "auto" }}>
            Open Compare Board →
          </Link>
        </div>
      )}

      {/* Modern Collapsible Search & Filters Bar */}
      <div className="filter-bar-card sp-dir-filter-shell">
        <div className="sp-dir-toolbar">
          <div className="sp-dir-search-box">
            <Search size={17} className="sp-dir-search-icon" aria-hidden="true" />
            <input
              ref={searchInputRef}
              type="text"
              className="sp-dir-search-input"
              placeholder="Search by scholarship title, sponsor, or field of study…"
              value={searchQuery}
              onChange={(e) => handleSearchQueryChange(e.target.value)}
              aria-label="Search scholarships"
            />
            {searchQuery && (
              <button
                type="button"
                className="sp-dir-search-clear"
                onClick={() => {
                  handleSearchQueryChange("");
                  searchInputRef.current?.focus();
                }}
                aria-label="Clear search"
              >
                <X size={14} aria-hidden="true" />
              </button>
            )}
          </div>

          <div className="sp-dir-toolbar-right">
            <div className="sp-region-picker">
              <MapPin size={15} className="sp-region-icon" aria-hidden="true" />
              <label htmlFor="scholarships-region" className="sr-only">
                Study Destination
              </label>
              <select
                id="scholarships-region"
                className="sp-region-select"
                aria-label="Filter by study destination"
                value={selectedDestinationValue}
                onChange={(e) => handleDestinationChange(e.target.value)}
              >
                <option value="ALL">All Destinations ({scholarships.length})</option>
                {destinationOptions.map((dest) => (
                  <option key={dest.value} value={dest.value}>
                    {dest.value} ({dest.count})
                  </option>
                ))}
              </select>
            </div>

            <ToggleSwitch
              checked={showClosed}
              onChange={setShowClosed}
              label="Show closed / past cycles"
              className="sp-closed-toggle"
            />

            <button
              ref={filterToggleBtnRef}
              type="button"
              className={`sp-filter-toggle-btn ${filtersOpen ? "is-open" : ""} ${activeFilterCount > 0 ? "has-active" : ""}`}
              aria-expanded={filtersOpen}
              aria-controls="sp-dir-filters-panel"
              onClick={() => setFiltersOpen((prev) => !prev)}
            >
              <SlidersHorizontal size={15} aria-hidden="true" />
              <span>Filters</span>
              {activeFilterCount > 0 && (
                <span className="sp-filter-count-badge">{activeFilterCount}</span>
              )}
              <ChevronDown size={15} className="sp-filter-chevron" aria-hidden="true" />
            </button>

            <span className="results-count sp-dir-count">
              Showing {filtered.length} of {scholarships.length} scholarships
            </span>
          </div>
        </div>

        {!filtersOpen && activeFilterCount > 0 && (
          <div className="sp-dir-active-tags" aria-label="Active filters">
            {destinationFilter !== "ALL" && (
              <button
                type="button"
                className="sp-active-tag"
                onClick={() => {
                  handleDestinationChange("ALL");
                  filterToggleBtnRef.current?.focus();
                }}
              >
                <span>Destination: {selectedDestinationValue}</span>
                <X size={12} aria-hidden="true" />
              </button>
            )}
            {studyLevelFilter !== "ALL" && (
              <button
                type="button"
                className="sp-active-tag"
                onClick={() => {
                  handleStudyLevelChange("ALL");
                  filterToggleBtnRef.current?.focus();
                }}
              >
                <span>Level: {studyLevelFilter}</span>
                <X size={12} aria-hidden="true" />
              </button>
            )}
            {freshnessFilter !== "ALL" && (
              <button
                type="button"
                className="sp-active-tag"
                onClick={() => {
                  setFreshnessFilter("ALL");
                  filterToggleBtnRef.current?.focus();
                }}
              >
                <span>
                  Freshness:{" "}
                  {freshnessFilter === FreshnessStatus.FRESH ? "Fresh & Verified" : "Uncertain"}
                </span>
                <X size={12} aria-hidden="true" />
              </button>
            )}
            {eligibilityFilter !== "ALL" && (
              <button
                type="button"
                className="sp-active-tag"
                onClick={() => {
                  setEligibilityFilter("ALL");
                  filterToggleBtnRef.current?.focus();
                }}
              >
                <span>Eligibility: {eligibilityFilter}</span>
                <X size={12} aria-hidden="true" />
              </button>
            )}
            {sortMode !== "default" && (
              <button
                type="button"
                className="sp-active-tag"
                onClick={() => {
                  setSortMode("default");
                  filterToggleBtnRef.current?.focus();
                }}
              >
                <span>
                  Sort: {sortMode === "deadline_asc" ? "Nearest Deadline" : "Title (A–Z)"}
                </span>
                <X size={12} aria-hidden="true" />
              </button>
            )}
            <button type="button" className="sp-reset-link" onClick={handleResetFilters}>
              <RotateCcw size={12} aria-hidden="true" />
              <span>Reset</span>
            </button>
          </div>
        )}

        {filtersOpen && (
          <div id="sp-dir-filters-panel" className="sp-dir-collapse-panel">
            <div className="sp-dir-controls-grid">
              <div className="sp-dir-control">
                <label htmlFor="scholarships-study-level" className="sp-dir-control-label">
                  Study Level:
                </label>
                <select
                  id="scholarships-study-level"
                  className="filter-select sp-dir-select"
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

              <div className="sp-dir-control">
                <label htmlFor="scholarships-freshness" className="sp-dir-control-label">
                  Freshness Status:
                </label>
                <select
                  id="scholarships-freshness"
                  className="filter-select sp-dir-select"
                  value={freshnessFilter}
                  onChange={(e) => setFreshnessFilter(e.target.value)}
                >
                  <option value="ALL">All Freshness</option>
                  <option value={FreshnessStatus.FRESH}>Fresh &amp; Verified Only</option>
                  <option value={FreshnessStatus.UNCERTAIN}>Uncertain Freshness</option>
                </select>
              </div>

              {isStudent && savedProfile && (
                <div className="sp-dir-control">
                  <label htmlFor="scholarships-eligibility" className="sp-dir-control-label">
                    Eligibility:
                  </label>
                  <select
                    id="scholarships-eligibility"
                    className="filter-select sp-dir-select"
                    value={eligibilityFilter}
                    onChange={(e) => setEligibilityFilter(e.target.value)}
                  >
                    <option value="ALL">All Outcomes</option>
                    <option value={OverallEligibility.MEETS_RECORDED_REQUIREMENTS}>
                      Meets Requirements
                    </option>
                    <option value={OverallEligibility.NEEDS_CLARIFICATION}>
                      Needs Clarification
                    </option>
                    <option value={OverallEligibility.DOES_NOT_MEET_RECORDED_REQUIREMENTS}>
                      Does Not Meet
                    </option>
                  </select>
                </div>
              )}

              <div className="sp-dir-control">
                <label htmlFor="scholarships-sort" className="sp-dir-control-label">
                  Sort:
                </label>
                <select
                  id="scholarships-sort"
                  className="filter-select sp-dir-select"
                  value={sortMode}
                  onChange={(e) => setSortMode(e.target.value as SortMode)}
                >
                  <option value="default">Featured</option>
                  <option value="deadline_asc">Nearest Deadline</option>
                  <option value="title_asc">Title (A–Z)</option>
                </select>
              </div>
            </div>

            <div className="sp-dir-panel-footer">
              <div
                className="selectors-list"
                role="group"
                aria-label="Quick filter by study level"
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

              {activeFilterCount > 0 && (
                <button type="button" className="sp-reset-link" onClick={handleResetFilters}>
                  <RotateCcw size={13} aria-hidden="true" />
                  <span>Reset filters</span>
                </button>
              )}
            </div>
          </div>
        )}
      </div>

      {isLoading ? (
        <div
          className="sp-skel-grid"
          role="status"
          aria-busy="true"
          aria-label="Loading published scholarships"
        >
          {[0, 1, 2].map((idx) => (
            <div key={idx} className="sp-skel-card sp-skel-shimmer">
              <div className="sp-skel-banner" />
              <div className="sp-skel-line is-title" />
              <div className="sp-skel-line is-sub" />
              <div className="sp-skel-meta-grid">
                <div className="sp-skel-meta-box" />
                <div className="sp-skel-meta-box" />
                <div className="sp-skel-meta-box" />
                <div className="sp-skel-meta-box" />
              </div>
              <div className="sp-skel-footer">
                <div className="sp-skel-orb" />
                <div className="sp-skel-orb" />
                <div className="sp-skel-orb" />
              </div>
            </div>
          ))}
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
              ? isAdmin
                ? "No published scholarships yet. Approve a draft in the Review Queue to publish it here."
                : "No published scholarships are available yet. Please check back soon."
              : "No scholarships match your current search and filter criteria."}
          </p>
        </div>
      ) : (
        /* Scholarship Cards Grid */
        <div className="scholarships-grid sp-handoff-enter">
          {filtered.map((sch) => {
            const meta = scholarshipMetaById.get(sch.id);
            const coverage = meta?.coverage ?? parseScholarshipCoverage(sch.coverage_details);
            const studyLevels = meta?.studyLevels ?? [];
            const safePortalUrl = sanitizeExternalPortalUrl(sch.official_portal_url);
            const isComparing = comparisonIds.includes(sch.id);
            const evalItem = eligibilityEvalByScholarshipId.get(sch.id);
            const overallResult = evalItem?.overall_result;
            const bannerTheme = getProviderBannerTheme(sch.provider);

            const postedTimestamp =
              sch.last_reviewed_at ?? sch.created_at ?? sch.last_verified_at;
            const eligibilityTone =
              overallResult === OverallEligibility.MEETS_RECORDED_REQUIREMENTS
                ? "is-meets"
                : overallResult === OverallEligibility.DOES_NOT_MEET_RECORDED_REQUIREMENTS
                  ? "is-unmet"
                  : overallResult === OverallEligibility.NEEDS_CLARIFICATION
                    ? "is-clarify"
                    : "is-neutral";

            const evals = evalItem?.evaluations ?? [];
            const totalCriteria = evals.length;
            const satisfiedCount = evals.filter(
              (ev) => ev.state === RequirementOutcome.SATISFIED
            ).length;
            const unmetCount = evals.filter(
              (ev) => ev.state === RequirementOutcome.UNMET
            ).length;
            const scorePercent =
              totalCriteria > 0
                ? Math.round((satisfiedCount / totalCriteria) * 100)
                : overallResult === OverallEligibility.MEETS_RECORDED_REQUIREMENTS
                  ? 100
                  : overallResult === OverallEligibility.DOES_NOT_MEET_RECORDED_REQUIREMENTS
                    ? 0
                    : null;

            const shortEligibilityLabel = isAdmin
              ? "Admin preview"
              : overallResult === OverallEligibility.MEETS_RECORDED_REQUIREMENTS
                ? "Meets recorded requirements"
                : overallResult === OverallEligibility.DOES_NOT_MEET_RECORDED_REQUIREMENTS
                  ? "Does not meet recorded requirements"
                  : overallResult === OverallEligibility.NEEDS_CLARIFICATION
                    ? "Needs clarification"
                    : !isAuthenticated
                      ? "Sign in to check"
                      : !savedProfile
                        ? "Complete profile"
                        : "Check details";

            const eligibilitySubtext =
              totalCriteria > 0
                ? unmetCount > 0
                  ? `${satisfiedCount}/${totalCriteria} met · ${unmetCount} unmet`
                  : `${satisfiedCount}/${totalCriteria} criteria met`
                : isAdmin
                  ? "Catalogue view"
                  : overallResult
                    ? "Deterministic check"
                    : "Eligibility score";

            const ringRadius = 17;
            const ringCircumference = 2 * Math.PI * ringRadius;
            const ringProgress = scorePercent !== null ? scorePercent : 0;
            const ringDashOffset =
              ringCircumference - (ringProgress / 100) * ringCircumference;

            const effectiveStatus = resolveEffectiveApplicationStatus(sch);
            const isClosedListing = effectiveStatus === "closed";
            const freshnessValue = sch.freshness_status ?? sch.freshness ?? FreshnessStatus.FRESH;
            const deadlineDisplay = formatDeadlineDisplay(sch);
            const lastCheckedAt =
              sch.last_successful_check_at ?? sch.last_checked_at ?? sch.last_verified_at;
            const lastReviewedAt = sch.last_reviewed_at ?? sch.last_verified_at;

            return (
              <div
                key={sch.id}
                className={`scholarship-card sp-sch-card ${isClosedListing ? "is-closed" : ""}`}
              >
                <div className={`sp-sch-banner is-${bannerTheme.variant}`}>
                  <div className="sp-sch-banner-left">
                    <span className="sp-sch-banner-tag">{bannerTheme.label}</span>
                    <span className="sp-sch-banner-cycle">
                      {sch.application_cycle ? `Cycle ${sch.application_cycle}` : "Cycle unknown"}
                    </span>
                  </div>
                  <span className="sp-sch-banner-watermark" aria-hidden="true">
                    {bannerTheme.monogram}
                  </span>
                </div>

                <div className="sp-sch-card-body">
                  <div className="sp-sch-card-header">
                    <div className="sp-sch-avatar" aria-hidden="true">
                      <GraduationCap size={23} strokeWidth={2.1} />
                    </div>

                    <h3 className="scholarship-title sp-sch-title">
                      <Link to={`/scholarships/${sch.id}`}>{sch.title}</Link>
                    </h3>

                    <div className="sp-sch-subtitle">
                      <span>{sch.provider}</span>
                      <span className="sp-sch-dot" aria-hidden="true">
                        ·
                      </span>
                      <span>{formatRelativePosted(postedTimestamp)}</span>
                    </div>

                    <div
                      className="sp-sch-status-strip"
                      style={{
                        display: "flex",
                        flexWrap: "wrap",
                        justifyContent: "center",
                        gap: "0.35rem",
                        marginTop: "0.5rem",
                      }}
                    >
                      <ApplicationStatusBadge status={effectiveStatus} />
                      <FreshnessBadge status={freshnessValue} />
                    </div>
                  </div>

                  <div className="sp-sch-meta-grid">
                    <div className="sp-sch-meta-item">
                      <GraduationCap size={18} className="sp-sch-meta-icon" aria-hidden="true" />
                      <div className="sp-sch-meta-copy">
                        <span className="sp-sch-meta-label">Study Level</span>
                        <span className="sp-sch-meta-val">
                          {studyLevels.length > 0 ? studyLevels.join(" · ") : "Not specified"}
                        </span>
                      </div>
                    </div>

                    <div className="sp-sch-meta-item">
                      <Globe size={18} className="sp-sch-meta-icon" aria-hidden="true" />
                      <div className="sp-sch-meta-copy">
                        <span className="sp-sch-meta-label">Target Fields</span>
                        <span className="sp-sch-meta-val line-clamp-1">
                          {formatFieldsOfStudy(sch)}
                        </span>
                      </div>
                    </div>

                    <div className="sp-sch-meta-item">
                      <Banknote size={18} className="sp-sch-meta-icon" aria-hidden="true" />
                      <div className="sp-sch-meta-copy">
                        <span className="sp-sch-meta-label">Financial Value</span>
                        <span className="sp-sch-meta-val">
                          {coverage.coverageTierLabel ?? "Not specified"}
                        </span>
                      </div>
                    </div>

                    <div className="sp-sch-meta-item">
                      <FileText size={18} className="sp-sch-meta-icon" aria-hidden="true" />
                      <div className="sp-sch-meta-copy">
                        <span className="sp-sch-meta-label">Service Bond</span>
                        <span className="sp-sch-meta-val">{coverage.bondLabel}</span>
                      </div>
                    </div>

                    <div className="sp-sch-meta-item">
                      <Calendar size={18} className="sp-sch-meta-icon" aria-hidden="true" />
                      <div className="sp-sch-meta-copy">
                        <span className="sp-sch-meta-label">Deadline</span>
                        <span className="sp-sch-meta-val">{deadlineDisplay}</span>
                      </div>
                    </div>

                    <div className="sp-sch-meta-item">
                      <Clock size={18} className="sp-sch-meta-icon" aria-hidden="true" />
                      <div className="sp-sch-meta-copy">
                        <span className="sp-sch-meta-label">Last Checked</span>
                        <span className="sp-sch-meta-val">
                          {formatScholarshipDate(lastCheckedAt)}
                        </span>
                      </div>
                    </div>

                    <div className="sp-sch-meta-item">
                      <Clock size={18} className="sp-sch-meta-icon" aria-hidden="true" />
                      <div className="sp-sch-meta-copy">
                        <span className="sp-sch-meta-label">Last Human Review</span>
                        <span className="sp-sch-meta-val">
                          {formatScholarshipDate(lastReviewedAt)}
                        </span>
                      </div>
                    </div>

                    {coverage.monthlyAllowanceLabel && (
                      <div className="sp-sch-meta-item">
                        <Wallet size={18} className="sp-sch-meta-icon" aria-hidden="true" />
                        <div className="sp-sch-meta-copy">
                          <span className="sp-sch-meta-label">Allowance</span>
                          <span className="sp-sch-meta-val">{coverage.monthlyAllowanceLabel}</span>
                        </div>
                      </div>
                    )}

                    {coverage.otherBenefits.length > 0 && (
                      <div className="sp-sch-meta-item">
                        <Gift size={18} className="sp-sch-meta-icon" aria-hidden="true" />
                        <div className="sp-sch-meta-copy">
                          <span className="sp-sch-meta-label">Benefits</span>
                          <span className="sp-sch-meta-val line-clamp-1">
                            {coverage.otherBenefits.slice(0, 3).join(" · ")}
                          </span>
                        </div>
                      </div>
                    )}
                  </div>

                  <div className={`sp-sch-score-row ${eligibilityTone}`}>
                    <div
                      className="sp-sch-score-ring-wrap"
                      aria-label={
                        scorePercent !== null
                          ? `Eligibility match score ${scorePercent}%`
                          : "Eligibility match score not yet evaluated"
                      }
                    >
                      <svg className="sp-sch-score-svg" viewBox="0 0 44 44" aria-hidden="true">
                        <circle
                          className="sp-sch-score-track"
                          cx="22"
                          cy="22"
                          r={ringRadius}
                          fill="none"
                          strokeWidth="4"
                        />
                        <circle
                          className="sp-sch-score-arc"
                          cx="22"
                          cy="22"
                          r={ringRadius}
                          fill="none"
                          strokeWidth="4"
                          strokeLinecap="round"
                          strokeDasharray={ringCircumference}
                          strokeDashoffset={ringDashOffset}
                          transform="rotate(-90 22 22)"
                        />
                      </svg>
                      <span className="sp-sch-score-num">
                        {scorePercent !== null ? `${scorePercent}%` : "-"}
                      </span>
                    </div>
                    <div className="sp-sch-score-copy">
                      <strong className="sp-sch-score-title">{shortEligibilityLabel}</strong>
                      <span className="sp-sch-score-sub">{eligibilitySubtext}</span>
                    </div>
                  </div>

                  <div className="sp-sch-icon-actions">
                    {isStudent && (
                      <button
                        type="button"
                        className={`sp-sch-icon-btn sp-liquid-save ${isComparing ? "is-active" : ""} ${burstingIds[sch.id] ? "is-bursting" : ""}`}
                        disabled={addComparisonMutation.isPending || removeComparisonMutation.isPending}
                        onClick={() => void handleToggleCompare(sch.id)}
                        title={isComparing ? "Remove from Compare Board" : "Add to Compare Board"}
                        aria-label={
                          isComparing
                            ? `Remove ${sch.title} from Compare Board`
                            : `Add ${sch.title} to Compare Board`
                        }
                        aria-pressed={isComparing}
                      >
                        <span className="sp-liquid-ring" aria-hidden="true" />
                        <span className="sp-liquid-dots" aria-hidden="true">
                          <span className="sp-liquid-dot" />
                          <span className="sp-liquid-dot" />
                          <span className="sp-liquid-dot" />
                          <span className="sp-liquid-dot" />
                          <span className="sp-liquid-dot" />
                          <span className="sp-liquid-dot" />
                        </span>
                        <span className="sp-liquid-glyph">
                          <Scale size={18} aria-hidden="true" />
                        </span>
                        {isComparing && (
                          <span className="sp-sch-icon-check" aria-hidden="true">
                            <Check size={10} strokeWidth={3} />
                          </span>
                        )}
                      </button>
                    )}

                    {safePortalUrl && (
                      <a
                        href={safePortalUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="sp-sch-icon-btn"
                        style={isClosedListing ? { opacity: 0.55 } : undefined}
                        title={
                          isClosedListing
                            ? "Application closed: view official portal for archived terms"
                            : "Visit External Official Application Portal"
                        }
                        aria-label={
                          isClosedListing
                            ? `Official portal for closed listing ${sch.title}`
                            : `Open official portal for ${sch.title}`
                        }
                      >
                        <ExternalLink size={18} aria-hidden="true" />
                      </a>
                    )}

                    <Link
                      to={`/scholarships/${sch.id}`}
                      className="sp-sch-icon-btn"
                      title="View Details & What-If Simulator"
                      aria-label={`View details and What-If for ${sch.title}`}
                    >
                      <ArrowRight size={18} aria-hidden="true" />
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
