from __future__ import annotations

import re

import yaml

from app.clients.chat_llm.router import ProviderRouter
from app.core.config import BACKEND_DIR, settings
from app.services.chat.parsers import (
    has_explicit_unknown_answer,
    normalize_grounding_text,
    parse_cgpa,
)
from app.services.chat.schemas import Intent, NLUResult, SlotChange

KNOWLEDGE_DIR = BACKEND_DIR / "app" / "knowledge"


def build_nlu_messages(message: str, history: list[str]) -> list[dict[str, str]]:
    prompt = (KNOWLEDGE_DIR / "nlu_prompt.md").read_text(encoding="utf-8")
    examples = yaml.safe_load((KNOWLEDGE_DIR / "nlu_examples.yaml").read_text(encoding="utf-8"))
    few_shots = "\n".join(
        f"Message: {item['message']}\nClassification: {item['result']}" for item in examples
    )
    messages = [{"role": "system", "content": f"{prompt}\n\nExamples:\n{few_shots}"}]
    history_turns = settings.CHAT_HISTORY_TURNS
    messages.extend(
        {"role": "user", "content": item}
        for item in (history[-history_turns:] if history_turns else [])
    )
    messages.append(
        {"role": "user", "content": f"<student_message>\n{message}\n</student_message>"}
    )
    return messages


_SCHOLARSHIP_WORDS = {"scholarship", "scholarships", "biasiswa"}
_AVAILABILITY_WORDS = set(
    "availability available open active current left dibuka buka terbuka ada lagi tersedia".split()
)
_DISCOVERY_WORDS = (
    _SCHOLARSHIP_WORDS
    | _AVAILABILITY_WORDS
    | set(
        "may i ask can could you please show me list find are is there do have what which "
        "still got any the all that currently now today right for applications check see or "
        "view get some tell about where to ah boleh tolong masih senaraikan apa yang "
        "sekarang tak ke saya nak tengok semak mana kah apakah ni".split()
    )
)


def asks_for_open_scholarships(message: str) -> bool:
    """Accept mixed-language word order, leaving named or personal checks to the NLU."""
    words = set(re.findall(r"\w+", message.casefold()))
    return (
        words <= _DISCOVERY_WORDS
        and bool(words & _SCHOLARSHIP_WORDS)
        and bool(words & _AVAILABILITY_WORDS)
    )


def application_help_target(message: str) -> str | None:
    """Return a programme name, an empty contextual reference, or None for another intent."""
    query = " ".join(message.casefold().split()).strip(" ?!.")
    if re.search(r"\b(if|suppose|kalau|jika|profile|profil|cgpa|pngk|income|pendapatan)\b", query):
        return None
    match = re.fullmatch(
        r"(?:(?:can|could|you|please|help|me|i|how|do|to|want|boleh|bantu|"
        r"tolong|saya|nak|macam|mana|cara|bagaimana|untuk) )+"
        r"(?:apply|mohon|memohon)(?: for)?(?: (.+))?",
        query,
    )
    if not match:
        return None
    return " ".join(
        word
        for word in (match[1] or "").split()
        if word
        not in {
            "this",
            "that",
            "the",
            "a",
            "an",
            "scholarship",
            "biasiswa",
            "ini",
            "ni",
            "itu",
            "tu",
            "please",
        }
    )


