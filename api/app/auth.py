from dataclasses import dataclass

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from supabase import AuthApiError

from app.database import auth_client

# auto_error=False so we answer 401 (not FastAPI's default 403) when the header is missing.
bearer = HTTPBearer(auto_error=False, description="Supabase access token. Locally: `python scripts/dev_token.py`")


@dataclass(frozen=True)
class CurrentUser:
    id: str
    token: str  # kept so database calls run as this user (row-level security)
    is_admin: bool = False  # app_metadata.role == "admin"; only settable with the service key, never by the user


def get_current_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> CurrentUser:
    unauthorized = HTTPException(401, "Invalid or missing access token", headers={"WWW-Authenticate": "Bearer"})
    if creds is None:
        raise unauthorized
    # Asks Supabase Auth, so logged-out or deleted users are rejected at once.
    # shortcut: one network call per request; verify the JWT locally (JWKS) if latency matters.
    try:
        user = auth_client().auth.get_user(creds.credentials).user
    except AuthApiError:
        raise unauthorized
    if user is None:
        raise unauthorized
    return CurrentUser(id=user.id, token=creds.credentials, is_admin=(user.app_metadata or {}).get("role") == "admin")


def require_admin(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.is_admin:
        raise HTTPException(403, "Admins only")
    return user
