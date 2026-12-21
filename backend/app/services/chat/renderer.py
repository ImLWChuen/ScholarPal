from __future__ import annotations

from datetime import UTC, datetime
from functools import lru_cache

import yaml

from app.core.config import BACKEND_DIR
from app.domain.eligibility_impact.schemas import (
    EligibilityEvaluationBatch,
    EligibilityEvaluationResult,
    EligibilityImpactItem,
    EligibilityWhatIfResponse,
    ProfileChangeProposalResponse,
    RequirementEvaluation,
)
from app.domain.shared_enums import OverallEligibility, RequirementOutcome, UnresolvedReason
from app.services.chat.schemas import (
    ChatBlock,
    EligibilityCardBlock,
    NoticeBlock,
    ProposalCardBlock,
    TextBlock,
    WhatIfDiffBlock,
)


@lru_cache(maxsize=1)
def templates() -> dict[str, str]:
    path = BACKEND_DIR / "app" / "knowledge" / "templates" / "en.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def text(key: str, **values: object) -> str:
    return templates()[key].format(**values)


def value_text(value: object) -> object:
    return text("unknown_data") if value is None or value == "" else value


def _deadline_passed(deadline: datetime | None, now: datetime) -> bool:
    if deadline is None:
        return False
    current = now if now.tzinfo else now.replace(tzinfo=UTC)
    date = deadline if deadline.tzinfo else deadline.replace(tzinfo=UTC)
    return date < current


def _reason(item: RequirementEvaluation, *, simulated: bool = False) -> str:
    name = item.criterion_name
    if name != "CGPA":
        name = name.casefold()
    if item.reason_code == UnresolvedReason.MISSING_STUDENT_DATA:
        return text("requirement_reason_missing", name=name)
    if item.reason_code:
        return text("requirement_reason_human")
    if (
        item.operator in {"gte", "lte", "gt", "lt", "eq"}
        and (item.criterion_name == "CGPA" or item.unit == "RM/month")
        and item.student_value is not None
        and item.required_value is not None
    ):
        unit = f" {item.unit}" if item.unit else ""
        return text(
            "compare_simulated" if simulated else "compare_value",
            name=name,
            actual=f"{item.student_value}{unit}",
            comparison=text(f"comparison_{item.operator}"),
            required=f"{item.required_value}{unit}",
        )
    return text("requirement_reason_rule", reason=item.reason)


def evaluation_card(
    result: EligibilityEvaluationResult, *, now: datetime | None = None, explain: bool = False
) -> EligibilityCardBlock:
    at = now or datetime.now(UTC)
    requirements = []
    for item in result.evaluations:
        requirements.append(
            {
                "name": item.criterion_name,
                "state": item.state.value,
                "state_label": text(f"state_{item.state.value}"),
                "mandatory": item.is_mandatory,
                "label": text(
                    "requirement_required" if item.is_mandatory else "requirement_optional"
                ),
                "required": value_text(item.required_value),
                "yours": value_text(item.student_value),
                "reason": _reason(item),
                "reason_code": item.reason_code.value if item.reason_code else None,
                "source_excerpt": item.source_excerpt,
            }
        )
    verdict_labels = {
        OverallEligibility.MEETS_REQUIREMENTS: text("verdict_meets"),
        OverallEligibility.NEEDS_CLARIFICATION: text("verdict_needs_clarification"),
        OverallEligibility.DOES_NOT_MEET: text("verdict_does_not_meet"),
    }
    overall_reason_code = result.overall_reason_code.value if result.overall_reason_code else None
    overall_reason = (
        text("no_requirements")
        if result.overall_reason_code == UnresolvedReason.NO_REQUIREMENTS
        else None
    )
    if explain and not overall_reason:
        unmet = [
            r.criterion_name
            for r in result.evaluations
            if r.is_mandatory and r.state == RequirementOutcome.UNMET
        ]
        if unmet:
            overall_reason = text("explain_unmet", names=", ".join(unmet))
        elif result.overall_result == OverallEligibility.MEETS_REQUIREMENTS:
            overall_reason = text("explain_meets")
        else:
            overall_reason = missing_data_text(result)
    return EligibilityCardBlock(
        scholarship_id=result.scholarship_id,
        scholarship_title=result.scholarship_title or result.scholarship_id,
        overall_result=result.overall_result.value,
        overall_label=verdict_labels[result.overall_result],
        overall_reason_code=overall_reason_code,
        overall_reason=overall_reason,
        is_simulation=result.is_simulation,
        freshness=result.freshness or "uncertain",
        last_verified_at=result.last_verified_at.isoformat() if result.last_verified_at else None,
        scholarship_status=result.scholarship_status or "unknown",
        deadline=result.deadline.isoformat() if result.deadline else None,
        deadline_passed=_deadline_passed(result.deadline, at),
        deadline_note=(text("deadline_warning") if _deadline_passed(result.deadline, at) else None),
        requirements=requirements,
        disclaimer=text("disclaimer"),
    )


