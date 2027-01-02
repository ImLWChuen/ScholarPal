import React, { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertCircle,
  AlertTriangle,
  Award,
  Calculator,
  CheckCircle2,
  Edit3,
  ExternalLink,
  HelpCircle,
  Plus,
  RotateCcw,
  Scale,
  Trash2,
  X,
  XCircle,
} from "lucide-react";
import {
  extractComparisonConflict,
  type ComparisonConflictDetail,
  type ComparisonCostParams,
} from "../api/comparisons";
import { parseProfileApiError } from "../api/profiles";
import { ReadinessBar } from "../components/ReadinessBar";
import { CoverageTierBadge } from "../components/StatusBadges";
import { Badge, Button, Card, Input, ModalPortal } from "../components/ui";
import { useApplications } from "../features/applications/hooks";
import { useAuth } from "../features/auth/AuthContext";
import {
  useAddComparisonBoardItem,
  useComparisonBoard,
  useCreateOffer,
  useDeleteOffer,
  useOffers,
  useRemoveComparisonBoardItem,
  useReplaceComparisonBoard,
  useUpdateOffer,
} from "../features/comparison/hooks";
import { usePublishedScholarships } from "../features/profile/hooks";
import { ApplicationStage, OverallEligibility } from "../types";
import type {
  AwardOfferRead,
  ComparisonItemRef,
  ComparisonMatrixOption,
} from "../types/api";
import {
  type CoverageTier,
  parseScholarshipCoverage,
  resolveBondPresentation,
  sanitizeExternalPortalUrl,
} from "../utils/scholarshipCoverage";

const CURRENCY_OPTIONS = ["MYR", "USD", "GBP", "AUD", "SGD", "EUR"];

const MYT_DATE = new Intl.DateTimeFormat("en-MY", {
  timeZone: "Asia/Kuala_Lumpur",
  day: "numeric",
  month: "short",
  year: "numeric",
});

const MYT_DATE_INPUT = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Kuala_Lumpur",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

function isoToMytDateInput(iso: string | null | undefined): string {
  if (!iso) return "";
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return "";
  return MYT_DATE_INPUT.format(new Date(ms));
}

const MANAGED_COVERAGE_TERM_KEYS = new Set([
  "tuition",
  "monthly_allowance",
  "monthly_stipend",
  "duration",
  "funding_duration",
  "renewal_terms",
  "renewal_conditions",
  "notes",
  "summary",
  "other_benefits",
]);

interface OfferFormState {
  editingId: string | null;
  applicationId: string;
  offerAmount: string;
  currency: string;
  tuition: string;
  monthlyAllowance: string;
  duration: string;
  renewalTerms: string;
  bondYears: string;
  bondNotes: string;
  otherBenefits: string;
  summary: string;
  decision: string;
  decisionDeadline: string;
  originalDecisionDeadlineIso: string | null;
  originalDecisionDeadlineDate: string;
  originalCoverageTerms: Record<string, unknown> | null;
}

const EMPTY_OFFER_FORM: OfferFormState = {
  editingId: null,
  applicationId: "",
  offerAmount: "",
  currency: "MYR",
  tuition: "",
  monthlyAllowance: "",
  duration: "",
  renewalTerms: "",
  bondYears: "",
  bondNotes: "",
  otherBenefits: "",
  summary: "",
  decision: "pending",
  decisionDeadline: "",
  originalDecisionDeadlineIso: null,
  originalDecisionDeadlineDate: "",
  originalCoverageTerms: null,
};

export function formatCurrency(
  amount: number | null | undefined,
  currency?: string | null,
): string {
  if (amount === null || amount === undefined || !Number.isFinite(amount)) {
    return "Not disclosed";
  }
  const formatted = amount.toLocaleString("en-MY", {
    minimumFractionDigits: amount % 1 === 0 ? 0 : 2,
    maximumFractionDigits: 2,
  });
  const code = currency?.trim().toUpperCase();
  if (!code) {
    return `${formatted} (Currency unspecified)`;
  }
  return `${code} ${formatted}`;
}

function formatDeadline(iso: string | null | undefined): string {
  if (!iso) return "Unknown / TBA";
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return "Unknown / TBA";
  return `${MYT_DATE.format(new Date(ms))} (MYT)`;
}

function renderEligibilityPill(opt: ComparisonMatrixOption) {
  const elig = opt.eligibility;
  if (!elig) {
    return <span className="text-muted text-sm">Unavailable (create profile to evaluate)</span>;
  }
  const status = elig.overall_status;
  const variant =
    status === OverallEligibility.MEETS_RECORDED_REQUIREMENTS
      ? "success"
      : status === OverallEligibility.DOES_NOT_MEET_RECORDED_REQUIREMENTS
        ? "danger"
        : "warning";
  const Icon =
    status === OverallEligibility.MEETS_RECORDED_REQUIREMENTS
      ? CheckCircle2
      : status === OverallEligibility.DOES_NOT_MEET_RECORDED_REQUIREMENTS
        ? XCircle
        : HelpCircle;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "0.3rem" }}>
      <Badge variant={variant}>
        <Icon size={12} style={{ marginRight: 4 }} aria-hidden="true" />
        {status}
      </Badge>
      <span className="cell-note">
        {elig.satisfied_count} met · {elig.unmet_count} unmet · {elig.unresolved_count} unresolved
      </span>
    </div>
  );
}

