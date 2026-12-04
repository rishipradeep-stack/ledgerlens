"""Supabase clients. The API only ever holds the public anon key plus the caller's own JWT,
so every query runs as that user and Postgres row-level security decides what they can touch.
There is deliberately no service-role key here: one bug with it would expose every user's data."""

import os
from functools import lru_cache

from dotenv import load_dotenv
from supabase import Client, ClientOptions, create_client

load_dotenv()


def _settings() -> tuple[str, str]:
    url, key = os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_ANON_KEY")
    if not url or not key:
        raise RuntimeError("Set SUPABASE_URL and SUPABASE_ANON_KEY in api/.env (values from `npx supabase status`)")
    return url, key


@lru_cache
def auth_client() -> Client:
    """Shared client used only to verify tokens. It never stores a user session, so sharing it is safe."""
    return create_client(*_settings())


def user_client(access_token: str) -> Client:
    """A client that acts as one user. New per request: a shared client would mix up users' tokens."""
    url, key = _settings()
    return create_client(url, key, options=ClientOptions(headers={"Authorization": f"Bearer {access_token}"}))
