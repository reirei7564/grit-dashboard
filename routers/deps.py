from fastapi import Request


def current_user(request: Request) -> str:
    return getattr(request.state, "user", None) or "anonymous"


def client_ip(request: Request):
    return request.client.host if request.client else None
