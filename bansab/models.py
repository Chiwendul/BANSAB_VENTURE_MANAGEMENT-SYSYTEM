# AI Acknowledgement:
# ChatGPT was used to assist
# review indentaions errors, explanation of python concepts
# testing guidance, learning Git commands.

"""Immutable domain records and shared validation for state and input.

Money is always Decimal in Python and canonical decimal text in JSON. IDs are
relationship keys; the operator identifies a phone by its primary IMEI.
"""

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import re
from typing import Any

from .errors import DataError, ValidationError

SCHEMA_VERSION = 1
MAX_PRICE = Decimal("999999999.99")
ROLES = ("Administrator", "Salesperson")
STATUSES = ("Available", "Sold")
PHONE_FIELDS = ("imei", "brand", "model", "storage", "colour",
                "purchase_price", "selling_price", "notes")


def text(value: Any, field: str, max_length: int, optional: bool = False) -> str:
    if not isinstance(value, str):
        raise ValidationError(f"{field} must be text.")
    result = value.strip()
    if (not result and not optional) or len(result) > max_length:
        raise ValidationError(f"{field} must contain {'0' if optional else '1'}–{max_length} characters.")
    if any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in result):
        raise ValidationError(f"{field} must not contain control characters.")
    return result


def imei(value: Any) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[0-9]{15}", value) is None:
        raise ValidationError("IMEI must be exactly 15 ASCII digits, including any leading zeroes.")
    return value


def money(value: Any, field: str = "Price") -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, Decimal, int)):
        raise ValidationError(f"{field} must be a decimal amount with at most two decimal places.")
    if isinstance(value, str):
        value = value.strip()
        if len(value) > 32 or re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", value) is None:
            raise ValidationError(f"{field} must be a positive amount with at most two decimal places.")
    try:
        result = Decimal(value)
        if not result.is_finite() or result <= 0 or result > MAX_PRICE:
            raise ValidationError(f"{field} must be greater than zero and at most NGN {MAX_PRICE:,.2f}.")
        if result.as_tuple().exponent < -2:
            raise ValidationError(f"{field} must have at most two decimal places.")
        return result.quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError, OverflowError):
        raise ValidationError(f"{field} is not a valid decimal amount.") from None


def normalize_phone_fields(fields: dict) -> dict:
    if not isinstance(fields, dict) or set(fields) - set(PHONE_FIELDS):
        raise ValidationError("Only the supported phone fields can be changed.")
    return {
        "imei": imei(fields.get("imei")),
        "brand": text(fields.get("brand"), "Brand", 80),
        "model": text(fields.get("model"), "Model", 80),
        "storage": text(fields.get("storage"), "Storage", 40),
        "colour": text(fields.get("colour"), "Colour", 50),
        "purchase_price": money(fields.get("purchase_price"), "Purchase price"),
        "selling_price": money(fields.get("selling_price"), "Selling price"),
        "notes": text(fields.get("notes", ""), "Notes", 1000, optional=True),
    }


def username(value: Any) -> str:
    if not isinstance(value, str):
        raise ValidationError("Username must be text.")
    value = value.strip().lower()
    if re.fullmatch(r"[a-z0-9_.-]{3,32}", value) is None:
        raise ValidationError("Username must be 3–32 ASCII letters, digits, dots, underscores or hyphens.")
    return value