def parse_fast(message: str) -> NLUResult | None:
    """Handle clear common turns and numeric values without calling an LLM."""
    lowered = message.casefold()
    normalized = re.sub(r"\s+", " ", lowered).strip().rstrip("?!.。！？")
    has_hypothetical_cue = bool(_HYPOTHETICAL_CUE.search(message)) or any(
        cue in lowered for cue in _CJK_HYPOTHETICAL_CUES
    )
    if normalized in {
        "help",
        "what can you do",
        "what can you do ah",
        "bantuan",
        "apa yang boleh dibuat",
        "apa yang boleh awak lakukan",
        "\u4f60\u80fd\u505a\u4ec0\u4e48",
    }:
        return NLUResult(
            intent=Intent.HELP,
            language=(
                "other"
                if "\u4f60\u80fd\u505a\u4ec0\u4e48" in normalized
                else "ms"
                if "bantuan" in lowered or "apa" in normalized
                else "en"
            ),
            confidence=1,
        )
    if normalized in {
        "why",
        "how come",
        "kenapa",
        "mengapa",
        "why is that",
        "why was that",
        "what does that mean",
    } or re.fullmatch(
        r"(?:(?:can|could|would|you|please|help|me|boleh|tolong) )*"
        r"(?:explain|jelaskan|terangkan)"
        r"(?: (?:it|them|that|this|these|those|the results|semua|itu))?"
        r"(?: (?:to me|please))?",
        normalized,
    ):
        return NLUResult(intent=Intent.EXPLAIN, language="en", confidence=0.96)
    if normalized in {
        "what am i missing",
        "what's missing",
        "what else do i need",
        "what information is missing",
        "apa yang kurang",
    }:
        return NLUResult(intent=Intent.LIST_MISSING, confidence=1)
    if re.fullmatch(
        r"(?:(?:please|can you|help me|tolong|boleh) )*"
        r"(?:(?:check|semak) (?:my )?(?:(?:eligibility|kelayakan) (?:for |untuk )?)?"
        r"(?:all|semua)(?: (?:scholarships?|biasiswa))?|"
        r"(?:all|semua) (?:scholarships?|biasiswa) (?:eligibility|kelayakan)(?: check)?|"
        r"(?:am i eligible|do i qualify) for all scholarships?)",
        normalized,
    ):
        return NLUResult(intent=Intent.CHECK_ELIGIBILITY, scope="all", confidence=0.99)
    if re.fullmatch(
        r"(?:what changed after (?:i )?(?:updated|changed|saved) my profile|"
        r"what changed since (?:i )?(?:updated|changed|saved) my profile)",
        normalized,
    ):
        return NLUResult(intent=Intent.SHOW_IMPACT, language="en", confidence=0.98)
    if re.fullmatch(
        r"apa yang berubah selepas (?:saya )?(?:kemas kini|mengemas kini|ubah|mengubah) profil",
        normalized,
    ):
        return NLUResult(intent=Intent.SHOW_IMPACT, language="ms", confidence=0.98)
    mixed_eligibility = re.search(r"\b(?:am i |i )?eligible tak (?:for|untuk) (.+)$", normalized)
    if mixed_eligibility and not has_hypothetical_cue:
        return NLUResult(
            intent=Intent.CHECK_ELIGIBILITY,
            scholarship_mentions=[mixed_eligibility.group(1).strip()],
            scope="named",
            language="mixed",
            confidence=0.97,
        )
    malay_eligibility = re.search(r"\blayak tak (?:saya )?(?:untuk|bagi) (.+)$", normalized)
    if malay_eligibility and not has_hypothetical_cue:
        return NLUResult(
            intent=Intent.CHECK_ELIGIBILITY,
            scholarship_mentions=[malay_eligibility.group(1).strip()],
            scope="named",
            language="ms",
            confidence=0.97,
        )
    if re.search(
        r"\b(?:which|list|show)\b.{0,60}\b(?:all|published|available)\b.{0,30}"
        r"\bscholarships?\b",
        lowered,
    ) and re.search(r"\b(?:qualify|eligible|layak)\b", lowered):
        return NLUResult(intent=Intent.CHECK_ELIGIBILITY, scope="all", confidence=0.97)
    if re.search(r"\b(?:my\s+)?saved\s+scholarships?\b", lowered) and re.search(
        r"\b(?:eligib|qualify|check|semak|layak)\b", lowered
    ):
        return NLUResult(
            intent=Intent.CHECK_ELIGIBILITY,
            scope="saved",
            language="ms" if re.search(r"\b(?:semak|layak)\b", lowered) else "en",
            confidence=0.97,
        )
    if re.fullmatch(
        r"(?:am i eligible|do i qualify|check (?:my )?eligibility|layak tak|semak kelayakan)",
        normalized,
    ):
        is_malay = "layak" in normalized or "semak" in normalized
        return NLUResult(
            intent=Intent.CHECK_ELIGIBILITY,
            scope="saved",
            language="ms" if is_malay else "en",
            confidence=0.97,
        )
    if re.search(
        r"\b(?:semak|check)\s+(?:kelayakan|eligibility)\s+(?:untuk|bagi|of)\s+"
        r"(?:semua|all)\s+(?:permohonan|applications?)\b.{0,30}\b(?:simpan|saved)\b",
        lowered,
    ):
        return NLUResult(
            intent=Intent.CHECK_ELIGIBILITY,
            scope="saved",
            language="ms" if "semak" in lowered else "en",
            confidence=0.97,
        )
    if re.search(
        r"\b(?:explain|jelaskan)\b.{0,50}\b(?:requirement|requirements|syarat)\b",
        lowered,
    ):
        mention = re.search(r"\b(?:for|of|about|untuk|bagi)\s+(.+?)[?.!]*$", message, re.I)
        return NLUResult(
            intent=Intent.EXPLAIN,
            scholarship_mentions=[mention.group(1).strip()] if mention else [],
            scope="named" if mention else None,
            language="ms" if "jelaskan" in lowered else "en",
            confidence=0.95,
        )
    if re.search(r"\b(?:what information|what do i still need)\b", lowered):
        mention = re.search(r"\b(?:for|untuk|bagi)\s+(.+?)[?.!]*$", message, re.I)
        return NLUResult(
            intent=Intent.LIST_MISSING,
            scholarship_mentions=[mention.group(1).strip()] if mention else [],
            scope="named" if mention else "saved",
            language="en",
            confidence=0.95,
        )
    if re.search(r"\b(?:kenapa|mengapa|why)\b", lowered) and re.search(
        r"\b(?:status|result|keputusan|requirement|syarat)\b", lowered
    ):
        mention = re.search(r"\b(?:for|about|untuk|bagi)\s+(.+?)[?.!]*$", message, re.I)
        return NLUResult(
            intent=Intent.EXPLAIN,
            scholarship_mentions=[mention.group(1).strip()] if mention else [],
            scope="named" if mention else None,
            language="mixed" if "unresolved" in lowered else "ms" if "kenapa" in lowered else "en",
            confidence=0.95,
        )
    if re.search(r"\b(?:kenapa|mengapa|why)\b", lowered) and re.search(
        r"\b(?:not eligible|did not qualify|didn't qualify|tak layak|tidak layak)\b", lowered
    ):
        mention = re.search(r"\b(?:for|untuk|bagi)\s+(.+?)[?.!]*$", message, re.I)
        return NLUResult(
            intent=Intent.EXPLAIN,
            scholarship_mentions=[mention.group(1).strip()] if mention else [],
            scope="named" if mention else None,
            language="ms"
            if re.search(r"\b(?:kenapa|mengapa|tak layak|tidak layak)\b", lowered)
            else "en",
            confidence=0.95,
        )
    hypothetical = has_hypothetical_cue
    if hypothetical:
        mention = re.search(r"\b(?:for|about|untuk|bagi)\s+(.+?)[?.!]*$", message, re.I)
        scholarship_mentions = [mention.group(1).strip()] if mention else []
        scope = "named" if mention else "saved"
        cgpa_match = re.search(
            r"(?:cgpa|gpa|pngk)\D{0,20}(\d+(?:\.\d+)?(?:\s*/\s*4\.0)?)", message, re.I
        )
        changes: list[SlotChange] = []
        if cgpa_match and parse_cgpa(cgpa_match.group(1)) is not None:
            changes.append(SlotChange(attribute="cgpa", raw_value=cgpa_match.group(1)))
        income_match = re.search(r"(?:rm\s*)\d[\d,]*(?:\.\d+)?\s*k?", message, re.I)
        if income_match and any(term in lowered for term in ("income", "pendapatan")):
            changes.append(
                SlotChange(attribute="household_income", raw_value=income_match.group(0).strip())
            )
        if changes:
            return NLUResult(
                intent=Intent.WHAT_IF,
                mode="hypothetical",
                scholarship_mentions=scholarship_mentions,
                scope=scope,
                changes=changes,
                language=(
                    "other"
                    if any(term in lowered for term in ("如果", "假如", "要是", "假设"))
                    else "ms"
                    if "pendapatan" in lowered
                    else "en"
                ),
                confidence=0.98 if cgpa_match else 0.95,
            )
        # A hypothetical question without a supported, clearly parsed override needs the NLU.
        return None
    tail = re.search(r"\b(?:saya\s+)?layak\s+(?:untuk|bagi)\s+(.+?)[?.!]*$", message, re.I)
    if tail:
        return NLUResult(
            intent=Intent.CHECK_ELIGIBILITY,
            scholarship_mentions=[tail.group(1).strip()],
            scope="named",
            language="ms",
            confidence=0.95,
        )
    if re.search(r"\b(am i eligible|check my eligibility|layak tak|semak kelayakan)\b", lowered):
        tail_pattern = (
            r"(?:eligible for|eligibility for|check my eligibility for|"
            r"layak tak(?: untuk)?|semak kelayakan(?: untuk)?)\s+(.+?)[?.!]*$"
        )
        tail = re.search(tail_pattern, message, re.I)
        if tail:
            return NLUResult(
                intent=Intent.CHECK_ELIGIBILITY,
                scholarship_mentions=[tail.group(1).strip()],
                scope="named",
                language="ms" if "layak" in lowered or "semak" in lowered else "en",
                confidence=0.95,
            )
    return None


