from fastapi import APIRouter

from backend.api.routes import (
    admin,
    auth,
    chat,
    config,
    conversations,
    documents,
    health,
    ingestion,
    llm_settings,
    resources,
    robots,
    search,
)

# Probes and robots.txt (the API host is never indexed) stay at the root (``/health``) for load
# balancers and crawlers; everything else lives under the API prefix (``/api`` by default).
root_router = APIRouter()
root_router.include_router(health.router)
root_router.include_router(robots.router)

api_router = APIRouter()
for module in (health, config, auth, chat, conversations, resources, search, ingestion, documents, admin, llm_settings):
    api_router.include_router(module.router)
