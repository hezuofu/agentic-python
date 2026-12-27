"""Local-at-rest encryption shared by credentials stored in SQLite/config."""

from __future__ import annotations

import hashlib
import hmac
import os


class SecretError(ValueError):
    """A stored secret could not be decrypted."""


def _secret() -> bytes:
    seed = os.getenv("AGENTIC_API_TOKEN") or os.getenv("AGENT_MODEL_API_KEY") or "agentic-local"
    return hashlib.sha256(seed.encode("utf-8")).digest()


def encrypt_secret(plain: str) -> bytes:
    """Lightweight local-at-rest obfuscation using a process-independent derived key."""
    data = plain.encode("utf-8")
    nonce = os.urandom(16)
    key = _secret()
    blocks = (len(data) + 31) // 32
    stream = b"".join(
        hashlib.sha256(key + nonce + index.to_bytes(4, "big")).digest() for index in range(blocks)
    )
    cipher = bytes(a ^ b for a, b in zip(data, stream, strict=False))
    mac = hmac.new(key, nonce + cipher, hashlib.sha256).digest()
    return nonce + mac + cipher


def decrypt_secret(blob: bytes) -> str:
    if len(blob) < 48:
        raise SecretError("invalid_secret")
    nonce, mac, cipher = blob[:16], blob[16:48], blob[48:]
    if not hmac.compare_digest(mac, hmac.new(_secret(), nonce + cipher, hashlib.sha256).digest()):
        raise SecretError("invalid_secret")
    key = _secret()
    blocks = (len(cipher) + 31) // 32
    stream = b"".join(
        hashlib.sha256(key + nonce + index.to_bytes(4, "big")).digest() for index in range(blocks)
    )
    try:
        return bytes(a ^ b for a, b in zip(cipher, stream, strict=False)).decode("utf-8")
    except UnicodeDecodeError:
        raise SecretError("invalid_secret") from None


__all__ = ["SecretError", "decrypt_secret", "encrypt_secret"]
