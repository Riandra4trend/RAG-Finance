from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

router = APIRouter(tags=["robots"])

ROBOTS_TXT = "User-agent: *\nDisallow: /\n"


@router.get("/robots.txt", response_class=PlainTextResponse, include_in_schema=False)
async def robots() -> PlainTextResponse:
    return PlainTextResponse(ROBOTS_TXT)
