"""
Local Embeddings Wrapper using LiteLLM.

Note: Avoid naming this file `litellm.py` inside a project where you import the
installed `litellm` package, as Python will shadow the third-party library with
this local file and cause an ImportError / AttributeError. Save or rename it
to something like `local_embeddings.py` in your workspace.

Requirements:
    pip install litellm
"""

from __future__ import annotations

import os
from typing import Any, Sequence

from litellm import aembedding, embedding, EmbeddingResponse


EMBEDDING_MODEL_ALIASES = {
    "text-embedding-qwen3-embedding-0.6b": "qwen3-embedding-0.6b",
}


class LocalEmbeddingClient:
    """Unified wrapper for generating embeddings from local model servers."""

    def __init__(
        self,
        model: str = "ollama/nomic-embed-text",
        api_base: str | None = "http://localhost:11434",
        api_key: str | None = None,
        timeout: float = 60.0,
    ) -> None:
        """
        Initialize the local embedding client.

        Common local model formats & default endpoints:
        - Ollama:
            model="ollama/nomic-embed-text", api_base="http://localhost:11434"
        - LM Studio (OpenAI-compatible):
            model="openai/text-embedding-nomic-embed-text-v1.5", api_base="http://localhost:1234/v1"
        - vLLM / LocalAI / Hugging Face TEI (OpenAI-compatible):
            model="openai/BAAI/bge-large-en-v1.5", api_base="http://localhost:8000/v1"
        """
        self.model = model
        self.api_base = api_base
        self.api_key = api_key
        self.timeout = timeout

    def embed(
        self,
        texts: str | Sequence[str],
        dimensions: int | None = None,
        **kwargs: Any,
    ) -> list[list[float]]:
        """Generate embedding vectors synchronously."""
        inputs = [texts] if isinstance(texts, str) else list(texts)

        request_kwargs: dict[str, Any] = {
            "model": self.model,
            "input": inputs,
            "api_base": self.api_base,
            "api_key": self.api_key,
            "timeout": self.timeout,
            **kwargs,
        }
        if dimensions is not None:
            request_kwargs["dimensions"] = dimensions

        response: EmbeddingResponse = embedding(**request_kwargs)
        return [item["embedding"] for item in response.data]

    async def aembed(
        self,
        texts: str | Sequence[str],
        dimensions: int | None = None,
        **kwargs: Any,
    ) -> list[list[float]]:
        """Generate embedding vectors asynchronously."""
        inputs = [texts] if isinstance(texts, str) else list(texts)

        request_kwargs: dict[str, Any] = {
            "model": self.model,
            "input": inputs,
            "api_base": self.api_base,
            "api_key": self.api_key,
            "timeout": self.timeout,
            **kwargs,
        }
        if dimensions is not None:
            request_kwargs["dimensions"] = dimensions

        response: EmbeddingResponse = await aembedding(**request_kwargs)
        return [item["embedding"] for item in response.data]


def create_local_embeddings(texts: list[str], embedding_model: str | None = None) -> list[list[float]]:
    """Generate embeddings for a list of texts using the local embedding client."""
    model_name = embedding_model or os.getenv("LITE_LLM_EMBEDDING_MODEL")
    base_url = os.getenv("LITE_LLM_BASE_URL")
    api_key = os.getenv("LITE_LLM_KEY")
    assert model_name is not None, "Set LITE_LLM_EMBEDDING_MODEL environment variable."
    assert base_url is not None, "Set LITE_LLM_BASE_URL environment variable."
    if not api_key:
        raise RuntimeError("LITE_LLM_KEY environment variable must be set")

    model_name = EMBEDDING_MODEL_ALIASES.get(model_name, model_name)
    if "/" not in model_name:
        model_name = f"openai/{model_name}"

    client = LocalEmbeddingClient(model=model_name, api_base=base_url, api_key=api_key)
    embeddings = client.embed(texts)
    return embeddings
