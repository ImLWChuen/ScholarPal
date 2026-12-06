from app.core.config import settings

from .base import EvidenceVerifierError, JudgmentBatch, judge_prompt
from .gemini_decision import google_client


class GeminiFlashJudgeVerifier:
    provider_name = "gemini_flash"

    def __init__(self, genai_client=None, model=None):
        self.client = genai_client
        self.model = model or settings.GEMINI_MODEL

    async def verify_batch(self, *, snapshot, claims):
        if not claims:
            return {}
        try:
            async with google_client(self.client) as client:
                response = await client.models.generate_content(
                    model=self.model,
                    contents=judge_prompt(snapshot, claims),
                    config={
                        "response_mime_type": "application/json",
                        "response_schema": JudgmentBatch,
                    },
                )
            return JudgmentBatch.model_validate_json(response.text).outcomes(
                claims, self.provider_name
            )
        except EvidenceVerifierError:
            raise
        except Exception as exc:
            raise EvidenceVerifierError("Gemini Flash request or response failed") from exc
