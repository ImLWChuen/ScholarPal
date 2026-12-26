"""Build a live comparison from reviewed scholarships and student-owned records."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from math import isfinite
from typing import Any
from urllib.parse import urlsplit

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.applications_interviews.models import (
    Application,
    ApplicationStage,
    AwardOffer,
    DocumentChecklistItem,
)
from app.domain.comparison.schemas import (
    MAX_COMPARISON_ITEMS,
    ComparisonAddItemRequest,
    ComparisonBoardReplaceRequest,
    ComparisonBoardResponse,
    ComparisonCostInput,
    ComparisonEligibilitySummary,
    ComparisonItemRef,
    ComparisonMatrixOption,
    ComparisonMatrixRequest,
    ComparisonMatrixResponse,
    ComparisonSlotSummary,
    ComparisonSupportBasis,
)
from app.domain.extraction_review.models import RequiredDocument
from app.domain.scholarship_discovery.models import (
    Scholarship,
    ScholarshipVersion,
    published_scholarship_filter,
)
from app.domain.shared_enums import RequirementOutcome
from app.repositories.base import with_row_lock
from app.repositories.comparison_repository import (
    ComparisonReferenceMissingError,
    board_id_for_student,
    comparison_repository,
    encode_item_ref,
)
from app.repositories.offer_repository import offer_repository
from app.services.eligibility_service import (
    evaluate_context,
    get_profile_view,
    load_scholarship_contexts,
)
from app.services.readiness import calculate_document_readiness
from app.services.scholarship_catalogue import (
    load_latest_approved_versions,
    resolve_effective_title,
)


class ComparisonItemNotFoundError(LookupError):
    pass


class ComparisonConflictError(ValueError):
    def __init__(
        self,
        code: str,
        message: str,
        current_items: list[ComparisonSlotSummary] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.max_items = MAX_COMPARISON_ITEMS
        self.current_items = current_items


@dataclass(frozen=True)
class ResolvedItem:
    ref: ComparisonItemRef
    scholarship: Scholarship
    version: ScholarshipVersion | None
    application: Application | None
    offer: AwardOffer | None = None

    @property
    def title(self) -> str:
        return resolve_effective_title(self.scholarship, self.version) or self.scholarship.title


def _require_item(resolved: dict[str, ResolvedItem], ref: ComparisonItemRef) -> ResolvedItem:
    item = resolved.get(encode_item_ref(ref))
    if item is None:
        raise ComparisonItemNotFoundError("Comparison item not found.")
    return item


def _clean_text(value: object) -> str | None:
    return (value.strip() or None) if isinstance(value, str) else None


def _portal_url(value: str) -> str | None:
    try:
        parsed = urlsplit(value)
        return value if parsed.scheme in {"http", "https"} and parsed.hostname else None
    except ValueError:
        return None


def _amount(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (float, int, str)):
        return None
    try:
        amount = float(value)
    except (ValueError, OverflowError):
        return None
    return amount if isfinite(amount) and amount >= 0 else None


def _bond_years(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value if value >= 0 else None
    amount = _amount(value)
    return int(amount) if amount is not None and amount.is_integer() else None


def _funding_gap(
    cost: ComparisonCostInput,
    support: float | None,
    currency: str | None,
    basis: ComparisonSupportBasis,
    tuition: str | None,
) -> tuple[float | None, str | None]:
    if cost.estimated_annual_cost is None:
        return None, None
    if support is None:
        return None, "Support amount not disclosed."
    if currency is None:
        return None, "Support currency not disclosed."
    if currency != cost.cost_currency:
        return None, f"Currency mismatch ({currency} vs {cost.cost_currency})."
    note = None
    if basis == "allowance_only" and tuition:
        note = "Calculated from disclosed allowance only; tuition coverage text is not quantified."
    return round(max(0.0, cost.estimated_annual_cost - support), 2), note


def _matrix_option(item: ResolvedItem, cost: ComparisonCostInput) -> ComparisonMatrixOption:
    scholarship, version, application, offer = (
        item.scholarship,
        item.version,
        item.application,
        item.offer,
    )
    raw_terms = offer.coverage_terms if offer else version.coverage_details if version else None
    terms: dict[str, Any] = raw_terms if isinstance(raw_terms, dict) else {}
    currency = _clean_text(offer.currency if offer else terms.get("currency"))
    currency = currency.upper() if currency else None
    tuition = _clean_text(terms.get("tuition"))
    allowance = _amount(terms.get("monthly_allowance"))
    if allowance is None:
        allowance = _amount(terms.get("monthly_stipend"))
    award_amount = _amount(offer.offer_amount) if offer else None
    annualized_allowance = _amount(allowance * 12) if allowance is not None else None
    support_basis: ComparisonSupportBasis = "not_disclosed"
    annual_support = None
    if award_amount is not None:
        annual_support = round(award_amount, 2)
        support_basis = "offer_amount"
    elif annualized_allowance is not None:
        annual_support = round(annualized_allowance, 2)
        support_basis = "allowance_only"

    gap, note = _funding_gap(cost, annual_support, currency, support_basis, tuition)
    benefits = terms.get("other_benefits")
    bond_note_parts: list[str] = []
    for candidate in (_clean_text(terms.get("bond_summary")), _clean_text(terms.get("notes"))):
        if candidate and candidate not in bond_note_parts:
            bond_note_parts.append(candidate)
    return ComparisonMatrixOption(
        item_type=item.ref.item_type,
        item_id=item.ref.item_id,
        scholarship_id=scholarship.id,
        application_id=application.id if application else None,
        offer_id=offer.id if offer else None,
        title=item.title,
        provider=scholarship.provider,
        application_cycle=version.application_cycle if version else None,
        deadline=offer.response_deadline if offer else version.deadline if version else None,
        official_portal_url=_portal_url(scholarship.official_portal_url),
        freshness=scholarship.freshness,
        offer_decision=offer.decision if offer else None,
        currency=currency,
        tuition_coverage=tuition,
        monthly_allowance=allowance,
        estimated_annual_support=annual_support,
        support_basis=support_basis,
        estimated_annual_cost=cost.estimated_annual_cost,
        cost_currency=cost.cost_currency if cost.estimated_annual_cost is not None else None,
        estimated_funding_gap=gap,
        funding_gap_note=note,
        bond_duration_years=offer.bond_duration_years
        if offer
        else _bond_years(terms.get("bond_years")),
        bond_notes=" · ".join(bond_note_parts) if bond_note_parts else None,
        funding_duration=_clean_text(terms.get("duration") or terms.get("funding_duration")),
        renewal_terms=_clean_text(terms.get("renewal_terms") or terms.get("renewal_conditions")),
        other_benefits=(
            [label for value in benefits if (label := _clean_text(value))]
            if isinstance(benefits, list)
            else []
        ),
        coverage_summary=_clean_text(terms.get("summary")),
    )


class ComparisonService:
    async def _resolve_items(
        self,
        db: AsyncSession,
        student_id: str,
        refs: list[ComparisonItemRef],
        *,
        lock_offers: bool = False,
    ) -> dict[str, ResolvedItem]:
        scholarship_ids = {ref.item_id for ref in refs if ref.item_type == "scholarship"}
        offer_ids = sorted({ref.item_id for ref in refs if ref.item_type == "award_offer"})
        offers: dict[str, AwardOffer] = {}
        if offer_ids:
            offer_stmt = offer_repository.apply_ownership_scope(
                select(AwardOffer).where(AwardOffer.id.in_(offer_ids)).order_by(AwardOffer.id),
                student_id,
            )
            if lock_offers:
                offer_stmt = with_row_lock(offer_stmt, db)
            for offer in await db.scalars(offer_stmt):
                offers[offer.id] = offer
        if not scholarship_ids and not offers:
            return {}

        published = {
            row.id: row
            for row in await db.scalars(
                select(Scholarship).where(
                    Scholarship.id.in_(scholarship_ids),
                    *published_scholarship_filter(include_demo=False),
                )
            )
        }
        applications = await db.scalars(
            select(Application).where(
                Application.student_id == student_id,
                (
                    Application.scholarship_id.in_(published)
                    & (Application.stage != ApplicationStage.WITHDRAWN.value)
                )
                | Application.id.in_([offer.application_id for offer in offers.values()]),
            )
        )
        application_by_id = {application.id: application for application in applications}
        active_by_scholarship = {
            application.scholarship_id: application
            for application in application_by_id.values()
            if application.stage != ApplicationStage.WITHDRAWN.value
        }
        parent_ids = {
            application.scholarship_id for application in application_by_id.values()
        } - published.keys()
        parents = dict(published)
        if parent_ids:
            parents.update(
                (row.id, row)
                for row in await db.scalars(
                    select(Scholarship).where(Scholarship.id.in_(parent_ids))
                )
            )
        versions = await load_latest_approved_versions(db, list(parents))
        resolved: dict[str, ResolvedItem] = {}
        for ref in refs:
            if ref.item_type == "scholarship":
                if ref.item_id in published and ref.item_id in versions:
                    resolved[encode_item_ref(ref)] = ResolvedItem(
                        ref,
                        published[ref.item_id],
                        versions[ref.item_id],
                        active_by_scholarship.get(ref.item_id),
                    )
            elif (offer := offers.get(ref.item_id)) is not None:
                app = application_by_id.get(offer.application_id)
                if app is not None and (parent := parents.get(app.scholarship_id)) is not None:
                    resolved[encode_item_ref(ref)] = ResolvedItem(
                        ref, parent, versions.get(parent.id), app, offer
                    )
        return resolved

    async def _matrix(
        self,
        db: AsyncSession,
        student_id: str,
        items: list[ResolvedItem],
        cost: ComparisonCostInput,
    ) -> ComparisonMatrixResponse:
        profile = await get_profile_view(db, student_id)
        versions_by_id = {item.scholarship.id: item.version.id for item in items if item.version}
        eligibility: dict[str, ComparisonEligibilitySummary] = {}
        if profile is not None and versions_by_id:
            contexts = await load_scholarship_contexts(db, list(versions_by_id))
            for scholarship_id, context in contexts.items():
                if context.version_id != versions_by_id[scholarship_id]:
                    continue
                result = evaluate_context(context, profile, student_id)
                counts = Counter(row.state for row in result.evaluations)
                eligibility[scholarship_id] = ComparisonEligibilitySummary(
                    overall_status=result.overall_result,
                    satisfied_count=counts[RequirementOutcome.SATISFIED],
                    unmet_count=counts[RequirementOutcome.UNMET],
                    unresolved_count=counts[RequirementOutcome.UNRESOLVED],
                    total_requirements=len(result.evaluations),
                )

        active_items = [
            item
            for item in items
            if item.application and item.application.stage != ApplicationStage.WITHDRAWN.value
        ]
        doc_ids: dict[str, list[str]] = defaultdict(list)
        checklist: dict[str, list[DocumentChecklistItem]] = defaultdict(list)
        if active_items:
            for doc in await db.scalars(
                select(RequiredDocument).where(
                    RequiredDocument.scholarship_version_id.in_(
                        {item.version.id for item in active_items if item.version}
                    ),
                    RequiredDocument.is_mandatory.is_(True),
                )
            ):
                doc_ids[doc.scholarship_version_id].append(doc.id)
            for check in await db.scalars(
                select(DocumentChecklistItem).where(
                    DocumentChecklistItem.application_id.in_(
                        {item.application.id for item in active_items if item.application}
                    )
                )
            ):
                checklist[check.application_id].append(check)

        options = []
        for item in items:
            option = _matrix_option(item, cost)
            option.eligibility = eligibility.get(item.scholarship.id)
            if item.application and item.application.stage != ApplicationStage.WITHDRAWN.value:
                option.readiness = calculate_document_readiness(
                    doc_ids[item.version.id] if item.version else None,
                    checklist[item.application.id],
                )
            options.append(option)
        return ComparisonMatrixResponse(
            count=len(options),
            estimated_annual_cost=cost.estimated_annual_cost,
            cost_currency=cost.cost_currency if cost.estimated_annual_cost is not None else None,
            has_student_profile=profile is not None,
            options=options,
        )

    async def _load_board(
        self, db: AsyncSession, student_id: str, *, lock: bool = True
    ) -> tuple[list[ComparisonItemRef], bool]:
        if lock:
            await comparison_repository.lock_current_board(db, student_id=student_id)
        rows = await comparison_repository.get_current_board_items(db, student_id=student_id)
        refs: list[ComparisonItemRef] = []
        dirty = False
        for row in rows:
            try:
                ref = ComparisonItemRef(item_type=row.item_type, item_id=row.item_ref_id)
            except ValidationError:
                dirty = True
                continue
            if (row.item_type == "scholarship" and row.scholarship_id is None) or (
                row.item_type == "award_offer" and row.award_offer_id is None
            ):
                dirty = True
            refs.append(ref)
        return refs, dirty

    @staticmethod
    def _prune(
        refs: list[ComparisonItemRef], resolved: dict[str, ResolvedItem]
    ) -> tuple[list[ComparisonItemRef], list[ComparisonItemRef]]:
        kept: list[ComparisonItemRef] = []
        pruned: list[ComparisonItemRef] = []
        for ref in refs:
            if (
                encode_item_ref(ref) not in resolved
                or ref in kept
                or len(kept) >= MAX_COMPARISON_ITEMS
            ):
                pruned.append(ref)
            else:
                kept.append(ref)
        return kept, pruned

    async def _board_response(
        self,
        db: AsyncSession,
        student_id: str,
        refs: list[ComparisonItemRef],
        resolved: dict[str, ResolvedItem],
        cost: ComparisonCostInput,
        *,
        pruned: list[ComparisonItemRef] | None = None,
        save: bool = False,
    ) -> ComparisonBoardResponse:
        matrix = await self._matrix(
            db, student_id, [_require_item(resolved, ref) for ref in refs], cost
        )
        response = ComparisonBoardResponse(
            board_id=board_id_for_student(student_id),
            items=refs,
            pruned_items=pruned or [],
            matrix=matrix,
        )
        if save:
            try:
                await comparison_repository.save_current_board_items(
                    db, student_id=student_id, items=refs
                )
            except ComparisonReferenceMissingError as exc:
                raise ComparisonItemNotFoundError(str(exc)) from exc
        return response

    async def get_current(
        self, db: AsyncSession, student_id: str, cost: ComparisonCostInput
    ) -> ComparisonBoardResponse:
        refs, dirty = await self._load_board(db, student_id, lock=False)
        resolved = await self._resolve_items(db, student_id, refs)
        kept, pruned = self._prune(refs, resolved)
        if dirty or pruned:
            refs, dirty = await self._load_board(db, student_id)
            resolved = await self._resolve_items(db, student_id, refs, lock_offers=True)
            kept, pruned = self._prune(refs, resolved)
        return await self._board_response(
            db, student_id, kept, resolved, cost, pruned=pruned, save=dirty or bool(pruned)
        )

    async def replace_board(
        self, db: AsyncSession, student_id: str, request: ComparisonBoardReplaceRequest
    ) -> ComparisonBoardResponse:
        await comparison_repository.lock_current_board(db, student_id=student_id)
        resolved = await self._resolve_items(db, student_id, request.items, lock_offers=True)
        return await self._board_response(
            db, student_id, request.items, resolved, request, save=True
        )

    async def add_or_replace_item(
        self, db: AsyncSession, student_id: str, request: ComparisonAddItemRequest
    ) -> ComparisonBoardResponse:
        incoming = ComparisonItemRef(item_type=request.item_type, item_id=request.item_id)
        refs, dirty = await self._load_board(db, student_id)
        resolved = await self._resolve_items(db, student_id, [incoming, *refs], lock_offers=True)
        kept, pruned = self._prune(refs, resolved)
        try:
            updated = self._updated_items(request, incoming, kept, resolved)
        except (ComparisonItemNotFoundError, ComparisonConflictError):
            if dirty or pruned:
                try:
                    await comparison_repository.save_current_board_items(
                        db, student_id=student_id, items=kept
                    )
                except ComparisonReferenceMissingError as exc:
                    raise ComparisonItemNotFoundError(str(exc)) from exc
            raise
        return await self._board_response(
            db,
            student_id,
            updated,
            resolved,
            request,
            pruned=pruned,
            save=dirty or bool(pruned) or updated != kept,
        )

    @staticmethod
    def _updated_items(
        request: ComparisonAddItemRequest,
        incoming: ComparisonItemRef,
        kept: list[ComparisonItemRef],
        resolved: dict[str, ResolvedItem],
    ) -> list[ComparisonItemRef]:
        _require_item(resolved, incoming)
        updated = kept.copy()
        if request.replace_item_type is not None:
            target = ComparisonItemRef(
                item_type=request.replace_item_type, item_id=request.replace_item_id
            )
            if target not in kept:
                raise ComparisonItemNotFoundError(
                    "Target item to replace is not in your comparison board."
                )
            if incoming != target and incoming in kept:
                raise ComparisonConflictError(
                    "item_already_in_comparison", "Item is already in the comparison board."
                )
            updated[kept.index(target)] = incoming
        elif incoming not in kept:
            if len(kept) >= MAX_COMPARISON_ITEMS:
                summaries = [
                    ComparisonSlotSummary(
                        **item.ref.model_dump(),
                        title=item.title,
                        provider=item.scholarship.provider,
                    )
                    for item in (_require_item(resolved, ref) for ref in kept)
                ]
                raise ComparisonConflictError(
                    "comparison_limit_reached",
                    "Comparison board is limited to 3 items. Remove an existing item or specify "
                    "replace_item_type and replace_item_id to replace one.",
                    summaries,
                )
            updated.append(incoming)
        return updated

    async def remove_item(
        self,
        db: AsyncSession,
        student_id: str,
        target: ComparisonItemRef,
        cost: ComparisonCostInput,
    ) -> ComparisonBoardResponse:
        refs, dirty = await self._load_board(db, student_id)
        resolved = await self._resolve_items(db, student_id, refs, lock_offers=True)
        kept, pruned = self._prune(refs, resolved)
        if target not in kept:
            if dirty or pruned:
                try:
                    await comparison_repository.save_current_board_items(
                        db, student_id=student_id, items=kept
                    )
                except ComparisonReferenceMissingError as exc:
                    raise ComparisonItemNotFoundError(str(exc)) from exc
            raise ComparisonItemNotFoundError("Item to remove is not in your comparison board.")
        kept.remove(target)
        return await self._board_response(
            db, student_id, kept, resolved, cost, pruned=pruned, save=True
        )

    async def build_matrix(
        self, db: AsyncSession, student_id: str, request: ComparisonMatrixRequest
    ) -> ComparisonMatrixResponse:
        resolved = await self._resolve_items(db, student_id, request.items)
        return await self._matrix(
            db, student_id, [_require_item(resolved, ref) for ref in request.items], request
        )


comparison_service = ComparisonService()
