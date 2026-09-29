from backend.config.settings import Settings
from backend.embeddings.base import Embedder
from backend.embeddings.gemini import GEMINI_API_URL, GeminiEmbedder
from backend.embeddings.local import FASTEMBED_PREFIXES, FastEmbedEmbedder, HashingEmbedder
from backend.embeddings.openai_compatible import OpenAICompatibleEmbedder
from backend.embeddings.rate_limit import limiter_key, shared_limiter


def create_embedder(settings: Settings) -> Embedder:
    provider = settings.embedding_provider
    if provider == "hashing":
        return HashingEmbedder(dimension=settings.embedding_dimension)
    if provider == "gemini":
        api_key = settings.embedding_api_key or settings.gemini_api_key
        key = api_key.get_secret_value() if api_key else None
        model = settings.embedding_model.removeprefix("models/")
        # One limiter per process and quota (project + model): every embedder built here
        # shares its pacing, its HTTP 429 cool-down and the daily-quota stop.
        limiter = shared_limiter(
            limiter_key("gemini", model, key),
            requests_per_minute=settings.embedding_requests_per_minute,
            tokens_per_minute=settings.embedding_tokens_per_minute,
        )
        return GeminiEmbedder(
            api_key=key,
            model=model,
            dimension=settings.embedding_dimension,
            batch_size=settings.embedding_batch_size,
            timeout_seconds=settings.embedding_timeout_seconds,
            base_url=settings.embedding_base_url or GEMINI_API_URL,
            limiter=limiter,
            max_rate_limit_wait_seconds=settings.embedding_rate_limit_max_wait_seconds,
            daily_quota_action=settings.embedding_daily_quota_action,
            query_max_wait_seconds=settings.embedding_query_max_wait_seconds,
        )
    if provider == "fastembed":
        # Prefixes left unset default to the ones the model was trained with (e5: "query: " /
        # "passage: "), not to the instruction prefix meant for API models.
        query_prefix, document_prefix = FASTEMBED_PREFIXES.get(settings.embedding_model.lower(), ("", ""))
        if "embedding_query_prefix" in settings.model_fields_set:
            query_prefix = settings.embedding_query_prefix
        if "embedding_document_prefix" in settings.model_fields_set:
            document_prefix = settings.embedding_document_prefix
        return FastEmbedEmbedder(
            model=settings.embedding_model,
            dimension=settings.embedding_dimension,
            batch_size=settings.embedding_batch_size,
            query_prefix=query_prefix,
            document_prefix=document_prefix,
            threads=settings.embedding_threads,
            cache_dir=settings.embedding_cache_dir or None,
            query_max_wait_seconds=settings.embedding_query_max_wait_seconds,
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