_HYPOTHETICAL_CUE = re.compile(r"\b(if|what if|suppose|kalau|jika|sekiranya)\b", re.I)
_CJK_HYPOTHETICAL_CUES = ("如果", "假如", "要是", "假设")
_ACTUAL_CUE = re.compile(
    r"\b(?:is now|are now|currently|update|change|set|edit|save|clear|remove|"
    r"tukar|ubah|simpan|kosongkan|kemaskini|kemas kini|sekarang|kini)\b",
    re.I,
)
_CURRENT_VALUE_CUE = re.compile(r"\bcurrent\b", re.I)


def apply_mode_cues(message: str, parsed: NLUResult) -> NLUResult:
    """Enforce deterministic hypothetical/actual mode rules over model output."""
    if parsed.intent not in (Intent.WHAT_IF, Intent.PROPOSE_CHANGE):
        return parsed
    lowered = message.casefold()
    if _HYPOTHETICAL_CUE.search(message) or any(cue in lowered for cue in _CJK_HYPOTHETICAL_CUES):
        return parsed.model_copy(update={"intent": Intent.WHAT_IF, "mode": "hypothetical"})
    grounded_current_value = _CURRENT_VALUE_CUE.search(message) and any(
        change.raw_value
        and normalize_grounding_text(change.raw_value) in normalize_grounding_text(message)
        for change in parsed.changes
    )
    if _ACTUAL_CUE.search(message) or grounded_current_value:
        return parsed.model_copy(update={"intent": Intent.PROPOSE_CHANGE, "mode": "actual"})
    return parsed.model_copy(update={"mode": "unclear"})


def apply_explicit_unknown_cue(message: str, parsed: NLUResult) -> NLUResult:
    """Do not treat an omitted value as an intentional request to clear it."""
    changes = [
        change.model_copy(update={"unknown": False})
        if change.unknown and not has_explicit_unknown_answer(message, change.attribute)
        else change
        for change in parsed.changes
    ]
    if changes == parsed.changes:
        return parsed
    return parsed.model_copy(update={"changes": changes})


async def parse_message(
    message: str,
    history: list[str],
    provider_router: ProviderRouter,
) -> NLUResult:
    fast_result = parse_fast(message)
    if fast_result is not None:
        return apply_mode_cues(message, fast_result)
    parsed = await provider_router.parse(build_nlu_messages(message, history), NLUResult)
    if not isinstance(parsed, NLUResult):
        parsed = NLUResult.model_validate(parsed)
    parsed = apply_explicit_unknown_cue(message, parsed)
    return apply_mode_cues(message, parsed)
