"""Application-level column encryption helper (AES-256-GCM via cryptography, keyed from FIELD_ENCRYPTION_KEY).

When FIELD_ENCRYPTION_KEY is unset, helpers act as a transparent pass-through for local development.
"""

import base64
import hashlib
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PREFIX = "enc:v1:"


def _key() -> bytes | None:
    raw = os.getenv("FIELD_ENCRYPTION_KEY", "").strip()
    if not raw:
        return None
    # Derive a fixed 256-bit AES key from whatever secret string was provisioned.
    return hashlib.sha256(raw.encode("utf-8")).digest()


def encrypt_field(plaintext: str | None) -> str | None:
    """Encrypts a sensitive string with AES-256-GCM and a random 96-bit nonce."""
    if plaintext is None or plaintext.startswith(PREFIX):
        return plaintext
    key = _key()
    if key is None:
        return plaintext
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), None)
    return PREFIX + base64.urlsafe_b64encode(nonce + ct).decode("ascii")


def decrypt_field(value: str | None) -> str | None:
    """Decrypts an application-encrypted field, or returns plain values unchanged."""
    if value is None or not value.startswith(PREFIX):
        return value
    key = _key()
    if key is None:
        return value
    raw = base64.urlsafe_b64decode(value[len(PREFIX):])
    nonce, ct = raw[:12], raw[12:]
    return AESGCM(key).decrypt(nonce, ct, None).decode("utf-8")