def utc_iso(value: datetime) -> str:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValidationError("An explicit timezone is required for timestamps.")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def timestamp(value: Any) -> datetime:
    if not isinstance(value, str) or "T" not in value or len(value) > 40:
        raise ValidationError("A UTC timestamp is required.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
            raise ValueError
        return parsed
    except ValueError:
        raise ValidationError("A valid timezone-aware UTC timestamp is required.") from None


def business_timezone(value: Any) -> timezone:
    if not isinstance(value, str) or re.fullmatch(r"[+-][0-9]{2}:[0-9]{2}", value) is None:
        raise ValidationError("Reporting timezone must be a fixed UTC offset such as +01:00.")
    hours, minutes = int(value[1:3]), int(value[4:6])
    if minutes > 59 or hours > 14 or (hours == 14 and minutes):
        raise ValidationError("Reporting timezone must be between UTC-14:00 and UTC+14:00.")
    offset = timedelta(hours=hours, minutes=minutes)
    if value[0] == "-":
        offset = -offset
    return timezone(offset, "UTC" + value)


def _identifier(value: Any) -> None:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{32}", value) is None:
        raise ValidationError("Invalid internal relationship ID.")


@dataclass(frozen=True)
class Phone:
    id: str
    imei: str
    brand: str
    model: str
    storage: str
    colour: str
    purchase_price: Decimal
    selling_price: Decimal
    status: str
    added_at: str
    added_at_origin: str
    notes: str = ""

    def to_dict(self) -> dict:
        result = asdict(self)
        result["purchase_price"] = format(self.purchase_price, ".2f")
        result["selling_price"] = format(self.selling_price, ".2f")
        return result


@dataclass(frozen=True)
class Sale:
    id: str
    phone_id: str
    imei: str
    brand: str
    model: str
    storage: str
    colour: str
    selling_price: Decimal
    purchase_price: Decimal
    seller_id: str
    seller_username: str
    sold_at: str

    @property
    def gross_profit(self) -> Decimal:
        return self.selling_price - self.purchase_price

    def to_dict(self) -> dict:
        result = asdict(self)
        result["purchase_price"] = format(self.purchase_price, ".2f")
        result["selling_price"] = format(self.selling_price, ".2f")
        return result


@dataclass(frozen=True)
class User:
    id: str
    username: str
    full_name: str
    role: str
    active: bool
    password: dict
    must_change_password: bool
    auth_version: int
    created_at: str

    def to_dict(self) -> dict:
        return asdict(self)


def empty_state() -> dict:
    """An in-memory template only; a saved state always has an active admin."""
    return {"schema_version": SCHEMA_VERSION,
            "settings": {"business_timezone": "+01:00", "low_stock_threshold": 2},
            "users": [], "phones": [], "sales": [], "migration": []}


def validate_state(state: Any) -> None:
    """Validate the entire authoritative document, including all relationships."""
    try:
        _validate_state(state)
    except (ValidationError, TypeError, KeyError, ValueError, AttributeError, OverflowError):
        # Avoid leaking arbitrary raw file contents (including credentials).
        raise DataError("State data is corrupt, incomplete or inconsistent. Preserve it and use validated recovery; it was not replaced.") from None


def _validate_state(state: Any) -> None:
    if not isinstance(state, dict) or set(state) != set(empty_state()):
        raise ValidationError("Invalid document structure.")
    if type(state["schema_version"]) is not int or state["schema_version"] != SCHEMA_VERSION:
        raise DataError("This state schema is incompatible with Release 1. No data was changed.")
    settings = state["settings"]
    if not isinstance(settings, dict) or set(settings) != {"business_timezone", "low_stock_threshold"}:
        raise ValidationError("Invalid settings.")
    business_timezone(settings["business_timezone"])
    threshold = settings["low_stock_threshold"]
    if type(threshold) is not int or not 0 <= threshold <= 100000:
        raise ValidationError("Invalid threshold.")
    for key in ("users", "phones", "sales", "migration"):
        if not isinstance(state[key], list):
            raise ValidationError("Invalid record collection.")
    users, phones, names, imeis, sale_ids, sold_ids = {}, {}, set(), set(), set(), set()
    for user in state["users"]:
        if not isinstance(user, dict) or set(user) != set(User.__dataclass_fields__):
            raise ValidationError("Invalid user.")
        _identifier(user["id"])
        name = username(user["username"])
        if name != user["username"] or name in names or user["id"] in users:
            raise ValidationError("Duplicate user.")
        if text(user["full_name"], "Full name", 100) != user["full_name"]:
            raise ValidationError("Invalid name.")
        if user["role"] not in ROLES or type(user["active"]) is not bool or type(user["must_change_password"]) is not bool:
            raise ValidationError("Invalid account flags.")
        if type(user["auth_version"]) is not int or user["auth_version"] < 1:
            raise ValidationError("Invalid account version.")
        timestamp(user["created_at"])
        password = user["password"]
        if not isinstance(password, dict) or set(password) != {"algorithm", "iterations", "salt", "hash"}:
            raise ValidationError("Incomplete password data.")
        if password["algorithm"] != "pbkdf2_hmac_sha256" or type(password["iterations"]) is not int or not 600000 <= password["iterations"] <= 5000000:
            raise ValidationError("Invalid password parameters.")
        if not isinstance(password["salt"], str) or re.fullmatch(r"[0-9a-f]{32,128}", password["salt"]) is None or len(password["salt"]) % 2:
            raise ValidationError("Invalid salt.")
        if not isinstance(password["hash"], str) or re.fullmatch(r"[0-9a-f]{64}", password["hash"]) is None:
            raise ValidationError("Invalid hash.")
        names.add(name)
        users[user["id"]] = user
    if not any(u["role"] == "Administrator" and u["active"] for u in users.values()):
        raise ValidationError("An active administrator is required.")
    for phone in state["phones"]:
        if not isinstance(phone, dict) or set(phone) != set(Phone.__dataclass_fields__):
            raise ValidationError("Invalid phone.")
        _identifier(phone["id"])
        cleaned = normalize_phone_fields({k: phone[k] for k in PHONE_FIELDS})
        for key, value in cleaned.items():
            canonical = format(value, ".2f") if isinstance(value, Decimal) else value
            if phone[key] != canonical or not isinstance(phone[key], str):
                raise ValidationError("Noncanonical phone field.")
        if phone["id"] in phones or phone["imei"] in imeis or phone["status"] not in STATUSES:
            raise ValidationError("Duplicate or invalid phone.")
        timestamp(phone["added_at"])
        if phone["added_at_origin"] not in {"recorded", "imported", "legacy"}:
            raise ValidationError("Invalid timestamp origin.")
        phones[phone["id"]] = phone
        imeis.add(phone["imei"])
    for sale in state["sales"]:
        if not isinstance(sale, dict) or set(sale) != set(Sale.__dataclass_fields__):
            raise ValidationError("Invalid sale.")
        _identifier(sale["id"])
        if sale["id"] in sale_ids or sale["phone_id"] in sold_ids or sale["phone_id"] not in phones or sale["seller_id"] not in users:
            raise ValidationError("Invalid sale relationship.")
        phone = phones[sale["phone_id"]]
        for key in ("imei", "brand", "model", "storage", "colour", "selling_price", "purchase_price"):
            if sale[key] != phone[key]:
                raise ValidationError("Sold phone and immutable sale snapshot disagree.")
        if sale["seller_username"] != users[sale["seller_id"]]["username"]:
            raise ValidationError("Invalid seller snapshot.")
        if timestamp(sale["sold_at"]) < timestamp(phone["added_at"]):
            raise ValidationError("Sale precedes the recorded added timestamp.")
        sale_ids.add(sale["id"])
        sold_ids.add(sale["phone_id"])
    for phone in phones.values():
        if (phone["status"] == "Sold") != (phone["id"] in sold_ids):
            raise ValidationError("Sale and phone status must agree.")
    seen_fingerprints = set()
    for evidence in state["migration"]:
        if not isinstance(evidence, dict) or set(evidence) != {"source_fingerprint", "source_name", "applied_at", "counts", "mapping", "evidence_path", "backup_path"}:
            raise ValidationError("Invalid migration metadata.")
        fingerprint = evidence["source_fingerprint"]
        if not isinstance(fingerprint, str) or re.fullmatch(r"[0-9a-f]{64}", fingerprint) is None or fingerprint in seen_fingerprints:
            raise ValidationError("Invalid migration fingerprint.")
        seen_fingerprints.add(fingerprint)
        timestamp(evidence["applied_at"])
        counts = evidence["counts"]
        if not isinstance(counts, dict) or set(counts) != {"imported", "excluded", "unresolved", "total"} or any(type(v) is not int or v < 0 for v in counts.values()):
            raise ValidationError("Invalid migration counts.")
        if counts["imported"] + counts["excluded"] + counts["unresolved"] != counts["total"]:
            raise ValidationError("Migration does not reconcile.")
        if not isinstance(evidence["mapping"], dict) or len(evidence["mapping"]) != counts["imported"] or len(set(evidence["mapping"].values())) != counts["imported"]:
            raise ValidationError("Invalid migration mapping.")
        for legacy_id, phone_id in evidence["mapping"].items():
            if not isinstance(legacy_id, str):
                raise ValidationError("Invalid legacy relationship.")
            _identifier(phone_id)
        # Mapping may retain IDs for an eligible Available phone subsequently deleted.
        for key in ("source_name", "evidence_path", "backup_path"):
            if not isinstance(evidence[key], str) or not evidence[key]:
                raise ValidationError("Incomplete migration location.")
