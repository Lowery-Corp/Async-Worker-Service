import os

from openai import OpenAI, OpenAIError

from schemas.api_request_errors import ApiRequestError


def create_embedding(text: str) -> list[float]:
    return create_openai_embeddings([text])[0]


def create_openai_embeddings(texts: list[str], model: str = "text-embedding-3-small") -> list[list[float]]:
    if not texts:
        return []
    if model != "text-embedding-3-small":
        raise ValueError("Unsupported OpenAI embedding model")
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY must be configured for OpenAI embeddings")

    try:
        response = OpenAI(api_key=api_key).embeddings.create(
            model=model,
            input=texts,
            encoding_format="float",
        )
    except OpenAIError as exc:
        raise ApiRequestError(f"OpenAI embedding request failed: {exc}") from exc

    return [list(item.embedding) for item in response.data]
