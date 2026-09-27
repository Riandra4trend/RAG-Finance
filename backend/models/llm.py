from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ChatRole = Literal["system", "user", "assistant", "tool"]


class ChatMessage(BaseModel):
    role: ChatRole
    content: str

    model_config = ConfigDict(from_attributes=True)


class LlmUsage(BaseModel):
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    cost: float | None = None

    model_config = ConfigDict(from_attributes=True)


class LlmResponse(BaseModel):
    content: str
    model: str
    finish_reason: str | None = None
    usage: LlmUsage | None = None

    model_config = ConfigDict(from_attributes=True)


class LlmStreamChunk(BaseModel):
    content: str = ""
    model: str | None = None
    finish_reason: str | None = None
    usage: LlmUsage | None = None
    is_done: bool = False
    raw: dict | None = Field(default=None, exclude=True)

    model_config = ConfigDict(from_attributes=True)
