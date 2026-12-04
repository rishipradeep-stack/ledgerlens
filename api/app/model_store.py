"""Keeps categorizer.joblib in the private Supabase Storage bucket 'models', so a retrained model survives
Render redeploys (its disk is wiped on every deploy). Still no service-role key:
- upload runs as the admin who called retrain, with their own token;
- download signs in as a dedicated user whose app_metadata.role is 'model_reader' (MODEL_SYNC_EMAIL / _PASSWORD).
Storage RLS (migration *_models_bucket.sql) lets only admins write, and only admins + model_reader read, because
the model is trained on every user's corrections. Only this app's retrain writes the file, so the predictor's
"only load a file this app wrote" rule still holds. Off (no-op) when MODEL_SYNC_EMAIL is unset.
Each upload also stores an HMAC-SHA256 of the file; a download that doesn't match is refused before joblib ever
sees it, so a corrupted, half-uploaded or swapped model falls back to the model trained from code."""

import hashlib
import hmac
import logging
import os
from pathlib import Path

from storage3.exceptions import StorageApiError
from supabase import create_client

from app.database import _settings, user_client

log = logging.getLogger("ledgerlens.ml")
BUCKET, OBJECT = "models", "categorizer.joblib"
SIGNATURE = OBJECT + ".sha256"


def _enabled() -> bool:
    return bool(os.getenv("MODEL_SYNC_EMAIL"))


def _signature(blob: bytes) -> str:
    # Keyed with the model_reader password: only the API knows it (Supabase keeps a hash), so someone who can
    # write the bucket but not read Render's env can't forge it. Rotating that password invalidates the stored
    # model until the next retrain, which is safe: the API then serves the model trained from code.
    return hmac.new(os.environ["MODEL_SYNC_PASSWORD"].encode(), blob, hashlib.sha256).hexdigest()


def download_model(dest: Path) -> bool:
    """Overwrites dest with the stored model. False when off or nothing is stored yet (the caller trains its own)."""
    if not _enabled():
        return False
    # A fresh client, because signing in stores a session; the shared auth_client() must stay session-free.
    session = create_client(*_settings()).auth.sign_in_with_password(
        {"email": os.environ["MODEL_SYNC_EMAIL"], "password": os.environ["MODEL_SYNC_PASSWORD"]}
    ).session
    bucket = user_client(session.access_token).storage.from_(BUCKET)
    try:
        blob, signature = bucket.download(OBJECT), bucket.download(SIGNATURE).decode().strip()
    except StorageApiError as e:
        if str(e.status) not in ("400", "404"):  # Storage reports a missing object as 400 or 404
            raise
        log.warning("model store: no signed model stored yet, keeping the local model")
        return False
    if not hmac.compare_digest(signature, _signature(blob)):
        log.error("model store: the stored model failed its integrity check; ignoring it and keeping the local model")
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".download.tmp")
    tmp.write_bytes(blob)
    os.replace(tmp, dest)  # atomic: a request never loads a half-written file
    log.warning("model store: loaded the retrained model from Supabase Storage (%d bytes)", len(blob))
    return True


def upload_model(src: Path, admin_token: str) -> None:
    """Stores src as the current model. Storage RLS refuses any token whose app_metadata.role isn't 'admin'."""
    if not _enabled():
        return
    blob = src.read_bytes()  # sign exactly the bytes we send
    bucket = user_client(admin_token).storage.from_(BUCKET)
    bucket.upload(OBJECT, blob, {"upsert": "true", "content-type": "application/octet-stream"})
    # After the model: if this one fails, the pair mismatches and downloads fall back safely.
    bucket.upload(SIGNATURE, _signature(blob).encode(), {"upsert": "true", "content-type": "text/plain"})
    log.warning("model store: uploaded the retrained model to Supabase Storage")
