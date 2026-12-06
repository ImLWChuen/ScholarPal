import httpx

from app.core.config import settings

from .base import (
    EvidenceVerifierError,
    EvidenceVerifierUnavailableError,
    JudgmentBatch,
    judge_prompt,
)


class OllamaEvidenceVerifier:
    provider_name = "ollama"

    def __init__(self, http_client: httpx.AsyncClient | None = None, base_url=None, model=None):
        self.client = http_client
        self.url = (base_url or settings.OLLAMA_BASE_URL).rstrip("/") + "/api/chat"
        self.model = model or settings.OLLAMA_MODEL

    async def verify_batch(self, *, snapshot, claims):
        if not claims:
            return {}
        payload = {
            "model": self.model,
            "stream": False,
            "options": {"temperature": 0},
            "format": JudgmentBatch.model_json_schema(),
            "messages": [{"role": "user", "content": judge_prompt(snapshot, claims)}],
        }
        kwargs = {"json": payload, "timeout": settings.EVIDENCE_VERIFIER_TIMEOUT_SECONDS}
        try:
            if self.client is None:
                async with httpx.AsyncClient() as client:
                    response = await client.post(self.url, **kwargs)
            else:
                response = await self.client.post(self.url, **kwargs)
            response.raise_for_status()
            batch = JudgmentBatch.model_validate_json(response.json()["message"]["content"])
            return batch.outcomes(claims, self.provider_name)
        except httpx.HTTPError as exc:
            raise EvidenceVerifierUnavailableError("Ollama request failed") from exc
        except (KeyError, TypeError, ValueError) as exc:
            raise EvidenceVerifierError("Invalid Ollama response") from exc
