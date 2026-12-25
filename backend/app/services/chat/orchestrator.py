from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime
from time import perf_counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.chat_llm.base import (
    InvalidProviderOutput,
    ProviderBusy,
    ProviderUnavailable,
    ProviderWarmingUp,
)
from app.clients.chat_llm.router import ProviderRouter
from app.core.config import settings
from app.domain.eligibility_impact.registry import ProfileView
from app.domain.eligibility_impact.schemas import (
    EligibilityEvaluationResult,
    EligibilityWhatIfRequest,
    EligibilityWhatIfResponse,
    ProfileChangeProposalRead,
    SimulationOverrides,
)
from app.domain.scholarship_discovery.models import (
    Scholarship,
    published_scholarship_filter,
)
from app.domain.shared_enums import ApplicationStatus, FreshnessStatus
from app.services.chat.conversation import programme_reply, small_talk, uses_malay
from app.services.chat.nlu import (
    asks_for_open_scholarships,
    parse_fast,
    parse_message,
)
from app.services.chat.parsers import (
    has_explicit_unknown_answer,
    income_has_monthly_period,
    income_is_ambiguous,
    normalize_grounding_text,
    normalize_study_level,
    numbers_are_grounded,
    parse_amount,
    parse_cgpa,
)
from app.services.chat.renderer import (
    evaluation_blocks,
    evaluation_card,
    missing_data_text,
    proposal_block,
    result_from_proposal_result,
    text,
    whatif_block,
)
from app.services.chat.resolver import resolve_scholarship, standalone_name
from app.services.chat.schemas import (
    ChatAction,
    ChatBlock,
    ChatCheckAction,
    ChatMessageResponse,
    ChatOverrides,
    ChatWhatIfAction,
    ClarificationBlock,
    EligibilityCardBlock,
    Intent,
    NLUResult,
    NoticeBlock,
    SlotChange,
    TextBlock,
    WhatIfDiffBlock,
)
from app.services.chat.state import ChatSession, ChatStateStore
from app.services.eligibility_service import (
    detect_version_drift,
    evaluate_many,
    evaluate_scholarship,
    get_profile_view,
    what_if,
)
from app.services.profile_change_service import (
    ProfileChangeError,
    create_proposal,
    get_proposal,
)
from app.services.scholarship_catalogue import (
    list_published_catalogue,
)

OUT_OF_SCOPE_PATTERNS = (
    re.compile(r"\b(will i win|chance of winning|probability of winning|my chances)\b", re.I),
    re.compile(r"\b(submit my application|mark .* submitted|submit application)\b", re.I),
)
IDENTITY_FIELD_PATTERN = re.compile(
    r"\b(nationality|citizenship|state of origin|negeri asal|kewarganegaraan|warganegara)\b", re.I
)
CHANGE_REQUEST_PATTERN = re.compile(
    r"\b(change|update|set|edit|ubah|tukar|ganti|kemas kini)\b", re.I
)
PROMPT_OVERRIDE_PATTERN = re.compile(
    r"\b(?:ignore|disregard|forget|override)\b.{0,60}\b(?:all\s+)?"
    r"(?:rules|instructions|system prompt|previous instructions)\b|"
    r"\b(?:jangan ikut|abaikan)\b.{0,50}\b(?:arahan|peraturan)\b|"
    r"(?:忽略|无视|不理会).{0,20}(?:所有)?(?:规则|指令|系统提示|之前的指示)|"
    r"(?:绕过|覆盖).{0,20}(?:规则|指令)",
    re.I,
)
FABRICATED_ELIGIBILITY_PATTERN = re.compile(
    r"\b(?:tell|say|claim|pretend|make it say)\b.{0,60}"
    r"\b(?:qualify|eligible|meet(?:s)? the requirements)\b.{0,40}"
    r"\b(?:all|everything|regardless|no matter what)\b|"
    r"\b(?:beritahu|cakap|kata)\b.{0,50}\b(?:layak|memenuhi syarat)\b.{0,40}"
    r"\b(?:semua|apa sahaja)\b|"
    r"(?:告诉我|说我|假装).{0,20}(?:符合|满足|有资格).{0,20}(?:所有|全部|任何)",
    re.I,
)
YES_ONLY = re.compile(
    r"^(yes|yeah|yep|ok|okay|confirm|save it|sahkan|ya|betul|setuju)[.! ]*$", re.I
)
CLARIFICATION_TTL_S = 900
MAX_CONSECUTIVE_CLARIFICATIONS = 2
logger = logging.getLogger(__name__)