export const ComparisonPage: React.FC = () => {
  const { isAuthenticated, user } = useAuth();
  const isStudent = isAuthenticated && user?.role !== "administrator";

  const [costInput, setCostInput] = useState<string>("");
  const [currencyInput, setCurrencyInput] = useState<string>("MYR");
  const [appliedCost, setAppliedCost] = useState<ComparisonCostParams | undefined>(undefined);

  const [feedbackError, setFeedbackError] = useState<string | null>(null);
  const [feedbackNotice, setFeedbackNotice] = useState<string | null>(null);

  // Replacement modal state on HTTP 409 comparison_limit_reached
  const [pendingItemToAdd, setPendingItemToAdd] = useState<ComparisonItemRef | null>(null);
  const [limitConflict, setLimitConflict] = useState<ComparisonConflictDetail | null>(null);

  // Personal Award Offer modal state
  const offerFormSessionRef = useRef(0);
  const [offerModalOpen, setOfferModalOpen] = useState(false);
  const [offerForm, setOfferForm] = useState<OfferFormState>(EMPTY_OFFER_FORM);
  const [offerFormError, setOfferFormError] = useState<string | null>(null);
  const [deletingOfferId, setDeletingOfferId] = useState<string | null>(null);

  const {
    data: board,
    isLoading: isBoardLoading,
    isError: isBoardError,
    error: boardError,
    refetch: refetchBoard,
  } = useComparisonBoard(appliedCost, isStudent);

  const { data: allScholarships = [], isLoading: isLoadingScholarships } =
    usePublishedScholarships(true);
  const { data: applications = [] } = useApplications(isStudent);
  const { data: offers = [], isLoading: isLoadingOffers } = useOffers(isStudent);

  const addItemMutation = useAddComparisonBoardItem();
  const removeItemMutation = useRemoveComparisonBoardItem();
  const replaceBoardMutation = useReplaceComparisonBoard();
  const createOfferMutation = useCreateOffer();
  const updateOfferMutation = useUpdateOffer();
  const deleteOfferMutation = useDeleteOffer();

  useEffect(() => {
    const isReplaceOpen = Boolean(limitConflict && pendingItemToAdd);
    if (!isReplaceOpen && !offerModalOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      if (offerModalOpen) {
        if (!createOfferMutation.isPending && !updateOfferMutation.isPending) {
          setOfferModalOpen(false);
        }
      } else if (isReplaceOpen && !addItemMutation.isPending) {
        setLimitConflict(null);
        setPendingItemToAdd(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    limitConflict,
    pendingItemToAdd,
    offerModalOpen,
    addItemMutation.isPending,
    createOfferMutation.isPending,
    updateOfferMutation.isPending,
  ]);

  const boardItems = board?.items ?? [];
  const options = board?.matrix.options ?? [];
  const prunedItems = board?.pruned_items ?? [];

  const selectedKeys = useMemo(
    () => new Set(boardItems.map((item) => `${item.item_type}:${item.item_id}`)),
    [boardItems]
  );

  const appById = useMemo(() => {
    const map = new Map<string, (typeof applications)[number]>();
    for (const app of applications) {
      map.set(app.id, app);
    }
    return map;
  }, [applications]);

  const scholarshipById = useMemo(() => {
    const map = new Map<string, (typeof allScholarships)[number]>();
    for (const sch of allScholarships) {
      map.set(sch.id, sch);
    }
    return map;
  }, [allScholarships]);

  const offerById = useMemo(() => {
    const map = new Map<string, AwardOfferRead>();
    for (const offer of offers) {
      map.set(offer.id, offer);
    }
    return map;
  }, [offers]);

  const resolveCoverageTier = (opt: ComparisonMatrixOption): CoverageTier | null => {
    if (opt.item_type === "award_offer") {
      const matchedOffer = opt.offer_id ? offerById.get(opt.offer_id) : undefined;
      const fromOffer = parseScholarshipCoverage(matchedOffer?.coverage_terms ?? null).coverageTier;
      if (fromOffer) return fromOffer;
      if (opt.tuition_coverage) {
        return parseScholarshipCoverage({ tuition: opt.tuition_coverage }).coverageTier;
      }
      return null;
    }
    const matchedSch = scholarshipById.get(opt.scholarship_id);
    const fromSch = parseScholarshipCoverage(matchedSch?.coverage_details ?? null).coverageTier;
    if (fromSch) return fromSch;
    if (opt.tuition_coverage) {
      return parseScholarshipCoverage({ tuition: opt.tuition_coverage }).coverageTier;
    }
    return null;
  };

  const offerAppIds = useMemo(() => new Set(offers.map((o) => o.application_id)), [offers]);

  const applicationsAvailableForNewOffer = useMemo(
    () =>
      applications.filter(
        (app) => app.stage !== ApplicationStage.WITHDRAWN && !offerAppIds.has(app.id)
      ),
    [applications, offerAppIds]
  );

  const handleApplyCost = (e: React.FormEvent) => {
    e.preventDefault();
    setFeedbackError(null);
    const trimmed = costInput.trim();
    if (!trimmed) {
      setAppliedCost(undefined);
      setFeedbackNotice("Cleared estimated annual cost filter.");
      return;
    }
    const parsed = Number(trimmed);
    if (!Number.isFinite(parsed) || parsed < 0) {
      setFeedbackError("Please enter a valid non-negative annual cost (e.g. 30000).");
      return;
    }
    const normalizedCurrency = currencyInput.trim().toUpperCase() || "MYR";
    if (!/^[A-Z]{3}$/.test(normalizedCurrency)) {
      setFeedbackError("Currency must be a 3-letter ISO code (e.g. MYR, GBP, USD).");
      return;
    }
    setAppliedCost({ estimated_annual_cost: parsed, cost_currency: normalizedCurrency });
    setFeedbackNotice(
      `Funding gap recalculated against ${normalizedCurrency} ${parsed.toLocaleString()}/year.`
    );
  };

  const handleToggleItem = async (itemType: ComparisonItemRef["item_type"], itemId: string) => {
    setFeedbackError(null);
    setFeedbackNotice(null);
    const key = `${itemType}:${itemId}`;

    if (selectedKeys.has(key)) {
      try {
        await removeItemMutation.mutateAsync({ itemType, itemId, cost: appliedCost });
      } catch (err) {
        setFeedbackError(parseProfileApiError(err).message);
      }
      return;
    }

    try {
      await addItemMutation.mutateAsync({
        item_type: itemType,
        item_id: itemId,
        estimated_annual_cost: appliedCost?.estimated_annual_cost ?? undefined,
        cost_currency: appliedCost?.cost_currency ?? "MYR",
      });
    } catch (err) {
      const conflict = extractComparisonConflict(err);
      if (conflict?.code === "comparison_limit_reached") {
        setPendingItemToAdd({ item_type: itemType, item_id: itemId });
        setLimitConflict(conflict);
        return;
      }
      if (conflict?.code === "item_already_in_comparison") {
        setFeedbackNotice("This option is already on your comparison board.");
        return;
      }
      setFeedbackError(parseProfileApiError(err).message);
    }
  };

  const handleReplaceSlot = async (
    targetType: ComparisonItemRef["item_type"],
    targetId: string
  ) => {
    if (!pendingItemToAdd) return;
    setFeedbackError(null);
    try {
      await addItemMutation.mutateAsync({
        item_type: pendingItemToAdd.item_type,
        item_id: pendingItemToAdd.item_id,
        replace_item_type: targetType,
        replace_item_id: targetId,
        estimated_annual_cost: appliedCost?.estimated_annual_cost ?? undefined,
        cost_currency: appliedCost?.cost_currency ?? "MYR",
      });
      setPendingItemToAdd(null);
      setLimitConflict(null);
      setFeedbackNotice("Comparison slot replaced.");
    } catch (err) {
      setFeedbackError(parseProfileApiError(err).message);
      setPendingItemToAdd(null);
      setLimitConflict(null);
      void refetchBoard();
    }
  };

  const handleClearBoard = async () => {
    setFeedbackError(null);
    setFeedbackNotice(null);
    try {
      await replaceBoardMutation.mutateAsync({
        items: [],
        estimated_annual_cost: appliedCost?.estimated_annual_cost ?? undefined,
        cost_currency: appliedCost?.cost_currency ?? "MYR",
      });
      setFeedbackNotice("Comparison board cleared.");
    } catch (err) {
      setFeedbackError(parseProfileApiError(err).message);
    }
  };

  const openCreateOfferModal = () => {
    offerFormSessionRef.current += 1;
    setOfferFormError(null);
    setOfferForm({
      ...EMPTY_OFFER_FORM,
      applicationId: applicationsAvailableForNewOffer[0]?.id ?? "",
    });
    setOfferModalOpen(true);
  };

  const openEditOfferModal = (offer: AwardOfferRead) => {
    offerFormSessionRef.current += 1;
    setOfferFormError(null);
    const terms = (offer.coverage_terms ?? {}) as Record<string, unknown>;
    const benefits = Array.isArray(terms.other_benefits)
      ? terms.other_benefits.map(String).join(", ")
      : "";
    const rawMonthly = terms.monthly_allowance ?? terms.monthly_stipend;
    const rawDuration =
      typeof terms.duration === "string"
        ? terms.duration
        : typeof terms.funding_duration === "string"
          ? terms.funding_duration
          : "";
    const rawRenewal =
      typeof terms.renewal_terms === "string"
        ? terms.renewal_terms
        : typeof terms.renewal_conditions === "string"
          ? terms.renewal_conditions
          : "";
    const mytDate = isoToMytDateInput(offer.decision_deadline);
    setOfferForm({
      editingId: offer.id,
      applicationId: offer.application_id,
      offerAmount:
        offer.offer_amount !== null && offer.offer_amount !== undefined
          ? String(offer.offer_amount)
          : "",
      currency: offer.currency || "MYR",
      tuition: typeof terms.tuition === "string" ? terms.tuition : "",
      monthlyAllowance:
        rawMonthly !== null && rawMonthly !== undefined ? String(rawMonthly) : "",
      duration: rawDuration,
      renewalTerms: rawRenewal,
      bondYears:
        offer.bond_duration_years !== null && offer.bond_duration_years !== undefined
          ? String(offer.bond_duration_years)
          : "",
      bondNotes: typeof terms.notes === "string" ? terms.notes : "",
      otherBenefits: benefits,
      summary: typeof terms.summary === "string" ? terms.summary : "",
      decision: offer.decision || "pending",
      decisionDeadline: mytDate,
      originalDecisionDeadlineIso: offer.decision_deadline ?? null,
      originalDecisionDeadlineDate: mytDate,
      originalCoverageTerms: offer.coverage_terms ? { ...offer.coverage_terms } : null,
    });
    setOfferModalOpen(true);
  };

  const handleSaveOffer = async (e: React.FormEvent) => {
    e.preventDefault();
    setOfferFormError(null);
    const sessionAtSubmit = offerFormSessionRef.current;

    if (!offerForm.editingId && !offerForm.applicationId) {
      setOfferFormError("Select a tracked application to attach this personal award offer to.");
      return;
    }

    const offerAmountNum = offerForm.offerAmount.trim() ? Number(offerForm.offerAmount) : null;
    if (offerAmountNum !== null && (!Number.isFinite(offerAmountNum) || offerAmountNum < 0)) {
      setOfferFormError("Annual offer amount must be a non-negative number.");
      return;
    }

    const monthlyNum = offerForm.monthlyAllowance.trim()
      ? Number(offerForm.monthlyAllowance)
      : null;
    if (monthlyNum !== null && (!Number.isFinite(monthlyNum) || monthlyNum < 0)) {
      setOfferFormError("Monthly allowance must be a non-negative number.");
      return;
    }

    const bondNum = offerForm.bondYears.trim() ? Number(offerForm.bondYears) : null;
    if (bondNum !== null && (!Number.isInteger(bondNum) || bondNum < 0)) {
      setOfferFormError("Service bond years must be a whole number (0 for bond-free).");
      return;
    }

    const benefitsList = offerForm.otherBenefits
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);

    const coverageTerms: Record<string, unknown> = {};
    if (offerForm.originalCoverageTerms) {
      for (const [k, v] of Object.entries(offerForm.originalCoverageTerms)) {
        if (!MANAGED_COVERAGE_TERM_KEYS.has(k)) {
          coverageTerms[k] = v;
        }
      }
    }
    if (offerForm.tuition.trim()) coverageTerms.tuition = offerForm.tuition.trim();
    if (monthlyNum !== null) coverageTerms.monthly_allowance = monthlyNum;
    if (offerForm.duration.trim()) coverageTerms.duration = offerForm.duration.trim();
    if (offerForm.renewalTerms.trim()) coverageTerms.renewal_terms = offerForm.renewalTerms.trim();
    if (offerForm.bondNotes.trim()) coverageTerms.notes = offerForm.bondNotes.trim();
    if (offerForm.summary.trim()) coverageTerms.summary = offerForm.summary.trim();
    if (benefitsList.length > 0) coverageTerms.other_benefits = benefitsList;

    const trimmedDeadline = offerForm.decisionDeadline.trim();
    const decisionDeadlineIso =
      trimmedDeadline &&
      trimmedDeadline === offerForm.originalDecisionDeadlineDate &&
      offerForm.originalDecisionDeadlineIso
        ? offerForm.originalDecisionDeadlineIso
        : trimmedDeadline
          ? new Date(`${trimmedDeadline}T23:59:59+08:00`).toISOString()
          : null;

    try {
      if (offerForm.editingId) {
        await updateOfferMutation.mutateAsync({
          offerId: offerForm.editingId,
          payload: {
            offer_amount: offerAmountNum,
            currency: offerForm.currency.trim().toUpperCase() || "MYR",
            bond_duration_years: bondNum,
            decision: offerForm.decision,
            decision_deadline: decisionDeadlineIso,
            coverage_terms: Object.keys(coverageTerms).length > 0 ? coverageTerms : null,
          },
        });
        setFeedbackNotice("Personal award offer updated.");
      } else {
        const created = await createOfferMutation.mutateAsync({
          application_id: offerForm.applicationId,
          offer_amount: offerAmountNum,
          currency: offerForm.currency.trim().toUpperCase() || "MYR",
          bond_duration_years: bondNum,
          decision: offerForm.decision,
          decision_deadline: decisionDeadlineIso,
          coverage_terms: Object.keys(coverageTerms).length > 0 ? coverageTerms : null,
        });
        setFeedbackNotice("Personal award offer saved. You can now add it to the comparison board.");
        if (boardItems.length < 3) {
          try {
            await addItemMutation.mutateAsync({
              item_type: "award_offer",
              item_id: created.id,
              estimated_annual_cost: appliedCost?.estimated_annual_cost ?? undefined,
              cost_currency: appliedCost?.cost_currency ?? "MYR",
            });
          } catch {
            // Board may already be full; offer is still saved cleanly.
          }
        }
      }
      if (offerFormSessionRef.current === sessionAtSubmit) {
        setOfferModalOpen(false);
      }
    } catch (err) {
      if (offerFormSessionRef.current === sessionAtSubmit) {
        setOfferFormError(parseProfileApiError(err).message);
      }
    }
  };

  const handleConfirmDeleteOffer = async (offerId: string) => {
    setFeedbackError(null);
    try {
      await deleteOfferMutation.mutateAsync(offerId);
      setDeletingOfferId(null);
      setFeedbackNotice("Personal award offer removed.");
    } catch (err) {
      setFeedbackError(parseProfileApiError(err).message);
    }
  };

  const isMutating =
    addItemMutation.isPending ||
    removeItemMutation.isPending ||
    replaceBoardMutation.isPending;

  return (
    <div className="page-comparison" style={{ display: "flex", flexDirection: "column", gap: "1.15rem" }}>
      <div className="page-header-row" style={{ marginBottom: 0 }}>
        <div>
          <h1 className="lg-section-title" style={{ fontSize: "1.45rem" }}>
            Scholarship &amp; Offer Comparison
          </h1>
          <p className="page-subtitle">
            Compare up to three published scholarships or personal award offers side by side across
            coverage, funding duration, estimated funding gap, renewal terms, and service obligations.
          </p>
        </div>
        <div className="page-header-actions" style={{ display: "flex", gap: "0.55rem", flexWrap: "wrap" }}>
          <Button
            type="button"
            variant="primary"
            size="sm"
            onClick={openCreateOfferModal}
            disabled={applicationsAvailableForNewOffer.length === 0}
            title={
              applicationsAvailableForNewOffer.length === 0
                ? "Track a scholarship application first to record a personal award offer."
                : "Record personal award offer terms"
            }
          >
            <Award size={15} style={{ marginRight: 6 }} />
            Record Personal Offer
          </Button>
          {boardItems.length > 0 && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => void handleClearBoard()}
              disabled={isMutating}
            >
              <Trash2 size={14} style={{ marginRight: 5 }} /> Clear Board
            </Button>
          )}
        </div>
      </div>

      {feedbackError && (
        <div className="alert-banner danger-banner" role="alert">
          <AlertCircle size={16} />
          <span>{feedbackError}</span>
        </div>
      )}

      {feedbackNotice && (
        <div className="alert-banner info-banner" role="status">
          <CheckCircle2 size={16} />
          <span>{feedbackNotice}</span>
        </div>
      )}

      {prunedItems.length > 0 && (
        <div className="alert-banner warning-banner" role="status">
          <AlertTriangle size={16} />
          <span>
            {prunedItems.length} previously saved option{prunedItems.length === 1 ? " was" : "s were"}{" "}
            no longer available and {prunedItems.length === 1 ? "has" : "have"} been removed from your
            comparison board.
          </span>
        </div>
      )}

      {/* Funding Gap Cost Calculator */}
      <Card
        title="Estimated Funding Gap Calculator"
        subtitle="Enter your estimated annual tuition and living cost to compare net out-of-pocket funding gaps using consistent currency."
      >
        <form
          onSubmit={handleApplyCost}
          style={{ display: "flex", flexWrap: "wrap", gap: "0.75rem", alignItems: "flex-end" }}
        >
          <div style={{ flex: "1 1 200px", minWidth: 180 }}>
            <Input
              label="Estimated Annual Cost"
              type="number"
              min="0"
              step="0.01"
              placeholder="e.g. 30000"
              value={costInput}
              onChange={(e) => setCostInput(e.target.value)}
            />
          </div>
          <div style={{ width: 130 }}>
            <label className="input-label" htmlFor="cmp-cost-currency">
              Currency
            </label>
            <select
              id="cmp-cost-currency"
              className="input-field"
              value={currencyInput}
              onChange={(e) => setCurrencyInput(e.target.value)}
            >
              {CURRENCY_OPTIONS.map((code) => (
                <option key={code} value={code}>
                  {code}
                </option>
              ))}
            </select>
          </div>
          <div style={{ display: "flex", gap: "0.5rem" }}>
            <Button type="submit" size="sm">
              <Calculator size={14} style={{ marginRight: 6 }} />
              Calculate Gap
            </Button>
            {appliedCost && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  setCostInput("");
                  setAppliedCost(undefined);
                }}
              >
                Reset
              </Button>
            )}
          </div>
        </form>
      </Card>

      {/* Published Scholarships & Personal Award Offers Picker */}
      <div className="comparison-selectors-card" style={{ display: "flex", flexDirection: "column", gap: "0.95rem" }}>
        <div>
          <span className="selector-title">
            Published Scholarships ({boardItems.length}/3 slots used):
          </span>
          <div className="selectors-list" style={{ marginTop: "0.5rem" }}>
            {isLoadingScholarships ? (
              <span className="text-muted text-sm">Loading published scholarships…</span>
            ) : allScholarships.length === 0 ? (
              <span className="text-muted text-sm">No published scholarships available yet.</span>
            ) : (
              allScholarships.map((sch) => {
                const isSelected = selectedKeys.has(`scholarship:${sch.id}`);
                return (
                  <button
                    key={sch.id}
                    type="button"
                    disabled={isMutating}
                    className={`selector-chip ${isSelected ? "selected" : ""}`}
                    onClick={() => void handleToggleItem("scholarship", sch.id)}
                  >
                    <span>{sch.title}</span>
                    {isSelected ? <Trash2 size={12} /> : <Plus size={12} />}
                  </button>
                );
              })
            )}
          </div>
        </div>

        <div style={{ borderTop: "1px solid rgba(202, 200, 194, 0.45)", paddingTop: "0.85rem" }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.5rem", flexWrap: "wrap" }}>
            <span className="selector-title">
              Your Personal Award Offers ({offers.length}):
            </span>
            {applications.length === 0 && (
              <Link to="/scholarships" className="text-link text-sm">
                Save a scholarship application first to record an award offer →
              </Link>
            )}
          </div>

          <div className="selectors-list" style={{ marginTop: "0.5rem" }}>
            {isLoadingOffers ? (
              <span className="text-muted text-sm">Loading your offers…</span>
            ) : offers.length === 0 ? (
              <span className="text-muted text-sm">
                No personal award offers recorded yet. Use &ldquo;Record Personal Offer&rdquo; above to
                enter an actual offer letter and compare it alongside advertised scholarships.
              </span>
            ) : (
              offers.map((offer) => {
                const isSelected = selectedKeys.has(`award_offer:${offer.id}`);
                const app = appById.get(offer.application_id);
                const label = app?.scholarship_title
                  ? `${app.scholarship_title} (Offer)`
                  : offer.offer_amount !== null && offer.offer_amount !== undefined
                    ? `Award Offer (${formatCurrency(offer.offer_amount, offer.currency)})`
                    : `Award Offer (${offer.currency?.trim() ? `${offer.currency.trim().toUpperCase()} ` : ""}TBA)`;
                return (
                  <div
                    key={offer.id}
                    style={{ display: "inline-flex", alignItems: "center", gap: "0.25rem" }}
                  >
                    <button
                      type="button"
                      disabled={isMutating}
                      className={`selector-chip ${isSelected ? "selected" : ""}`}
                      onClick={() => void handleToggleItem("award_offer", offer.id)}
                    >
                      <Award size={13} aria-hidden="true" />
                      <span>{label}</span>
                      {isSelected ? <Trash2 size={12} /> : <Plus size={12} />}
                    </button>
                    <button
                      type="button"
                      className="lg-collapse-btn"
                      onClick={() => openEditOfferModal(offer)}
                      title="Edit personal offer terms"
                      aria-label={`Edit ${label}`}
                    >
                      <Edit3 size={13} />
                    </button>
                    {deletingOfferId === offer.id ? (
                      <Button
                        type="button"
                        variant="danger"
                        size="sm"
                        onClick={() => void handleConfirmDeleteOffer(offer.id)}
                        disabled={deleteOfferMutation.isPending}
                      >
                        Confirm
                      </Button>
                    ) : (
                      <button
                        type="button"
                        className="lg-collapse-btn"
                        onClick={() => setDeletingOfferId(offer.id)}
                        title="Delete personal offer"
                        aria-label={`Delete ${label}`}
                      >
                        <Trash2 size={13} />
                      </button>
                    )}
                  </div>
                );
              })
            )}
          </div>
        </div>
      </div>

      {/* Main Comparison Matrix */}
      {isBoardLoading ? (
        <div className="auth-loading-state" role="status">
          <div className="loading-spinner" />
          <p>Loading your comparison board...</p>
        </div>
      ) : isBoardError ? (
        <div className="alert-banner danger-banner" role="alert">
          <AlertCircle size={18} />
          <span>Unable to load comparison board: {parseProfileApiError(boardError).message}</span>
          <Button type="button" variant="outline" size="sm" onClick={() => void refetchBoard()}>
            <RotateCcw size={14} style={{ marginRight: 5 }} /> Retry
          </Button>
        </div>
      ) : options.length === 0 ? (
        <Card>
          <div className="empty-comparison-state">
            <Scale size={40} className="text-muted" />
            <h4>Your Comparison Board Is Empty</h4>
            <p>
              Select up to three published scholarships or personal award offers above to compare
              funding coverage, duration, estimated funding gaps, renewal terms, and service bonds.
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
                <th className="feature-col">Comparison Dimension</th>
                {options.map((opt) => {
                  const key = `${opt.item_type}:${opt.item_id}`;
                  const isOffer = opt.item_type === "award_offer";
                  return (
                    <th key={key} className="option-col">
                      <div className="opt-header">
                        <div style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap" }}>
                          {isOffer ? (
                            <Badge variant="warning">Personal Award Offer</Badge>
                          ) : (
                            <Badge variant="info">Advertised Funding</Badge>
                          )}
                          {opt.application_cycle && (
                            <Badge variant="neutral">{opt.application_cycle}</Badge>
                          )}
                          {opt.offer_decision && (
                            <Badge
                              variant={
                                opt.offer_decision === "accepted"
                                  ? "success"
                                  : opt.offer_decision === "declined"
                                    ? "danger"
                                    : "neutral"
                              }
                            >
                              {opt.offer_decision}
                            </Badge>
                          )}
                          {opt.freshness === "uncertain" && (
                            <Badge variant="warning">
                              <AlertTriangle size={11} style={{ marginRight: 3 }} />
                              Uncertain freshness
                            </Badge>
                          )}
                        </div>
                        <h4>{opt.title}</h4>
                        <span className="opt-sponsor">{opt.provider}</span>
                        <button
                          type="button"
                          className="btn-remove-col"
                          disabled={isMutating}
                          onClick={() => void handleToggleItem(opt.item_type, opt.item_id)}
                          title="Remove from board"
                        >
                          <Trash2 size={13} /> Remove
                        </button>
                      </div>
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              <tr>
                <td className="feature-label">
                  <strong>Eligibility Outcome</strong>
                  <span className="feature-sub">Deterministic evaluation against your saved profile</span>
                </td>
                {options.map((opt) => (
                  <td key={`${opt.item_type}:${opt.item_id}`}>{renderEligibilityPill(opt)}</td>
                ))}
              </tr>

              <tr>
                <td className="feature-label">
                  <strong>Coverage Type</strong>
                  <span className="feature-sub">Sponsorship classification from official portal</span>
                </td>
                {options.map((opt) => (
                  <td key={`${opt.item_type}:${opt.item_id}`}>
                    <CoverageTierBadge
                      tier={resolveCoverageTier(opt)}
                      fallback={<span className="text-muted">Not specified</span>}
                    />
                  </td>
                ))}
              </tr>

              <tr>
                <td className="feature-label">
                  <strong>Tuition Coverage</strong>
                  <span className="feature-sub">Advertised or personal offer tuition wording</span>
                </td>
                {options.map((opt) => (
                  <td key={`${opt.item_type}:${opt.item_id}`}>
                    {opt.tuition_coverage ? (
                      <span className="metric-figure">{opt.tuition_coverage}</span>
                    ) : (
                      <span className="text-muted">Not disclosed</span>
                    )}
                  </td>
                ))}
              </tr>

              <tr>
                <td className="feature-label">
                  <strong>Allowance &amp; Annual Support</strong>
                  <span className="feature-sub">Monthly stipend and estimated annual support</span>
                </td>
                {options.map((opt) => (
                  <td key={`${opt.item_type}:${opt.item_id}`}>
                    <div style={{ display: "flex", flexDirection: "column", gap: "0.2rem" }}>
                      <strong>
                        {opt.estimated_annual_support !== null &&
                        opt.estimated_annual_support !== undefined
                          ? `${formatCurrency(opt.estimated_annual_support, opt.currency)} / yr`
                          : "Not disclosed"}
                      </strong>
                      {opt.monthly_allowance !== null && opt.monthly_allowance !== undefined && (
                        <span className="cell-note">
                          Monthly allowance: {formatCurrency(opt.monthly_allowance, opt.currency)} / mo
                        </span>
                      )}
                      {opt.support_basis === "offer_amount" && (
                        <span className="cell-note">
                          Based on recorded personal offer amount (treated as annual support estimate).
                        </span>
                      )}
                      {opt.support_basis === "allowance_only" && (
                        <span className="cell-note">Annualized from disclosed monthly allowance.</span>
                      )}
                    </div>
                  </td>
                ))}
              </tr>

              <tr>
                <td className="feature-label">
                  <strong>Estimated Funding Gap</strong>
                  <span className="feature-sub">
                    max(0, Estimated Cost − Applicable Funding)
                  </span>
                </td>
                {options.map((opt) => (
                  <td key={`${opt.item_type}:${opt.item_id}`}>
                    {opt.estimated_annual_cost === null || opt.estimated_annual_cost === undefined ? (
                      <span className="text-muted text-sm">
                        Enter an annual cost above to estimate gap
                      </span>
                    ) : opt.estimated_funding_gap !== null &&
                      opt.estimated_funding_gap !== undefined ? (
                      <div style={{ display: "flex", flexDirection: "column", gap: "0.2rem" }}>
                        <Badge variant={opt.estimated_funding_gap === 0 ? "success" : "warning"}>
                          Est. gap: {formatCurrency(opt.estimated_funding_gap, opt.cost_currency)} / yr
                        </Badge>
                        {opt.funding_gap_note && (
                          <span className="cell-note">{opt.funding_gap_note}</span>
                        )}
                      </div>
                    ) : (
                      <div style={{ display: "flex", flexDirection: "column", gap: "0.2rem" }}>
                        <span className="text-muted">Not available</span>
                        {opt.funding_gap_note && (
                          <span className="cell-note">{opt.funding_gap_note}</span>
                        )}
                      </div>
                    )}
                  </td>
                ))}
              </tr>

              <tr>
                <td className="feature-label">
                  <strong>Funding Duration</strong>
                  <span className="feature-sub">Length of sponsorship or offer tenure</span>
                </td>
                {options.map((opt) => (
                  <td key={`${opt.item_type}:${opt.item_id}`}>
                    {opt.funding_duration ? (
                      <span>{opt.funding_duration}</span>
                    ) : (
                      <span className="text-muted">Not disclosed</span>
                    )}
                  </td>
                ))}
              </tr>

              <tr>
                <td className="feature-label">
                  <strong>Renewal Conditions</strong>
                  <span className="feature-sub">Ongoing GPA or standing criteria to retain funding</span>
                </td>
                {options.map((opt) => (
                  <td key={`${opt.item_type}:${opt.item_id}`}>
                    {opt.renewal_terms ? (
                      <span>{opt.renewal_terms}</span>
                    ) : (
                      <span className="text-muted">Not disclosed</span>
                    )}
                  </td>
                ))}
              </tr>

              <tr>
                <td className="feature-label">
                  <strong>Service Bond &amp; Obligations</strong>
                  <span className="feature-sub">Post-graduation service bond or commitments</span>
                </td>
                {options.map((opt) => {
                  const matchedCov =
                    opt.item_type === "award_offer"
                      ? parseScholarshipCoverage(
                          (opt.offer_id ? offerById.get(opt.offer_id)?.coverage_terms : null) ?? null
                        )
                      : parseScholarshipCoverage(
                          scholarshipById.get(opt.scholarship_id)?.coverage_details ?? null
                        );
                  const bondNoteText = opt.bond_notes?.trim() || matchedCov.bondSummary || null;
                  const resolvedBond = resolveBondPresentation(
                    {
                      bondRequired: matchedCov.bondRequired,
                      bondYears: opt.bond_duration_years ?? matchedCov.bondYears,
                      bondSummary: bondNoteText,
                      forceContradictory: matchedCov.hasContradictoryBond,
                    },
                    { durationFormat: "short", unknownLabel: "Not disclosed" }
                  );
                  return (
                    <td key={`${opt.item_type}:${opt.item_id}`}>
                      {resolvedBond.badgeVariant ? (
                        <Badge variant={resolvedBond.badgeVariant}>{resolvedBond.label}</Badge>
                      ) : (
                        <span className="text-muted">{resolvedBond.label}</span>
                      )}
                      {bondNoteText && <p className="cell-note">{bondNoteText}</p>}
                    </td>
                  );
                })}
              </tr>

              <tr>
                <td className="feature-label">
                  <strong>Other Benefits &amp; Summary</strong>
                  <span className="feature-sub">Additional non-monetary perks &amp; package notes</span>
                </td>
                {options.map((opt) => (
                  <td key={`${opt.item_type}:${opt.item_id}`}>
                    {opt.coverage_summary && <p style={{ marginBottom: 4 }}>{opt.coverage_summary}</p>}
                    {opt.other_benefits && opt.other_benefits.length > 0 ? (
                      <div style={{ display: "flex", flexWrap: "wrap", gap: "0.3rem" }}>
                        {opt.other_benefits.map((b) => (
                          <Badge key={b} variant="neutral">
                            {b}
                          </Badge>
                        ))}
                      </div>
                    ) : !opt.coverage_summary ? (
                      <span className="text-muted">Not disclosed</span>
                    ) : null}
                  </td>
                ))}
              </tr>

              <tr>
                <td className="feature-label">
                  <strong>Key Deadline</strong>
                  <span className="feature-sub">Application close or offer response deadline</span>
                </td>
                {options.map((opt) => (
                  <td key={`${opt.item_type}:${opt.item_id}`}>{formatDeadline(opt.deadline)}</td>
                ))}
              </tr>

              <tr>
                <td className="feature-label">
                  <strong>Document Readiness</strong>
                  <span className="feature-sub">Ready mandatory documents / known required documents</span>
                </td>
                {options.map((opt) => (
                  <td key={`${opt.item_type}:${opt.item_id}`}>
                    <ReadinessBar readiness={opt.readiness ?? null} compact />
                  </td>
                ))}
              </tr>

              <tr>
                <td className="feature-label">
                  <strong>Actions</strong>
                  <span className="feature-sub">Submit or accept directly on provider portals</span>
                </td>
                {options.map((opt) => {
                  const matchedOffer =
                    opt.item_type === "award_offer"
                      ? offers.find((o) => o.id === opt.offer_id)
                      : undefined;
                  const safePortalUrl = sanitizeExternalPortalUrl(opt.official_portal_url);
                  return (
                    <td key={`${opt.item_type}:${opt.item_id}`}>
                      <div className="action-buttons-cell">
                        <Link to={`/scholarships/${opt.scholarship_id}`}>
                          <Button size="sm" variant="primary">
                            Inspect Details
                          </Button>
                        </Link>
                        {matchedOffer && (
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            onClick={() => openEditOfferModal(matchedOffer)}
                          >
                            Edit Offer
                          </Button>
                        )}
                        {safePortalUrl && (
                          <a
                            href={safePortalUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="portal-link text-sm"
                            style={{ display: "inline-flex", alignItems: "center", gap: 4 }}
                          >
                            Official Portal <ExternalLink size={12} />
                          </a>
                        )}
                      </div>
                    </td>
                  );
                })}
              </tr>
            </tbody>
          </table>
        </div>
      )}

      {/* 3-Slot Limit Replacement Modal (HTTP 409 comparison_limit_reached) */}
      {limitConflict && pendingItemToAdd && (
        <ModalPortal>
        <div
          className="lg-modal-backdrop"
          role="presentation"
          onClick={() => {
            setLimitConflict(null);
            setPendingItemToAdd(null);
          }}
        >
          <div
            className="lg-modal-card"
            role="dialog"
            aria-modal="true"
            aria-labelledby="replace-slot-title"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="lg-modal-header">
              <div>
                <h3 id="replace-slot-title">Comparison Board Full (3/3)</h3>
                <p className="text-muted text-sm">{limitConflict.message}</p>
              </div>
              <button
                type="button"
                className="lg-collapse-btn"
                onClick={() => {
                  setLimitConflict(null);
                  setPendingItemToAdd(null);
                }}
                aria-label="Close replacement dialog"
              >
                <X size={16} />
              </button>
            </div>

            <div className="lg-item-list">
              {(limitConflict.current_items ?? []).map((slot) => (
                <div key={`${slot.item_type}:${slot.item_id}`} className="lg-task-row">
                  <div>
                    <strong>{slot.title}</strong>
                    <div className="text-muted text-sm">
                      {slot.provider} · {slot.item_type === "award_offer" ? "Personal Offer" : "Advertised Scholarship"}
                    </div>
                  </div>
                  <Button
                    type="button"
                    size="sm"
                    variant="primary"
                    disabled={addItemMutation.isPending}
                    onClick={() => void handleReplaceSlot(slot.item_type, slot.item_id)}
                  >
                    Replace Slot
                  </Button>
                </div>
              ))}
            </div>

            <div className="lg-modal-actions">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  setLimitConflict(null);
                  setPendingItemToAdd(null);
                }}
              >
                Cancel
              </Button>
            </div>
          </div>
        </div>
        </ModalPortal>
      )}

      {/* Personal Award Offer Modal */}
      {offerModalOpen && (
        <ModalPortal>
        <div
          className="lg-modal-backdrop"
          role="presentation"
          onClick={() => setOfferModalOpen(false)}
        >
          <div
            className="lg-modal-card"
            role="dialog"
            aria-modal="true"
            aria-labelledby="offer-modal-title"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="lg-modal-header">
              <div>
                <h3 id="offer-modal-title">
                  {offerForm.editingId ? "Edit Personal Award Offer" : "Record Personal Award Offer"}
                </h3>
                <p className="text-muted text-sm">
                  Personal offer terms stay separate from advertised scholarship figures so you can
                  compare them transparently.
                </p>
              </div>
              <button
                type="button"
                className="lg-collapse-btn"
                onClick={() => setOfferModalOpen(false)}
                aria-label="Close offer form"
              >
                <X size={16} />
              </button>
            </div>

            {offerFormError && (
              <div className="alert-banner danger-banner" role="alert">
                <AlertCircle size={15} />
                <span>{offerFormError}</span>
              </div>
            )}

            <form onSubmit={handleSaveOffer} style={{ display: "flex", flexDirection: "column", gap: "0.85rem" }}>
              {!offerForm.editingId && (
                <div>
                  <label className="input-label" htmlFor="offer-app-select">
                    Linked Application *
                  </label>
                  <select
                    id="offer-app-select"
                    className="input-field"
                    value={offerForm.applicationId}
                    onChange={(e) =>
                      setOfferForm((prev) => ({ ...prev, applicationId: e.target.value }))
                    }
                    required
                  >
                    <option value="">Select a tracked application…</option>
                    {applicationsAvailableForNewOffer.map((app) => (
                      <option key={app.id} value={app.id}>
                        {app.scholarship_title || app.scholarship_id} ({app.stage})
                      </option>
                    ))}
                  </select>
                </div>
              )}

              <div className="lg-offer-form-grid">
                <Input
                  label="Annual Offer Amount"
                  type="number"
                  min="0"
                  step="0.01"
                  placeholder="Leave blank if undisclosed"
                  value={offerForm.offerAmount}
                  onChange={(e) =>
                    setOfferForm((prev) => ({ ...prev, offerAmount: e.target.value }))
                  }
                />
                <div>
                  <label className="input-label" htmlFor="offer-currency">
                    Currency
                  </label>
                  <select
                    id="offer-currency"
                    className="input-field"
                    value={offerForm.currency}
                    onChange={(e) =>
                      setOfferForm((prev) => ({ ...prev, currency: e.target.value }))
                    }
                  >
                    {CURRENCY_OPTIONS.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                </div>

                <Input
                  label="Tuition Coverage"
                  placeholder="e.g. Full tuition waiver"
                  value={offerForm.tuition}
                  onChange={(e) => setOfferForm((prev) => ({ ...prev, tuition: e.target.value }))}
                />
                <Input
                  label="Monthly Allowance"
                  type="number"
                  min="0"
                  step="0.01"
                  placeholder="Optional monthly stipend"
                  value={offerForm.monthlyAllowance}
                  onChange={(e) =>
                    setOfferForm((prev) => ({ ...prev, monthlyAllowance: e.target.value }))
                  }
                />

                <Input
                  label="Funding Duration"
                  placeholder="e.g. 4 years (8 semesters)"
                  value={offerForm.duration}
                  onChange={(e) => setOfferForm((prev) => ({ ...prev, duration: e.target.value }))}
                />
                <Input
                  label="Service Bond (Years)"
                  type="number"
                  min="0"
                  step="1"
                  placeholder="0 for bond-free"
                  value={offerForm.bondYears}
                  onChange={(e) => setOfferForm((prev) => ({ ...prev, bondYears: e.target.value }))}
                />

                <div>
                  <label className="input-label" htmlFor="offer-decision">
                    Decision Status
                  </label>
                  <select
                    id="offer-decision"
                    className="input-field"
                    value={offerForm.decision}
                    onChange={(e) => setOfferForm((prev) => ({ ...prev, decision: e.target.value }))}
                  >
                    <option value="pending">Pending</option>
                    <option value="accepted">Accepted</option>
                    <option value="declined">Declined</option>
                  </select>
                </div>
                <Input
                  label="Response Deadline"
                  type="date"
                  value={offerForm.decisionDeadline}
                  onChange={(e) =>
                    setOfferForm((prev) => ({ ...prev, decisionDeadline: e.target.value }))
                  }
                />
              </div>

              <Input
                label="Renewal Conditions"
                placeholder="e.g. Maintain CGPA 3.50 each semester"
                value={offerForm.renewalTerms}
                onChange={(e) =>
                  setOfferForm((prev) => ({ ...prev, renewalTerms: e.target.value }))
                }
              />
              <Input
                label="Bond / Service Obligation Notes"
                placeholder="e.g. Serve 3 years in Malaysia or assist faculty"
                value={offerForm.bondNotes}
                onChange={(e) => setOfferForm((prev) => ({ ...prev, bondNotes: e.target.value }))}
              />
              <Input
                label="Other Benefits (comma-separated)"
                placeholder="e.g. Laptop grant, Return airfare, Book allowance"
                value={offerForm.otherBenefits}
                onChange={(e) =>
                  setOfferForm((prev) => ({ ...prev, otherBenefits: e.target.value }))
                }
              />
              <Input
                label="Package Summary"
                placeholder="Short summary of your personal offer letter"
                value={offerForm.summary}
                onChange={(e) => setOfferForm((prev) => ({ ...prev, summary: e.target.value }))}
              />

              <div className="lg-modal-actions">
                <Button type="button" variant="outline" size="sm" onClick={() => setOfferModalOpen(false)}>
                  Cancel
                </Button>
                <Button
                  type="submit"
                  variant="primary"
                  size="sm"
                  disabled={createOfferMutation.isPending || updateOfferMutation.isPending}
                >
                  {createOfferMutation.isPending || updateOfferMutation.isPending
                    ? "Saving..."
                    : offerForm.editingId
                      ? "Save Changes"
                      : "Save Personal Offer"}
                </Button>
              </div>
            </form>
          </div>
        </div>
        </ModalPortal>
      )}
    </div>
  );
};
