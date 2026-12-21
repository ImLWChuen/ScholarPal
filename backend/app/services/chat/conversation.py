"""Read-only conversation helpers. Facts come from the published catalogue."""

from __future__ import annotations

import re
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.scholarship_discovery.schemas import ScholarshipRead
from app.domain.shared_enums import ApplicationStatus, FreshnessStatus
from app.services.chat.nlu import application_help_target
from app.services.chat.renderer import text
from app.services.chat.resolver import mentioned_names, resolve_scholarship, standalone_name
from app.services.chat.schemas import ChatBlock, ClarificationBlock, TextBlock
from app.services.chat.state import ChatSession
from app.services.deadline_status import now_myt
from app.services.scholarship_catalogue import get_published_catalogue_item


def small_talk(message: str) -> str | None:
    query = " ".join(message.casefold().split()).strip(" ?!.,")
    if re.fullmatch(r"(?:hi+|hey|hello|good morning|good evening)(?: there| scholarpal)?", query):
        return text("greeting")
    if query in {"hai", "salam", "assalamualaikum", "selamat pagi", "selamat petang"}:
        return text("greeting_ms")
    if query in {"thanks", "thank you", "thanks a lot", "thank you so much", "tq"}:
        return text("thanks")
    if query in {"terima kasih", "terima kasih banyak"}:
        return text("thanks_ms")
    return None


def uses_malay(message: str) -> bool:
    return bool(
        re.search(
            r"\b(?:ada|apa|apakah|biasiswa|boleh|masih|saya|bantu|tolong|mohon|memohon|ini|nak|"
            r"bila|tarikh|tutup|elaun|yuran|berapa|syarat|kenapa|jelaskan|layak|macam|yang)\b",
            message,
            re.I,
        )
    )


_REFERENCE_WORDS = set(
    "when what s is the does it this that one its for a still open close closing date deadline "
    "cover coverage benefits tuition allowance about tell me more how much monthly bond "
    "scholarship please bila tarikh akhir tutup dia ini tu ni apa berapa elaun yuran biasiswa "
    "am i too late can you share with me application masa adakah masih dibuka".split()
)


def _topic(message: str) -> str | None:
    if re.search(
        r"\b(?:if|suppose|kalau|jika|update|change|set|tukar|submit|hantar|"
        r"chance|win|guarantee|peluang|eligible|layak|qualify|cgpa|income)\b",
        message,
    ):
        return None
    if re.search(
        r"\b(?:deadline|closing date|when .{0,40}close|still open|too late|"
        r"tarikh akhir|tutup|masih dibuka|masih buka)\b",
        message,
    ):
        return "deadline"
    if re.search(
        r"\b(?:cover(?:age|s)?|benefits?|allowance|tuition|airfare|bond|fees|funding|"
        r"elaun|yuran|tanggung|ditanggung|ikatan|faedah)\b",
        message,
    ):
        return "coverage"
    if re.match(r"(?:tell me (?:more )?about|what is|what's|ceritakan tentang) ", message):
        if mentioned_names(message) or message.endswith((" it", " this one", " biasiswa ini")):
            return "overview"
    return None


def _answer(item: ScholarshipRead, topic: str, suffix: str) -> str:
    closed = item.application_status == ApplicationStatus.CLOSED
    if topic == "application" and closed:
        return text("apply_closed" + suffix, title=item.title)
    parts = [item.title]
    if topic == "coverage":
        data = item.coverage_details if item.approved_version_id else None
        if data:
            for field in ("tuition", "monthly_allowance", "bond_years", "duration"):
                value = data.get(field)
                if type(value) not in (int, float, str) or value == "":
                    continue
                if field == "monthly_allowance":
                    value = f"{data.get('currency') or ''} {value}".strip()
                parts.append(text("fact_" + field + suffix, value=value))
        if len(parts) == 1:
            parts.append(text("no_coverage" + suffix))
    elif topic == "overview":
        parts.append(item.description or text("provider" + suffix, provider=item.provider))
    if closed:
        parts.append(text("intake_closed" + suffix))
    if item.deadline:
        date = now_myt(item.deadline).strftime("%d %b %Y, %H:%M MYT")
        parts.append(text("intake_date" + suffix, date=date))
    elif not closed:
        rolling = item.application_status == ApplicationStatus.ROLLING
        parts.append(text(("rolling" if rolling else "no_date") + suffix))
    if item.freshness_status != FreshnessStatus.VERIFIED:
        parts.append(text("check_portal" + suffix))
    elif topic == "application" and item.application_status in (
        ApplicationStatus.OPEN,
        ApplicationStatus.ROLLING,
    ):
        return text("apply_steps" + suffix, title=item.title)
    elif topic == "application" or item.application_status == ApplicationStatus.UPCOMING:
        parts.append(text("check_portal" + suffix))
    return "\n".join(parts)


async def programme_reply(
    db: AsyncSession,
    session: ChatSession,
    message: str,
    *,
    now: datetime,
    ttl: int,
) -> list[ChatBlock] | None:
    """Resolve one programme from this question or the most recent explicit selection."""
    query = " ".join(message.casefold().split()).strip(" ?!.")
    pending = session.pending_clarification or {}
    suffix = "_ms" if uses_malay(query) else ""
    requested = application_help_target(query)
    topic = "application" if requested is not None else _topic(query)
    target = None
    name = None
    if topic:
        names = mentioned_names(requested if requested is not None else query)
        if len(names) > 1 and names[0] == "yayasan":
            names = names[1:]
        if len(names) == 1:
            name = names[0]
        elif not names and not requested and not pending:
            # Never attach an unknown programme name to an earlier result.
            reference = set(re.findall(r"\w+", query)) <= _REFERENCE_WORDS
            if requested == "" or reference:
                target = session.last_scholarship_id
    elif pending.get("kind") == "programme" and pending["expires_at"] >= now.timestamp():
        topic = pending["topic"]
        suffix = pending["suffix"]
        target = next(
            (opt["id"] for opt in pending["offered_options"] if opt["label"].casefold() == query),
            None,
        )
        name = standalone_name(query)
        if not name and not target:
            return None
    else:
        return None

    options = []
    if name and not target:
        match = await resolve_scholarship(db, [name])
        target = match.scholarship.id if match.scholarship else None
        options = [{"id": row.id, "label": row.title} for row in match.options]
    item = await get_published_catalogue_item(db, target, now=now) if target else None
    if item is None:
        session.pending_clarification = {
            "kind": "programme",
            "topic": topic,
            "suffix": suffix,
            "offered_options": options,
            "expires_at": now.timestamp() + ttl,
        }
        key = "apply_which" if topic == "application" else "which_programme"
        return [ClarificationBlock(text=text(key + suffix), options=options)]
    session.pending_clarification = None
    session.last_scholarship_id = item.id
    session.last_check_scope = "named"
    return [TextBlock(text=_answer(item, topic, suffix))]
