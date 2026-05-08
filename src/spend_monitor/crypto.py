from cryptography.fernet import Fernet, InvalidToken

from .config import settings

_GENERATE_HINT = (
    'Generate one with: uv run python -c '
    '"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'
)


def _cipher() -> Fernet:
    if not settings.fernet_key:
        raise RuntimeError(f"FERNET_KEY missing in .env. {_GENERATE_HINT}")
    try:
        return Fernet(settings.fernet_key.encode())
    except (ValueError, TypeError) as e:
        raise RuntimeError(f"FERNET_KEY in .env is malformed ({e}). {_GENERATE_HINT}") from e


def encrypt(plaintext: str) -> str:
    return _cipher().encrypt(plaintext.encode()).decode()


def decrypt(ciphertext: str) -> str:
    try:
        return _cipher().decrypt(ciphertext.encode()).decode()
    except InvalidToken as e:
        raise RuntimeError(
            "Failed to decrypt access token — FERNET_KEY likely changed since the token was stored."
        ) from e
