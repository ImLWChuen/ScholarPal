from __future__ import annotations

import re

import yaml

from app.clients.chat_llm.router import ProviderRouter
from app.core.config import BACKEND_DIR, settings
from app.services.chat.parsers import parse_cgpa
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


def parse_fast(message: str) -> NLUResult | None:
    """Handle clear common turns and numeric values without calling an LLM."""
    lowered = message.casefold()
    if lowered.strip().rstrip("?!.") in {
        "help",
        "what can you do",
        "bantuan",
        "apa yang boleh dibuat",
    }:
        return NLUResult(
            intent=Intent.HELP, language="ms" if "bantuan" in lowered else "en", confidence=1
        )
    if re.search(r"\b(?:kenapa|mengapa|why)\b", lowered) and re.search(
        r"\b(?:status|result|keputusan|requirement|syarat)\b", lowered
    ):
        return NLUResult(
            intent=Intent.EXPLAIN,
            language="mixed" if "unresolved" in lowered else "ms" if "kenapa" in lowered else "en",
            confidence=0.95,
        )
    tail = re.search(r"\b(?:saya\s+)?layak\s+(?:untuk|bagi)\s+(.+?)[?.!]*$", message, re.I)
    if tail:
        return NLUResult(
            intent=Intent.CHECK_ELIGIBILITY,
            scholarship_mentions=[tail.group(1).strip()],
            scope="named",
            language="ms",
            confidence=0.95,
        )
    if any(term in lowered for term in ("what if", "suppose", "kalau", "jika")):
        cgpa_match = re.search(
            r"(?:cgpa|gpa|pngk)\D{0,20}(\d+(?:\.\d+)?(?:\s*/\s*4\.0)?)", message, re.I
        )
        if cgpa_match and parse_cgpa(cgpa_match.group(1)) is not None:
            return NLUResult(
                intent=Intent.WHAT_IF,
                mode="hypothetical",
                changes=[SlotChange(attribute="cgpa", raw_value=cgpa_match.group(1))],
                language="ms"
                if any(term in lowered for term in ("kalau", "jika", "pngk"))
                else "en",
                confidence=0.98,
            )
        income_match = re.search(r"(?:rm\s*)\d[\d,]*(?:\.\d+)?\s*k?", message, re.I)
        if income_match and any(term in lowered for term in ("income", "pendapatan")):
            return NLUResult(
                intent=Intent.WHAT_IF,
                mode="hypothetical",
                changes=[SlotChange(attribute="household_income", raw_value=income_match.group(0))],
                language="ms" if "pendapatan" in lowered else "en",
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
_ACTUAL_CUE = re.compile(
    r"\b(is now|are now|update|change my|please change|set my|tukar|ubah|kemaskini|kemas kini)\b|"
    r"\b(?:my\s+)?(?:cgpa|gpa|pngk|(?:household\s+)?income|field(?: of study)?|study level)\s+"
    r"(?:is|are)\b|"
    r"\bpendapatan(?: isi rumah)? saya\s+(?:sekarang|ialah|adalah)\b",
    re.I,
)


def apply_mode_cues(message: str, parsed: NLUResult) -> NLUResult:
    """Enforce deterministic hypothetical/actual mode rules over model output."""
    if parsed.intent not in (Intent.WHAT_IF, Intent.PROPOSE_CHANGE):
        return parsed
    if _HYPOTHETICAL_CUE.search(message):
        return parsed.model_copy(update={"intent": Intent.WHAT_IF, "mode": "hypothetical"})
    if _ACTUAL_CUE.search(message):
        return parsed.model_copy(update={"mode": "actual"})
    return parsed.model_copy(update={"mode": "unclear"})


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
    return apply_mode_cues(message, parsed)
