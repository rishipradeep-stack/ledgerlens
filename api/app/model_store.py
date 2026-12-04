"""Keeps categorizer.joblib in the private Supabase Storage bucket 'models', so a retrained model survives
Render redeploys (its disk is wiped on every deploy). Still no service-role key:
- upload runs as the admin who called retrain, with their own token;
- download signs in as a dedicated user whose app_metadata.role is 'model_reader' (MODEL_SYNC_EMAIL / _PASSWORD).
Storage RLS (migration *_models_bucket.sql) lets only admins write, and only admins + model_reader read, because
the model is trained on every user's corrections. Only this app's retrain writes the file, so the predictor's
"only load a file this app wrote" rule still holds. Off (no-op) when MODEL_SYNC_EMAIL is unset."""

import logging
import os
from pathlib import Path

from storage3.exceptions import StorageApiError
from supabase import create_client

from app.database import _settings, user_client

log = logging.getLogger("ledgerlens.ml")
BUCKET, OBJECT = "models", "categorizer.joblib"


def _enabled() -> bool:
    return bool(os.getenv("MODEL_SYNC_EMAIL"))


def download_model(dest: Path) -> bool:
    """Overwrites dest with the stored model. False when off or nothing is stored yet (the caller trains its own)."""
    if not _enabled():
        return False
    # A fresh client, because signing in stores a session; the shared auth_client() must stay session-free.
    session = create_client(*_settings()).auth.sign_in_with_password(
        {"email": os.environ["MODEL_SYNC_EMAIL"], "password": os.environ["MODEL_SYNC_PASSWORD"]}
    ).session
    try:
        blob = user_client(session.access_token).storage.from_(BUCKET).download(OBJECT)
    except StorageApiError as e:
        if str(e.status) not in ("400", "404"):  # Storage reports a missing object as 400 or 404
            raise
        log.warning("model store: nothing stored yet, keeping the local model")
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
    user_client(admin_token).storage.from_(BUCKET).upload(
        OBJECT, src, {"upsert": "true", "content-type": "application/octet-stream"}
    )
    log.warning("model store: uploaded the retrained model to Supabase Storage")
