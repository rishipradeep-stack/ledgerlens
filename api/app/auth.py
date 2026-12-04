import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from supabase import AuthError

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
    # Checks the signature and expiry locally against Supabase's public keys (JWKS, fetched once and cached),
    # so there is no network call per request. Projects still on the old shared-secret (HS256) keys fall back
    # to asking Supabase Auth. Trade-off: a signed-out user's token keeps working until it expires (1 hour).
    try:
        response = auth_client().auth.get_claims(creds.credentials)
    except (AuthError, ValueError) as e:  # bad format, bad signature, expired, unknown key
        raise unauthorized from e
    claims = (response or {}).get("claims") or {}
    if claims.get("role") != "authenticated" or not claims.get("sub"):  # e.g. the public anon key itself
        raise unauthorized
    is_admin = (claims.get("app_metadata") or {}).get("role") == "admin"
    return CurrentUser(id=claims["sub"], token=creds.credentials, is_admin=is_admin)


def require_admin(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.is_admin:
        raise HTTPException(403, "Admins only")
    return user


def rate_limit(max_calls: int, per_seconds: float):
    """A dependency allowing each user max_calls per sliding window, so one account can't hog the CPU.
    shortcut: counts live in this process (one Render instance, reset on deploy); use Redis/Postgres when scaling out."""
    calls: dict[str, deque[float]] = defaultdict(deque)
    lock = threading.Lock()  # sync dependencies run in a thread pool

    def check(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        now = time.monotonic()
        with lock:
            window = calls[user.id]
            while window and window[0] <= now - per_seconds:
                window.popleft()
            if len(window) >= max_calls:
                retry_after = int(window[0] + per_seconds - now) + 1
                raise HTTPException(429, "Too many requests, please wait a minute", headers={"Retry-After": str(retry_after)})
            window.append(now)
        return user

    return check


statement_limit = rate_limit(10, 60)  # shared by preview + upload: a statement takes both calls
predict_limit = rate_limit(30, 60)  # up to 100 narrations per call
ask_limit = rate_limit(10, 60)  # each question is an LLM call plus a query
