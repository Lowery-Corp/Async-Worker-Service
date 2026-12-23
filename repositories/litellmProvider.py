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


class LocalEmbeddingClient:
    """Unified wrapper for generating embeddings from local model servers."""

    def __init__(
        self,
        model: str = "ollama/nomic-embed-text",
        api_base: str | None = "http://localhost:11434",
        api_key: str | None = "not-needed",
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


async def create_local_embeddings(texts: list[str]):
    """Generate embeddings for a list of texts using the local embedding client."""
    model_name = os.getenv("LITE_LLM_EMBEDDING_MODEL")
    base_url = os.getenv("LITE_LLM_BASE_URL")
    assert model_name is not None, "Set LITE_LLM_EMBEDDING_MODEL environment variable."
    assert base_url is not None, "Set LITE_LLM_BASE_URL environment variable."

    client = LocalEmbeddingClient(model=model_name, api_base=base_url)
    embeddings = client.embed(texts)
    print(f"Model: {client.model}", flush=True)
    return embeddings



# if __name__ == "__main__":
#     # Configure via environment variables or fall back to Ollama defaults
#     model_name = os.getenv("LITE_LLM_EMBEDDING_MODEL")
#     base_url = os.getenv("LITE_LLM_BASE_URL")
#     assert model_name is not None, "Set LITE_LLM_EMBEDDING_MODEL environment variable."
#     assert base_url is not None, "Set LITE_LLM_BASE_URL environment variable."

#     client = LocalEmbeddingClient(model=model_name, api_base=base_url)

#     sample_texts = [
#         "LiteLLM provides a unified interface for local and cloud models.",
#         "Local embeddings keep sensitive text data on your machine.",
#     ]

#     try:
#         vectors = client.embed(sample_texts)
#         print(f"Model: {client.model}")
#         print(f"Generated {len(vectors)} embeddings.")
#         print(f"Embedding dimension: {len(vectors[0])}")
#         print(f"First 5 values of vector 0: {vectors[0][:5]}")
#     except Exception as exc:
#         print(f"Failed to generate embeddings from {base_url}: {exc}")
#         print("Verify that your local model server (e.g., Ollama, LM Studio, vLLM) is running.")
