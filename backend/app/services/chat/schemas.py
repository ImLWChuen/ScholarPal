from __future__ import annotations

from enum import Enum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class Intent(str, Enum):
    CHECK_ELIGIBILITY = "check_eligibility"
    EXPLAIN = "explain"
    LIST_MISSING = "list_missing"
    WHAT_IF = "what_if"
    PROPOSE_CHANGE = "propose_change"
    SHOW_IMPACT = "show_impact"
    HELP = "help"
    OUT_OF_SCOPE = "out_of_scope"


class SlotChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attribute: Literal[
        "household_income", "cgpa", "intended_field", "field_of_study", "study_level"
    ]
    raw_value: str | None = None
    unknown: bool = False


class NLUResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: Intent
    mode: Literal["hypothetical", "actual", "unclear"] = "unclear"
    scholarship_mentions: list[str] = Field(default_factory=list, max_length=8)
    scope: Literal["named", "saved", "all"] | None = None
    changes: list[SlotChange] = Field(default_factory=list, max_length=5)
    language: Literal["en", "ms", "mixed", "other"] = "en"
    confidence: float = Field(ge=0, le=1)


class ChatOverrides(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cgpa: float | None = None
    household_income: float | None = None
    intended_field: str | None = None
    field_of_study: str | None = None
    study_level: str | None = None


class ChatCheckAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["check", "choose_scholarship"]
    scholarship_id: str | None = None
    scope: Literal["named", "saved", "all"] | None = None
    overrides: None = None


class ChatWhatIfAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["what_if"]
    scholarship_id: str | None = None
    scope: Literal["named", "saved", "all"] | None = None
    overrides: ChatOverrides


class ChatShowImpactAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["show_impact"]
    proposal_id: str = Field(min_length=1, max_length=64)


ChatAction = Annotated[
    ChatCheckAction | ChatWhatIfAction | ChatShowImpactAction,
    Field(discriminator="kind"),
]


class ChatMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str | None = None
    message: str = Field(min_length=1, max_length=500)
    action: ChatAction | None = None


class TextBlock(BaseModel):
    type: Literal["text"] = "text"
    text: str


class NoticeBlock(BaseModel):
    type: Literal["notice"] = "notice"
    code: str
    text: str


class ClarificationBlock(BaseModel):
    type: Literal["clarification"] = "clarification"
    text: str
    options: list[dict[str, str]] = Field(default_factory=list)


class EligibilityCardBlock(BaseModel):
    type: Literal["eligibility_card"] = "eligibility_card"
    scholarship_id: str
    scholarship_title: str
    overall_result: str
    overall_label: str
    overall_reason_code: str | None = None
    overall_reason: str | None = None
    is_simulation: bool = False
    freshness: str
    last_verified_at: str | None = None
    scholarship_status: str
    deadline: str | None = None
    deadline_passed: bool
    deadline_note: str | None = None
    requirements: list[dict[str, object]]
    disclaimer: str


class WhatIfDiffBlock(BaseModel):
    type: Literal["whatif_diff"] = "whatif_diff"
    scope: str
    items: list[dict[str, object]]
    unchanged: list[dict[str, object]]
    summary: str
    evaluated_count: int
    truncated: bool
    banner: str


class ProposalCardBlock(BaseModel):
    type: Literal["proposal_card"] = "proposal_card"
    proposal_id: str
    expires_at: str
    changes: list[dict[str, object]]
    impact: WhatIfDiffBlock | None = None
    notice: str


ChatBlock = Annotated[
    TextBlock
    | NoticeBlock
    | ClarificationBlock
    | EligibilityCardBlock
    | WhatIfDiffBlock
    | ProposalCardBlock,
    Field(discriminator="type"),
]


class ChatMessageResponse(BaseModel):
    session_id: str
    blocks: list[ChatBlock]
    quick_replies: list[dict[str, str]] = Field(default_factory=list)
    session_reset: bool = False


class ChatStatusResponse(BaseModel):
    enabled: bool
    assistant_available: bool = False
    warming_up: bool = False
    external_llm_allowed: bool = False
