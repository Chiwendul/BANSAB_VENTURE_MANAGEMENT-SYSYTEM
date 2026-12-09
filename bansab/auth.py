# AI Acknowledgement:
# ChatGPT was used to assist
# review indentaions errors, explanation of python concepts
# testing guidance, learning Git commands.

"""Standard-library password hashing; no default account or production password."""

import hashlib
import secrets

from .errors import ValidationError

ITERATIONS = 600000
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 1024


def validate_password(password: str) -> None:
    if not isinstance(password, str) or not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH or password.isspace():
        raise ValidationError("Use a passphrase of 12–1024 characters, with at least one non-space character. Spaces are preserved.")
    try:
        password.encode("utf-8")
    except UnicodeEncodeError:
        raise ValidationError("The passphrase contains an unsupported text character.") from None


def hash_password(password: str) -> dict:
    validate_password(password)
    salt = secrets.token_bytes(32)
    derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
    return {"algorithm": "pbkdf2_hmac_sha256", "iterations": ITERATIONS,
            "salt": salt.hex(), "hash": derived.hex()}


def verify_password(password: str, record: dict) -> bool:
    if not isinstance(password, str) or len(password) > MAX_PASSWORD_LENGTH:
        return False
    try:
        encoded = password.encode("utf-8")
    except UnicodeEncodeError:
        dummy_check("")
        return False
    derived = hashlib.pbkdf2_hmac("sha256", encoded,
                                  bytes.fromhex(record["salt"]), record["iterations"])
    return secrets.compare_digest(derived.hex(), record["hash"])


def dummy_check(password: str) -> None:
    """Equal-cost work for a nonexistent account; no usable dummy credential."""
    candidate = password if isinstance(password, str) and len(password) <= MAX_PASSWORD_LENGTH else ""
    try:
        encoded = candidate.encode("utf-8")
    except UnicodeEncodeError:
        encoded = b""
    derived = hashlib.pbkdf2_hmac("sha256", encoded, bytes(32), ITERATIONS)
    secrets.compare_digest(derived, bytes(32))
