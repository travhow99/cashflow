"""Encrypts credentials (SimpleFIN access URLs) at rest.

The key lives in its own file (default data/secret.key, mode 0600), never in the
database, so a copied DB or backup alone doesn't expose bank access.
Override with CASHFLOW_SECRET_KEY (a Fernet key) or CASHFLOW_SECRET_KEY_FILE.
Losing the key only means re-entering SimpleFIN setup tokens.
"""
import os
from functools import lru_cache
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from . import config


def key_path() -> Path:
    return Path(os.environ.get("CASHFLOW_SECRET_KEY_FILE", config.DATA_DIR / "secret.key"))


@lru_cache(maxsize=1)
def _fernet() -> Fernet:
    env = os.environ.get("CASHFLOW_SECRET_KEY")
    if env:
        return Fernet(env.encode())
    p = key_path()
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(Fernet.generate_key())
    return Fernet(p.read_bytes().strip())


def encrypt(plain: str) -> str:
    return _fernet().encrypt(plain.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as e:
        raise ValueError("cannot decrypt credential: secret key changed or missing") from e


def derived_key(purpose: str) -> bytes:
    """A separate key for other uses (e.g. signing login cookies), derived from the same secret."""
    import hashlib
    f = _fernet()
    return hashlib.sha256(purpose.encode() + b":" + f._signing_key + f._encryption_key).digest()
