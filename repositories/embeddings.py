"""Route document embeddings to the provider selected at upload."""

import os

from repositories.litellmProvider import create_local_embeddings


def resolve_embedding_model(embedding_model: str | None = None) -> str:
    selected = embedding_model or os.getenv("LITE_LLM_EMBEDDING_MODEL")
    if not selected:
        raise ValueError("An embedding model is required")
    return selected


def create_embeddings(texts: list[str], embedding_model: str | None = None) -> list[list[float]]:
    selected = resolve_embedding_model(embedding_model)
    if selected.startswith("openai:"):
        from repositories.openai import create_openai_embeddings

        return create_openai_embeddings(texts, model=selected.removeprefix("openai:"))
    return create_local_embeddings(texts, embedding_model=selected)