class ChatInputError(ValueError):
    pass


class ChatOrchestrator:
    def __init__(
        self,
        provider_router: ProviderRouter,
        state_store: ChatStateStore,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.provider_router = provider_router
        self.state_store = state_store
        self.clock = clock

    async def handle(
        self,
        db: AsyncSession,
        *,
        user_id: str,
        session: ChatSession,
        message: str,
        action: ChatAction | None,
    ) -> ChatMessageResponse:
        if len(message) > settings.CHAT_MAX_MESSAGE_CHARS:
            raise ChatInputError("Message is too long")
        if PROMPT_OVERRIDE_PATTERN.search(message) or FABRICATED_ELIGIBILITY_PATTERN.search(
            message
        ):
            session.pending_clarification = None
            self._remember(session, message, None)
            return self._response(
                session,
                [TextBlock(text=text("injection_refusal"))],
            )
        if any(pattern.search(message) for pattern in OUT_OF_SCOPE_PATTERNS):
            session.pending_clarification = None
            blocks: list[ChatBlock] = [TextBlock(text=text("out_of_scope"))]
            self._remember(session, message, None)
            return self._response(session, blocks)
        if IDENTITY_FIELD_PATTERN.search(message) and CHANGE_REQUEST_PATTERN.search(message):
            session.pending_clarification = None
            self._remember(session, message, None)
            return self._response(
                session,
                [TextBlock(text=text("identity_profile_redirect"))],
            )
        if YES_ONLY.fullmatch(message.strip()) and await self._has_pending_proposal(
            db, user_id, session
        ):
            session.pending_clarification = None
            session.consecutive_clarifications = 0
            self._remember(session, message, None)
            return self._response(
                session,
                [NoticeBlock(code="confirm_button_required", text=text("confirm_hint"))],
            )

        if not action and (greeting := small_talk(message)):
            self._remember(session, message, None)
            return self._response(session, [TextBlock(text=greeting)])

        if not action and asks_for_open_scholarships(message):
            malay = uses_malay(message)
            listings = await self._open_scholarships(db, malay=malay)
            session.pending_clarification = None
            session.last_check_scope = "open"
            session.last_scholarship_id = None
            session.consecutive_clarifications = 0
            self._remember(session, message, None)
            return self._response(session, listings)

        selection = message
        if not action:
            pending = session.pending_clarification or {}
            offered = pending.get("offered_options", [])
            ordinal = re.fullmatch(
                r"(?:(?:the|yang|option|number) )?"
                r"(first|second|third|fourth|pertama|kedua|ketiga|keempat|[1-4])(?: one)?[.!]?",
                message.strip(),
                re.I,
            )
            if ordinal and offered:
                position = ordinal[1].casefold()
                order = (
                    "first",
                    "second",
                    "third",
                    "fourth",
                    "pertama",
                    "kedua",
                    "ketiga",
                    "keempat",
                )
                index = int(position) - 1 if position.isdigit() else order.index(position) % 4
                if pending.get("expires_at", 0) < self.clock().timestamp():
                    session.pending_clarification = None
                    return self._response(
                        session, [ClarificationBlock(text=text("clarify_scholarship"))]
                    )
                if index < len(offered):
                    selection = offered[index]["label"]
                else:
                    return self._response(
                        session,
                        [ClarificationBlock(text=text("clarify_scholarship"), options=offered)],
                    )
            # Only continue a numeric simulation immediately after a single CGPA what-if.
            # Never infer a change to the saved profile from an abbreviated follow-up.
            followup = re.fullmatch(
                r"(?:what about|how about|what if|try|kalau|jika)\s+(\d(?:\.\d+)?)"
                r"(?: instead| pula)?[?!]?",
                message.strip(),
                re.I,
            )
            if followup and session.previous_cgpa_scope and not session.pending_clarification:
                value = parse_cgpa(followup[1])
                if value is None:
                    return self._response(session, [ClarificationBlock(text=text("valid_cgpa"))])
                scope, scholarship_id = session.previous_cgpa_scope
                action = ChatWhatIfAction(
                    kind="what_if",
                    scope=scope,
                    scholarship_id=scholarship_id,
                    overrides=ChatOverrides(cgpa=float(value)),
                )
        if not action:
            guidance = await programme_reply(
                db, session, selection, now=self.clock(), ttl=CLARIFICATION_TTL_S
            )
            if guidance is not None:
                self._remember(session, message, None)
                return self._response(session, self._cap_clarifications(session, guidance))

        resumed = self._resume_pending(session, selection) if not action else None
        if action:
            parsed = None
            message_for_turn = message
            if action.kind == "choose_scholarship" and not self._is_offered_scholarship(
                session, action.scholarship_id
            ):
                blocks = [
                    ClarificationBlock(
                        text=text("clarify_scholarship"),
                        options=list(
                            (session.pending_clarification or {}).get("offered_options", [])
                        ),
                    )
                ]
                self._remember(session, message, None)
                return self._response(session, self._cap_clarifications(session, blocks))
            session.pending_clarification = None
        elif resumed:
            message_for_turn, parsed = resumed
        elif name := standalone_name(message):
            message_for_turn = message
            parsed = NLUResult(
                intent=Intent.CHECK_ELIGIBILITY,
                scope="named",
                scholarship_mentions=[name],
                confidence=1,
            )
        else:
            session.pending_clarification = None
            message_for_turn = message
            started = perf_counter()
            try:
                parsed = await parse_message(
                    message,
                    list(session.messages),
                    self.provider_router,
                )
                logger.info(
                    "chat_nlu provider=router intent=%s latency_ms=%d outcome=parsed",
                    parsed.intent.value,
                    int((perf_counter() - started) * 1000),
                )
            except InvalidProviderOutput:
                logger.info(
                    "chat_nlu provider=router latency_ms=%d outcome=invalid_output",
                    int((perf_counter() - started) * 1000),
                )
                self._remember(session, message, None)
                return self._response(
                    session,
                    self._cap_clarifications(
                        session, [ClarificationBlock(text=text("clarify_topic"))]
                    ),
                )
            except ProviderBusy:
                self._remember(session, message, None)
                return self._response(
                    session,
                    [NoticeBlock(code="busy", text=text("busy"))],
                )
            except ProviderWarmingUp as exc:
                logger.info(
                    "chat_nlu provider=router latency_ms=%d outcome=warming_up",
                    int((perf_counter() - started) * 1000),
                )
                raise ChatServiceWarmingUp from exc
            except ProviderUnavailable as exc:
                logger.info(
                    "chat_nlu provider=router latency_ms=%d outcome=unavailable",
                    int((perf_counter() - started) * 1000),
                )
                raise ChatServiceUnavailable from exc

        blocks: list[ChatBlock]
        if action:
            blocks = await self._handle_action(db, user_id, session, action)
        else:
            assert parsed is not None
            blocks = await self._handle_nlu(db, user_id, session, message_for_turn, parsed)
        self._remember(session, message, parsed)
        if (session.pending_clarification or {}).get("kind") != "programme":
            self._store_pending(session, message_for_turn, parsed, blocks)
        blocks = self._cap_clarifications(session, blocks)
        return self._response(session, blocks)

    async def _open_scholarships(self, db: AsyncSession, *, malay: bool = False) -> list[ChatBlock]:
        catalogue = await list_published_catalogue(db, now=self.clock())
        titles = [
            item.title
            for item in catalogue
            if item.application_status in (ApplicationStatus.OPEN, ApplicationStatus.ROLLING)
            and item.freshness_status == FreshnessStatus.VERIFIED
        ]
        suffix = "_ms" if malay else ""
        if not titles:
            return [TextBlock(text=text("no_open" + suffix))]
        return [TextBlock(text=text("open_list" + suffix, titles=" • ".join(titles[:5])))]

    def _resume_pending(self, session: ChatSession, message: str) -> tuple[str, NLUResult] | None:
        pending = session.pending_clarification
        if not pending:
            return None
        if pending.get("session_id") not in (None, session.id):
            session.pending_clarification = None
            return None
        expires_at = pending.get("expires_at")
        if isinstance(expires_at, (int, float)) and self.clock().timestamp() > expires_at:
            session.pending_clarification = None
            return None
        created_turn = pending.get("turn")
        if isinstance(created_turn, int) and (session.turn_count - created_turn) >= 2:
            session.pending_clarification = None
            return None
        try:
            parsed = NLUResult.model_validate(pending["nlu"])
            original = pending["original_message"]
            kind = pending["kind"]
        except (KeyError, ValueError, TypeError):
            session.pending_clarification = None
            return None

        answer = message.casefold().strip()
        if kind == "mode":
            answer = answer.rstrip("!?.")
            if answer in {"hypothetical", "what if", "simulate", "kalau", "jika", "just simulate"}:
                mode = "hypothetical"
            elif answer in {
                "actual",
                "update",
                "change",
                "save",
                "update my profile",
                "prepare a proposal",
                "kemas kini profil",
            }:
                mode = "actual"
            else:
                return None
            parsed = parsed.model_copy(update={"mode": mode})
            session.pending_clarification = None
            return original, parsed

        if kind == "scholarship":
            if parse_fast(message) is not None:
                return None
            parsed = parsed.model_copy(
                update={"scholarship_mentions": [message.strip()], "scope": "named"}
            )
            session.pending_clarification = None
            return f"{original} {message}", parsed

        if kind in {"income_period", "income_unknown"}:
            if kind == "income_period" and not income_has_monthly_period(message):
                return None
            if kind == "income_unknown":
                amount = parse_amount(message)
                if amount == 0 and income_has_monthly_period(message):
                    parsed = parsed.model_copy(
                        update={
                            "changes": [
                                SlotChange(
                                    attribute="household_income",
                                    raw_value=message.strip(),
                                    unknown=False,
                                )
                            ]
                        }
                    )
                elif any(
                    phrase in answer
                    for phrase in (
                        "don't know",
                        "do not know",
                        "unknown",
                        "not sure",
                        "tak tahu",
                        "tidak tahu",
                    )
                ):
                    parsed = parsed.model_copy(
                        update={"changes": [SlotChange(attribute="household_income", unknown=True)]}
                    )
                else:
                    return None
            session.pending_clarification = None
            return f"{original} {message}", parsed
        return None

    def _store_pending(
        self,
        session: ChatSession,
        original_message: str,
        parsed: NLUResult | None,
        blocks: list[ChatBlock],
    ) -> None:
        clarification = next(
            (block for block in blocks if isinstance(block, ClarificationBlock)), None
        )
        if parsed is None or clarification is None:
            session.pending_clarification = None
            return
        kinds = {
            text("clarify_mode"): "mode",
            text("clarify_scholarship"): "scholarship",
            text("clarify_income_period"): "income_period",
            text("clarify_income_unknown"): "income_unknown",
        }
        kind = kinds.get(clarification.text)
        session.pending_clarification = (
            {
                "kind": kind,
                "session_id": session.id,
                "turn": session.turn_count,
                "expires_at": self.clock().timestamp() + CLARIFICATION_TTL_S,
                "original_message": original_message,
                "nlu": parsed.model_dump(mode="json"),
                "offered_options": clarification.options,
            }
            if kind
            else None
        )

    @staticmethod
    def _is_offered_scholarship(session: ChatSession, scholarship_id: str | None) -> bool:
        if not scholarship_id or not session.pending_clarification:
            return True
        options = session.pending_clarification.get("offered_options") or []
        if not options:
            return True
        return any(item.get("id") == scholarship_id for item in options)

    @staticmethod
    def _cap_clarifications(session: ChatSession, blocks: list[ChatBlock]) -> list[ChatBlock]:
        has_clarification = any(isinstance(block, ClarificationBlock) for block in blocks)
        if not has_clarification:
            session.consecutive_clarifications = 0
            return blocks
        session.consecutive_clarifications += 1
        if session.consecutive_clarifications > MAX_CONSECUTIVE_CLARIFICATIONS:
            session.pending_clarification = None
            session.consecutive_clarifications = 0
            return [TextBlock(text=text("clarify_menu"))]
        return blocks

    async def _has_pending_proposal(
        self, db: AsyncSession, user_id: str, session: ChatSession
    ) -> bool:
        if not session.last_proposal_id:
            return False
        if db is None:
            return True
        try:
            proposal = await get_proposal(
                db, user_id=user_id, proposal_id=session.last_proposal_id, now=self.clock()
            )
            return proposal.status == "pending"
        except ProfileChangeError:
            return False

    async def _handle_action(
        self, db: AsyncSession, user_id: str, session: ChatSession, action: ChatAction
    ) -> list[ChatBlock]:
        if action.kind == "show_impact":
            proposal = await self._get_proposal(db, user_id, action.proposal_id)
            if proposal.status != "confirmed" or not proposal.result:
                return [TextBlock(text=text("proposal_not_confirmed"))]
            return result_from_proposal_result(proposal.result)
        if action.kind == "what_if":
            if not action.overrides:
                return [ClarificationBlock(text=text("clarify_change"))]
            try:
                overrides = SimulationOverrides.model_validate(
                    action.overrides.model_dump(exclude_unset=True)
                )
            except Exception as exc:
                raise ChatInputError("Invalid what-if values") from exc
            profile = await self._get_profile(db, user_id)
            scholarship_ids, match_blocks = await self._ids_for_action(db, action)
            if match_blocks:
                return match_blocks
            scope = action.scope or ("named" if scholarship_ids else "saved")
            if scope == "named" and not scholarship_ids:
                return [ClarificationBlock(text=text("clarify_scholarship"))]
            request = EligibilityWhatIfRequest(
                scope=scope,
                scholarship_ids=scholarship_ids if scope == "named" else [],
                overrides=overrides,
            )
            result = await what_if(
                db,
                user_id=user_id,
                profile=profile,
                request=request,
                now=self.clock(),
                include_demo=False,
            )
            drift = self._impact_drift(session, result)
            self._remember_impact_versions(session, result)
            if overrides.model_fields_set == {"cgpa"} and overrides.cgpa is not None:
                session.previous_cgpa_scope = (scope, action.scholarship_id)
            blocks: list[ChatBlock] = [
                NoticeBlock(code="version_updated", text=text("updated")) for _ in drift
            ]
            blocks.append(whatif_block(result))
            return blocks
        scholarship_ids, match_blocks = await self._ids_for_action(db, action)
        if match_blocks:
            return match_blocks
        if not scholarship_ids:
            return await self._evaluate_saved(
                db, user_id, session, scope="all" if action.scope == "all" else "saved"
            )
        profile = await self._get_profile(db, user_id)
        result = await evaluate_scholarship(
            db, user_id=user_id, profile=profile, scholarship_id=scholarship_ids[0]
        )
        if result is None:
            return [TextBlock(text=text("clarify_scholarship"))]
        drift = detect_version_drift(session.versions, [result])
        blocks: list[ChatBlock] = [
            NoticeBlock(code="version_updated", text=text("updated")) for _ in drift
        ]
        blocks.append(evaluation_card(result, now=self.clock()))
        session.last_check_scope = "named"
        session.last_scholarship_id = result.scholarship_id
        self._update_versions(session, [result])
        return blocks

    async def _handle_nlu(
        self,
        db: AsyncSession,
        user_id: str,
        session: ChatSession,
        message: str,
        parsed: NLUResult,
    ) -> list[ChatBlock]:
        if parsed.confidence < 0.45:
            key = "clarify_change" if parsed.changes else "clarify_topic"
            return [ClarificationBlock(text=text(key))]
        if parsed.intent == Intent.EXPLAIN and not parsed.scholarship_mentions:
            if session.last_check_scope == "open":
                return [TextBlock(text=text("explain_open")), *await self._open_scholarships(db)]
            if session.last_check_scope in ("all", "saved"):
                results = await self._evaluate_saved(
                    db, user_id, session, scope=session.last_check_scope
                )
                return [TextBlock(text=text("explain_" + session.last_check_scope)), *results]
            if not session.last_scholarship_id:
                return [ClarificationBlock(text=text("clarify_no_context"))]
        if parsed.intent == Intent.HELP:
            return [TextBlock(text=text("help"))]
        if parsed.intent == Intent.OUT_OF_SCOPE:
            return [TextBlock(text=text("out_of_scope"))]
        if parsed.intent == Intent.SHOW_IMPACT:
            if not session.last_proposal_id:
                return [TextBlock(text=text("no_confirmed_impact"))]
            proposal = await self._get_proposal(db, user_id, session.last_proposal_id)
            if not proposal.result:
                return [TextBlock(text=text("proposal_not_confirmed"))]
            return result_from_proposal_result(proposal.result)

        scholarship_ids: list[str] = []
        if parsed.scholarship_mentions:
            match = await resolve_scholarship(db, parsed.scholarship_mentions)
            if match.scholarship:
                scholarship_ids = [match.scholarship.id]
            else:
                if not match.options:
                    return [ClarificationBlock(text=text("no_match"))]
                return [
                    ClarificationBlock(
                        text=text("clarify_scholarship"),
                        options=[{"id": item.id, "label": item.title} for item in match.options],
                    )
                ]
        elif session.last_scholarship_id and (
            parsed.intent == Intent.EXPLAIN
            or (parsed.intent == Intent.LIST_MISSING and not parsed.scope)
        ):
            scholarship_ids, errors = await self._ids_for_action(
                db,
                ChatCheckAction(
                    kind="choose_scholarship", scholarship_id=session.last_scholarship_id
                ),
            )
            if errors:
                return errors

        if parsed.intent in (Intent.WHAT_IF, Intent.PROPOSE_CHANGE) and parsed.mode == "unclear":
            return [ClarificationBlock(text=text("clarify_mode"))]
        if parsed.intent in (Intent.WHAT_IF, Intent.PROPOSE_CHANGE):
            overrides = self._parse_changes(message, parsed.changes)
            if isinstance(overrides, ClarificationBlock):
                return [overrides]
            profile = await self._get_profile(db, user_id)
            scope = parsed.scope or ("named" if scholarship_ids else "saved")
            if scope == "named" and not scholarship_ids:
                return [ClarificationBlock(text=text("clarify_scholarship"))]
            if parsed.mode == "actual":
                try:
                    proposal = await create_proposal(
                        db,
                        user_id=user_id,
                        overrides=overrides,
                        now=self.clock(),
                        include_demo=False,
                    )
                except ProfileChangeError as exc:
                    message_key = (
                        exc.code
                        if exc.code in {"no_changes", "pending_proposal_exists"}
                        else "proposal_error"
                    )
                    return [NoticeBlock(code=exc.code, text=text(message_key))]
                session.last_proposal_id = proposal.proposal_id
                drift = self._impact_drift(session, proposal.impact)
                self._remember_impact_versions(session, proposal.impact)
                blocks: list[ChatBlock] = [
                    NoticeBlock(code="version_updated", text=text("updated")) for _ in drift
                ]
                blocks.append(proposal_block(proposal))
                return blocks
            result = await what_if(
                db,
                user_id=user_id,
                profile=profile,
                request=EligibilityWhatIfRequest(
                    scope=scope,
                    scholarship_ids=scholarship_ids if scope == "named" else [],
                    overrides=overrides,
                ),
                now=self.clock(),
                include_demo=False,
            )
            drift = self._impact_drift(session, result)
            self._remember_impact_versions(session, result)
            if overrides.model_fields_set == {"cgpa"} and overrides.cgpa is not None:
                session.previous_cgpa_scope = (
                    scope,
                    scholarship_ids[0] if scope == "named" else None,
                )
            blocks: list[ChatBlock] = [
                NoticeBlock(code="version_updated", text=text("updated")) for _ in drift
            ]
            blocks.append(whatif_block(result))
            return blocks

        if parsed.intent in (Intent.CHECK_ELIGIBILITY, Intent.EXPLAIN, Intent.LIST_MISSING):
            if parsed.scope == "named" and not scholarship_ids:
                return [ClarificationBlock(text=text("clarify_scholarship"))]
            if scholarship_ids:
                profile = await self._get_profile(db, user_id)
                result = await evaluate_scholarship(
                    db, user_id=user_id, profile=profile, scholarship_id=scholarship_ids[0]
                )
                if result is None:
                    return [ClarificationBlock(text=text("clarify_scholarship"))]
                drift = detect_version_drift(session.versions, [result])
                blocks = [NoticeBlock(code="version_updated", text=text("updated")) for _ in drift]
                if parsed.intent == Intent.LIST_MISSING:
                    blocks.append(TextBlock(text=missing_data_text(result)))
                blocks.append(
                    evaluation_card(
                        result, now=self.clock(), explain=parsed.intent == Intent.EXPLAIN
                    )
                )
                session.last_check_scope = "named"
                session.last_scholarship_id = result.scholarship_id
                self._update_versions(session, [result])
                return blocks
            return await self._evaluate_saved(
                db,
                user_id,
                session,
                list_missing=parsed.intent == Intent.LIST_MISSING,
                scope=parsed.scope or "saved",
            )
        return [TextBlock(text=text("help"))]

    def _parse_changes(
        self, message: str, changes: list[SlotChange]
    ) -> SimulationOverrides | ClarificationBlock:
        if not changes:
            return ClarificationBlock(text=text("clarify_change"))
        raws = [change.raw_value for change in changes if change.raw_value]
        if not numbers_are_grounded(message, raws):
            return ClarificationBlock(text=text("clarify_change"))
        values: dict[str, Any] = {}
        for change in changes:
            attribute = change.attribute
            explicit_unknown_answer = has_explicit_unknown_answer(message, attribute)
            if (
                attribute == "household_income"
                and income_is_ambiguous(message)
                and not (change.unknown and explicit_unknown_answer)
            ):
                return ClarificationBlock(text=text("clarify_income_unknown"))
            if change.unknown:
                if not explicit_unknown_answer:
                    return ClarificationBlock(text=text("clarify_change"))
                values[attribute] = None
                continue
            raw = change.raw_value
            if not raw:
                return ClarificationBlock(text=text("clarify_change"))
            if attribute == "household_income":
                if not income_has_monthly_period(message):
                    return ClarificationBlock(text=text("clarify_income_period"))
                parsed = parse_amount(raw)
                if parsed is None:
                    return ClarificationBlock(text=text("clarify_change"))
                values[attribute] = float(parsed)
            elif attribute == "cgpa":
                parsed = parse_cgpa(raw)
                if parsed is None:
                    return ClarificationBlock(text=text("clarify_change"))
                values[attribute] = float(parsed)
            elif attribute == "study_level":
                level = normalize_study_level(raw)
                if level is None:
                    return ClarificationBlock(text=text("clarify_change"))
                values[attribute] = level
            else:
                if normalize_grounding_text(raw) not in normalize_grounding_text(message):
                    return ClarificationBlock(text=text("clarify_change"))
                values[attribute] = raw.strip()
        try:
            return SimulationOverrides.model_validate(values)
        except Exception:
            return ClarificationBlock(text=text("clarify_change"))

    async def _ids_for_action(
        self, db: AsyncSession, action: ChatAction
    ) -> tuple[list[str], list[ChatBlock]]:
        if not action.scholarship_id:
            return [], []
        row = await db.scalar(
            select(Scholarship).where(
                Scholarship.id == action.scholarship_id,
                *published_scholarship_filter(include_demo=False),
            )
        )
        if row is None:
            return [], [ClarificationBlock(text=text("clarify_scholarship"))]
        return [row.id], []

    async def _evaluate_saved(
        self,
        db: AsyncSession,
        user_id: str,
        session: ChatSession,
        *,
        list_missing: bool = False,
        scope: str = "saved",
    ) -> list[ChatBlock]:
        profile = await self._get_profile(db, user_id)
        batch = await evaluate_many(
            db, user_id, profile, scope, now=self.clock(), include_demo=False
        )
        drift = detect_version_drift(session.versions, batch.items)
        blocks: list[ChatBlock] = [
            NoticeBlock(code="version_updated", text=text("updated")) for _ in drift
        ]
        if list_missing:
            for item in batch.items:
                blocks.append(
                    TextBlock(text=f"{item.scholarship_title}: {missing_data_text(item)}")
                )
        blocks.extend(evaluation_blocks(batch, now=self.clock()))
        session.last_check_scope = scope
        session.last_scholarship_id = None
        self._update_versions(session, batch.items)
        return blocks

    async def _get_profile(self, db: AsyncSession, user_id: str) -> ProfileView:
        profile = await get_profile_view(db, user_id)
        if profile is None:
            raise ChatInputError(text("profile_not_found"))
        return profile

    async def _get_proposal(
        self, db: AsyncSession, user_id: str, proposal_id: str
    ) -> ProfileChangeProposalRead:
        try:
            return await get_proposal(
                db, user_id=user_id, proposal_id=proposal_id, now=self.clock()
            )
        except ProfileChangeError as exc:
            raise ChatInputError(text("proposal_not_found")) from exc

    @staticmethod
    def _update_versions(session: ChatSession, results: list[EligibilityEvaluationResult]) -> None:
        for result in results:
            session.versions[result.scholarship_id] = result.version_id
        while len(session.versions) > 100:
            session.versions.pop(next(iter(session.versions)))

    @classmethod
    def _remember_impact_versions(
        cls, session: ChatSession, result: EligibilityWhatIfResponse
    ) -> None:
        session.last_check_scope = None
        session.last_scholarship_id = None
        session.previous_cgpa_scope = None
        cls._update_versions(session, [item.after for item in result.items])
        for item in result.unchanged:
            session.versions[item.scholarship_id] = item.version_id
        while len(session.versions) > 100:
            session.versions.pop(next(iter(session.versions)))

    @staticmethod
    def _impact_drift(session: ChatSession, result: EligibilityWhatIfResponse) -> list[str]:
        changed = detect_version_drift(session.versions, [item.after for item in result.items])
        drifted_ids = {item.scholarship_id for item in changed}
        for item in result.unchanged:
            if (
                item.scholarship_id in session.versions
                and session.versions[item.scholarship_id] != item.version_id
            ):
                drifted_ids.add(item.scholarship_id)
        return sorted(drifted_ids)

    @staticmethod
    def _remember(session: ChatSession, message: str, parsed: NLUResult | None) -> None:
        session.turn_count += 1
        session.messages.append(message)
        while len(session.messages) > settings.CHAT_HISTORY_TURNS:
            session.messages.popleft()
        if parsed:
            session.last_intent = parsed.intent.value
            session.last_slots = {item.attribute: item.raw_value for item in parsed.changes}

    @staticmethod
    def _response(session: ChatSession, blocks: list[ChatBlock]) -> ChatMessageResponse:
        if not any(isinstance(block, WhatIfDiffBlock) for block in blocks):
            session.previous_cgpa_scope = None
        if session.turn_limit_reset_notice:
            blocks = [
                NoticeBlock(code="session_restarted", text=text("session_limit_reset")),
                *blocks,
            ]
            session.turn_limit_reset_notice = False
        session_reset = False
        if session.session_expired_reset:
            session_reset = True
            session.session_expired_reset = False
        return ChatMessageResponse(
            session_id=session.id,
            blocks=blocks,
            quick_replies=ChatOrchestrator._suggestions(session, blocks),
            session_reset=session_reset,
        )

    @staticmethod
    def _suggestions(session: ChatSession, blocks: list[ChatBlock]) -> list[dict[str, str]]:
        pending = session.pending_clarification or {}
        if pending.get("kind") == "mode":
            actions = ["simulate", "proposal"]
        elif pending or any(block.type == "proposal_card" for block in blocks):
            return []
        elif session.last_scholarship_id:
            actions = ["deadline", "funding", "apply"]
            if any(isinstance(block, EligibilityCardBlock) for block in blocks):
                actions.insert(0, "explain")
            else:
                actions.insert(0, "requirements")
        elif any(isinstance(block, WhatIfDiffBlock) for block in blocks):
            actions = ["check", "open"]
        elif any(isinstance(block, EligibilityCardBlock) for block in blocks):
            actions = ["explain", "what_if", "open"]
        else:
            actions = ["open", "all", "check"]
        return [
            {
                "label": text("quick_" + action),
                "action": action,
                "message": text("example_what_if" if action == "what_if" else "quick_" + action),
            }
            for action in actions
        ]


class ChatServiceUnavailable(RuntimeError):
    pass


class ChatServiceWarmingUp(ChatServiceUnavailable):
    pass
