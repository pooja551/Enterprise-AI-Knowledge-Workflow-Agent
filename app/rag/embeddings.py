import re
from collections.abc import Sequence
from hashlib import sha256
from math import sqrt
from typing import Protocol

from openai import AsyncOpenAI

from app.config import Settings


class TextEmbedder(Protocol):
    async def embed_texts(self, texts: Sequence[str]) -> list[list[float]]: ...

    async def embed_text(self, text: str) -> list[float]: ...


class EmbeddingService:
    def __init__(self, settings: Settings, batch_size: int = 64) -> None:
        settings.validate_runtime_configuration()
        if settings.embedding_dimensions != 1536:
            raise ValueError(
                "Embedding dimension must match the 1536-dimension database column"
            )
        if batch_size <= 0:
            raise ValueError("batch_size must be greater than zero")
        self.settings = settings
        self.batch_size = batch_size
        self.client = (
            AsyncOpenAI(api_key=settings.openai_api_key)
            if settings.openai_api_key and not settings.mock_llm
            else None
        )

    async def embed_text(self, text: str) -> list[float]:
        vectors = await self.embed_texts([text])
        return vectors[0]

    async def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        if any(not text.strip() for text in texts):
            raise ValueError("Embedding input cannot contain empty text")
        if not texts:
            return []

        if self.client is None:
            vectors = [self._mock_embedding(text) for text in texts]
        else:
            vectors = []
            for offset in range(0, len(texts), self.batch_size):
                batch = list(texts[offset : offset + self.batch_size])
                response = await self.client.embeddings.create(
                    model=self.settings.embedding_model,
                    input=batch,
                    dimensions=self.settings.embedding_dimensions,
                )
                vectors.extend(
                    item.embedding
                    for item in sorted(response.data, key=lambda x: x.index)
                )

        if len(vectors) != len(texts):
            raise RuntimeError("Embedding provider returned an incomplete batch")
        for vector in vectors:
            if len(vector) != self.settings.embedding_dimensions:
                raise ValueError(
                    "Embedding provider returned a vector with an unexpected dimension"
                )
        return vectors

    def _mock_embedding(self, text: str) -> list[float]:
        values = [0.0] * self.settings.embedding_dimensions
        tokens = re.findall(r"\w+", text.lower())
        for token in tokens:
            digest = sha256(token.encode("utf-8")).digest()
            index = int.from_bytes(digest[:4], "big") % len(values)
            sign = 1.0 if digest[4] % 2 else -1.0
            values[index] += sign
        norm = sqrt(sum(value * value for value in values))
        if norm == 0:
            return values
        return [value / norm for value in values]
