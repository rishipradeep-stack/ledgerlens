"""Supabase clients. The API only ever holds the public anon key plus the caller's own JWT,
so every query runs as that user and Postgres row-level security decides what they can touch.
There is deliberately no service-role key here: one bug with it would expose every user's data.

High concurrency: PostgREST requests share a pooled httpx client (keepalive + connection caps),
and direct Postgres drivers should point DATABASE_URL at Supavisor's transaction pooler (port 6543).
"""

import os
from functools import lru_cache
from urllib.parse import urlparse, urlunparse

import httpx
from dotenv import load_dotenv
from supabase import Client, ClientOptions, create_client

load_dotenv()


def _settings() -> tuple[str, str]:
    url, key = os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_ANON_KEY")
    if not url or not key:
        raise RuntimeError("Set SUPABASE_URL and SUPABASE_ANON_KEY in api/.env (values from `npx supabase status`)")
    return url, key


@lru_cache
def _http_client() -> httpx.Client:
    limits = httpx.Limits(max_connections=100, max_keepalive_connections=20, keepalive_expiry=30.0)
    return httpx.Client(limits=limits, timeout=httpx.Timeout(15.0, connect=5.0))


def pooler_db_url(raw_url: str | None = None) -> str:
    """Rewrites a direct Postgres URL (port 5432) to Supavisor transaction mode (port 6543)."""
    url = (raw_url or os.getenv("DATABASE_URL", "")).strip()
    if not url:
        return ""
    parsed = urlparse(url)
    if parsed.port == 5432 and parsed.hostname:
        host = parsed.hostname
        userinfo = f"{parsed.username}:{parsed.password}@" if parsed.username and parsed.password else (f"{parsed.username}@" if parsed.username else "")
        netloc = f"{userinfo}{host}:6543"
        query = f"{parsed.query}&pgbouncer=true" if parsed.query else "pgbouncer=true"
        return urlunparse(parsed._replace(netloc=netloc, query=query))
    return url


@lru_cache
def auth_client() -> Client:
    """Shared client used only to verify tokens. It never stores a user session, so sharing it is safe."""
    url, key = _settings()
    return create_client(url, key, options=ClientOptions(httpx_client=_http_client()))


def user_client(access_token: str) -> Client:
    """A client that acts as one user. New per request: a shared client would mix up users' tokens."""
    url, key = _settings()
    return create_client(
        url,
        key,
        options=ClientOptions(
            headers={"Authorization": f"Bearer {access_token}"},
            httpx_client=_http_client(),
        ),
    )
