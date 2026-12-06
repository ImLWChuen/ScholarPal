from app.core.config import settings

from .base import EvidenceVerifier
from .gemini_decision import GeminiDecisionVerifier
from .gemini_flash_judge import GeminiFlashJudgeVerifier
from .jev_adapter import DeterministicOnlyVerifier, JevEvidenceVerifier
from .local_nli import LocalNLIVerifier
from .ollama_verifier import OllamaEvidenceVerifier

_PROVIDERS = {
    cls.provider_name: cls
    for cls in (
        GeminiDecisionVerifier,
        GeminiFlashJudgeVerifier,
        OllamaEvidenceVerifier,
        LocalNLIVerifier,
        JevEvidenceVerifier,
        DeterministicOnlyVerifier,
    )
}


def create_evidence_verifier(provider: str | None = None, **kwargs) -> EvidenceVerifier:
    name = settings.EVIDENCE_VERIFIER_PROVIDER if provider is None else provider
    if name not in _PROVIDERS:
        raise ValueError(f"Unknown evidence provider: {name}")
    return _PROVIDERS[name](**kwargs)
