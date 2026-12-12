"""Схемы запросов и ответов embedder-сервиса."""
from pydantic import BaseModel, Field


class EmbedRequest(BaseModel):
    texts: list[str] = Field(min_length=1, max_length=128)
    prefix: str = "paraphrase: "


class EmbedResponse(BaseModel):
    model: str
    dim: int
    vectors: list[list[float]]
