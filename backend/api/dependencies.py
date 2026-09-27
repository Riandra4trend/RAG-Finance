from fastapi import Request

from backend.core.container import Container


def get_container(request: Request) -> Container:
    return request.app.state.container
