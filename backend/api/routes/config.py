from fastapi import APIRouter, Depends

from backend.api.dependencies import get_container
from backend.core.container import Container
from backend.domains import DOMAINS
from backend.schemas.api import AppConfig, DomainInfo

router = APIRouter(tags=["config"])


@router.get("/config", response_model=AppConfig)
async def app_config(container: Container = Depends(get_container)) -> AppConfig:
    settings = container.settings
    options = await container.llm.model_options()
    return AppConfig(
        app_name=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
        auth_enabled=settings.auth_enabled,
        domains=[
            DomainInfo(
                key=domain.key,
                label=domain.label,
                short_label=domain.short_label,
                description=domain.description,
                suggested_questions=list(domain.suggested_questions),
            )
            for domain in DOMAINS.values()
        ],
        models=[option.id for option in options],
        model_options=options,
        default_model=await container.llm.default_model(),
        llm_configured=bool(options),
        general_knowledge_fallback=settings.general_knowledge_fallback,
        embedding_model=container.embedder.model_key,
        reranker=container.reranker.name,
        ocr_available=container.ocr_available,
        max_upload_mb=settings.max_upload_mb,
        allowed_upload_extensions=settings.allowed_upload_extensions,
    )
