from backend.config.settings import Settings
from backend.embeddings.base import Embedder
from backend.embeddings.local import FastEmbedEmbedder, HashingEmbedder
from backend.embeddings.openai_compatible import OpenAICompatibleEmbedder


def create_embedder(settings: Settings) -> Embedder:
    provider = settings.embedding_provider
    if provider == "hashing":
        return HashingEmbedder(dimension=settings.embedding_dimension)
    if provider == "fastembed":
        return FastEmbedEmbedder(
            model=settings.embedding_model,
            dimension=settings.embedding_dimension,
            batch_size=settings.embedding_batch_size,
            query_prefix=settings.embedding_query_prefix,
            document_prefix=settings.embedding_document_prefix,
        )
    if provider == "openrouter":
        api_key = settings.embedding_api_key or settings.openrouter_api_key
        headers = {"X-Title": settings.openrouter_app_name}
        if settings.openrouter_site_url:
            headers["HTTP-Referer"] = settings.openrouter_site_url
        return OpenAICompatibleEmbedder(
            provider="openrouter",
            base_url=settings.embedding_base_url or settings.openrouter_base_url,
            api_key=api_key.get_secret_value() if api_key else None,
            model=settings.embedding_model,
            dimension=settings.embedding_dimension,
            batch_size=settings.embedding_batch_size,
            timeout_seconds=settings.embedding_timeout_seconds,
            send_dimensions=settings.embedding_send_dimensions,
            query_prefix=settings.embedding_query_prefix,
            document_prefix=settings.embedding_document_prefix,
            extra_headers=headers,
        )
    if not settings.embedding_base_url:
        raise ValueError("EMBEDDING_BASE_URL is required for EMBEDDING_PROVIDER=openai_compatible.")
    api_key = settings.embedding_api_key
    return OpenAICompatibleEmbedder(
        provider="openai_compatible",
        base_url=settings.embedding_base_url,
        api_key=api_key.get_secret_value() if api_key else None,
        model=settings.embedding_model,
        dimension=settings.embedding_dimension,
        batch_size=settings.embedding_batch_size,
        timeout_seconds=settings.embedding_timeout_seconds,
        send_dimensions=settings.embedding_send_dimensions,
        query_prefix=settings.embedding_query_prefix,
        document_prefix=settings.embedding_document_prefix,
    )
