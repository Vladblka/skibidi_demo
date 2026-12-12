"""FastAPI-обёртка над sentence-transformers."""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException, Response

from .embedder import Embedder
from .schemas import EmbedRequest, EmbedResponse

embedder = Embedder()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    embedder.load()
    yield


app = FastAPI(
    title="Alfa Insights Embedder",
    version="0.1.0",
    lifespan=lifespan,
)


@app.get("/health")
def health(response: Response) -> dict:
    if not embedder.ready:
        response.status_code = 503
        return {"status": "loading", "model": embedder.model_name}
    return {
        "status": "ok",
        "model": embedder.model_name,
        "dim": embedder.dim,
    }


@app.post("/embed", response_model=EmbedResponse)
def embed(payload: EmbedRequest) -> EmbedResponse:
    try:
        vectors = embedder.encode(payload.texts, payload.prefix)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return EmbedResponse(
        model=embedder.model_name,
        dim=embedder.dim,
        vectors=vectors,
    )
