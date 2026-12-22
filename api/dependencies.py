from fastapi import Header, HTTPException
from api.auth import AuthenticatedActor, authenticate_token

def current_actor(authorization: str | None = Header(default=None)) -> AuthenticatedActor:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Bearer authentication required")
    token = authorization[7:].strip()
    if not token:
        raise HTTPException(status_code=401, detail="Bearer authentication required")
    return authenticate_token(token)
