import json

from cryptography.fernet import Fernet, InvalidToken


class SealError(Exception):
    """Raised when a sealed token is invalid, tampered, expired, or uses the wrong key."""


def generate_key() -> str:
    """Generate a new urlsafe base64 Fernet key (store as PANORAMA_SEALING_KEY)."""
    return Fernet.generate_key().decode()


def seal(data: dict, key: str) -> str:
    """Encrypt a JSON-serializable dict into an opaque urlsafe token."""
    f = Fernet(key.encode())
    return f.encrypt(json.dumps(data).encode()).decode()


def unseal(token: str, key: str, ttl: int | None = None) -> dict:
    """Decrypt a sealed token back to its dict. Raises SealError on any failure.

    ttl (seconds), if given, rejects tokens older than ttl based on Fernet's
    embedded timestamp.
    """
    f = Fernet(key.encode())
    try:
        raw = f.decrypt(token.encode(), ttl=ttl)
    except (InvalidToken, ValueError, TypeError) as e:
        raise SealError(str(e)) from e
    return json.loads(raw)
