import os
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request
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
    allowed = {e.strip().lower() for e in os.getenv("ALLOWED_EMAILS", "").split(",") if e.strip()}
    if allowed and (claims.get("email") or "").strip().lower() not in allowed:
        raise HTTPException(403, "Access restricted to authorized accounts")
    is_admin = (claims.get("app_metadata") or {}).get("role") == "admin"
    return CurrentUser(id=claims["sub"], token=creds.credentials, is_admin=is_admin)


def require_admin(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.is_admin:
        raise HTTPException(403, "Admins only")
    return user


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        # the last entry is the one our proxy appended; earlier ones are whatever the client sent
        return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


def rate_limit(max_calls: int, per_seconds: float, ip_max_calls: int | None = None):
    """Sliding-window rate limiter keyed by both user_id and client IP."""
    calls: dict[str, deque[float]] = defaultdict(deque)
    lock = threading.Lock()  # sync dependencies run in a thread pool
    ip_cap = ip_max_calls if ip_max_calls is not None else max_calls * 5

    def _hit(key: str, cap: int, now: float) -> None:
        window = calls[key]
        while window and window[0] <= now - per_seconds:
            window.popleft()
        if len(window) >= cap:
            retry_after = int(window[0] + per_seconds - now) + 1
            raise HTTPException(429, "Too many requests, please wait a minute", headers={"Retry-After": str(retry_after)})
        window.append(now)
        if len(calls) > 10_000:  # rotating users or addresses must not grow memory for ever
            for stale in [k for k, w in calls.items() if not w or w[-1] <= now - per_seconds]:
                del calls[stale]

    def check(user: CurrentUser = Depends(get_current_user), ip: str = Depends(_client_ip)) -> CurrentUser:
        now = time.monotonic()
        with lock:
            _hit(f"user:{user.id}", max_calls, now)
            if isinstance(ip, str) and ip:
                _hit(f"ip:{ip}", ip_cap, now)
        return user

    return check


statement_limit = rate_limit(10, 60)  # shared by preview + upload: a statement takes both calls
predict_limit = rate_limit(30, 60)  # up to 100 narrations per call
ask_limit = rate_limit(10, 60)  # each question reads all of the user's rows