def evaluation_blocks(
    batch: EligibilityEvaluationBatch, *, now: datetime | None = None
) -> list[ChatBlock]:
    blocks: list[ChatBlock] = [evaluation_card(item, now=now) for item in batch.items]
    if not blocks:
        blocks.append(TextBlock(text=text("no_active" if batch.scope == "all" else "no_scope")))
    if batch.truncated:
        blocks.append(NoticeBlock(code="truncated", text=text("truncated_results")))
    return blocks


def _verdict_label(result: OverallEligibility) -> str:
    keys = {
        OverallEligibility.MEETS_REQUIREMENTS: "verdict_meets",
        OverallEligibility.NEEDS_CLARIFICATION: "verdict_needs_clarification",
        OverallEligibility.DOES_NOT_MEET: "verdict_does_not_meet",
    }
    return text(keys[result])


def _impact_row(item: EligibilityImpactItem) -> dict[str, object]:
    changed_ids = {change.requirement_id for change in item.changed_requirements}
    return {
        "scholarship_id": item.scholarship_id,
        "title": item.scholarship_title or item.scholarship_id,
        "before": _verdict_label(item.before.overall_result),
        "after": _verdict_label(item.after.overall_result),
        "explanation": " ".join(
            _reason(rule, simulated=True)
            for rule in item.after.evaluations
            if rule.requirement_id in changed_ids and rule.criterion_name == "CGPA"
        ),
        "changed_requirements": [
            {
                "requirement_id": change.requirement_id,
                "state_before": change.state_before.value if change.state_before else None,
                "state_after": change.state_after.value if change.state_after else None,
                "value_before": value_text(change.student_value_before),
                "value_after": value_text(change.student_value_after),
            }
            for change in item.changed_requirements
        ],
    }


def whatif_block(result: EligibilityWhatIfResponse) -> WhatIfDiffBlock:
    unchanged = [
        {
            "scholarship_id": item.scholarship_id,
            "title": item.scholarship_title or item.scholarship_id,
            "overall_result": _verdict_label(item.overall_result),
        }
        for item in result.unchanged
    ]
    summary = " ".join(
        text("unchanged_summary_item", title=item["title"], verdict=item["overall_result"])
        for item in unchanged
    )
    if result.evaluated_count == 0:
        summary = text("simulation_empty")
    return WhatIfDiffBlock(
        scope=result.scope,
        items=[_impact_row(item) for item in result.items],
        unchanged=unchanged,
        summary=summary,
        evaluated_count=result.evaluated_count,
        truncated=result.truncated or result.unchanged_truncated,
        banner=text("simulation_banner"),
    )


def proposal_block(result: ProfileChangeProposalResponse) -> ProposalCardBlock:
    changes = [
        {
            "field": change.field,
            "label": change.label,
            "before": value_text(change.before),
            "after": value_text(change.after),
            "unit": change.unit,
        }
        for change in result.changes
    ]
    return ProposalCardBlock(
        proposal_id=result.proposal_id,
        expires_at=result.expires_at.isoformat(),
        changes=changes,
        impact=whatif_block(result.impact),
        notice=text("confirm_hint"),
    )


def result_from_proposal_result(result: dict[str, object]) -> list[ChatBlock]:
    """Render stored confirm impact only; the assistant never confirms or writes."""
    try:
        now = datetime.now(UTC)
        response = ProfileChangeProposalResponse.model_validate(
            {
                "proposal_id": result["proposal_id"],
                "status": "confirmed",
                "server_now": now,
                "expires_at": now,
                "changes": result["applied_changes"],
                "impact": result["impact"],
            }
        )
        return [whatif_block(response.impact)]
    except (KeyError, ValueError, TypeError):
        return [NoticeBlock(code="impact_unavailable", text=text("no_impact_summary"))]


def missing_data_text(result: EligibilityEvaluationResult) -> str:
    if result.overall_reason_code == UnresolvedReason.NO_REQUIREMENTS:
        return text("no_requirements")
    missing = [
        item.criterion_name
        for item in result.evaluations
        if item.state == RequirementOutcome.UNRESOLVED
        and item.reason_code == UnresolvedReason.MISSING_STUDENT_DATA
    ]
    if missing:
        return text("missing_data_found", names=", ".join(missing))
    unresolved = [
        item for item in result.evaluations if item.state == RequirementOutcome.UNRESOLVED
    ]
    if unresolved:
        return text("missing_data_human")
    return text("missing_data_none")
