# AI Acknowledgement:
# ChatGPT was used to assist
# review indentaions errors, explanation of python concepts
# testing guidance, learning Git commands.

"""Read-only legacy inventory reconciliation.

The importer never writes its source, invents an identifier, or reconstructs a
sale. AppService owns authorisation, backups, evidence and the eventual commit.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from .errors import DataError, ValidationError
from .models import imei as validate_imei, normalize_phone_fields, utc_iso


MAX_LEGACY_BYTES = 20 * 1024 * 1024
PHONE_TYPES = {"phone", "phones", "smartphone", "smartphones", "mobile phone", "mobile phones"}
ACCESSORY_TYPES = {"accessory", "accessories", "phone accessory", "phone accessories"}
TYPE_FIELDS = ("category", "product_type", "type", "kind")
QUANTITY_FIELDS = ("quantity", "qty", "stock_quantity", "quantity_in_stock")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise DataError("Legacy JSON contains duplicate object keys; correct the source before importing.")
        result[key] = value
    return result


def _invalid_constant(_value):
    raise DataError("Legacy JSON contains a nonstandard numeric literal; preserve and correct the source.")


def _raw_value(value):
    """Keep raw evidence JSON-safe even for an overflowing legacy JSON number.

Ordinary raw JSON values keep their original types. Exceptionally large numeric
values are retained as text; the byte-for-byte source is the authoritative raw
evidence and is saved separately by the applying service.
    """
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, list):
        return [_raw_value(v) for v in value]
    if isinstance(value, dict):
        return {k: _raw_value(v) for k, v in value.items()}
    return value


def _load(source_path):
    path = Path(source_path).expanduser().resolve()
    try:
        if not path.is_file():
            raise DataError("Select a readable legacy JSON inventory file.")
        if path.stat().st_size > MAX_LEGACY_BYTES:
            raise DataError("Legacy inventory exceeds the 20 MiB import limit; preserve the original and prepare one smaller reviewed inventory file.")
        data = path.read_bytes()
        if len(data) > MAX_LEGACY_BYTES:
            raise DataError("Legacy inventory exceeds the 20 MiB import limit.")
        source_text = data.decode("utf-8-sig")
        exact = json.loads(source_text, parse_float=Decimal, parse_constant=_invalid_constant,
                           object_pairs_hook=_unique_object)
        raw = json.loads(source_text, parse_constant=_invalid_constant,
                         object_pairs_hook=_unique_object)
    except (OSError, UnicodeError, ValueError, ArithmeticError, RecursionError) as exc:
        raise DataError("Unable to read the legacy JSON inventory. The source has not been changed.") from exc

    if isinstance(exact, list):
        rows, raw_rows = exact, raw
    elif isinstance(exact, dict):
        keys = [key for key in ("phones", "products", "inventory") if key in exact]
        if len(keys) != 1 or not isinstance(exact[keys[0]], list):
            raise DataError("Legacy JSON must be a record list, or one phones/products/inventory list.")
        rows, raw_rows = exact[keys[0]], raw[keys[0]]
    else:
        raise DataError("Legacy JSON must contain an inventory record list.")
    return path, data, rows, [_raw_value(v) for v in raw_rows]


def _legacy_id(record, index):
    if isinstance(record, dict):
        for key in ("sku", "SKU", "product_id", "id", "imei"):
            value = record.get(key)
            if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value).strip():
                return str(value)
    return f"record:{index}"


def _classification(record):
    kinds = [str(record[key]).strip().casefold().replace("_", " ")
             for key in TYPE_FIELDS if record.get(key) not in (None, "")]
    if kinds:
        if all(kind in ACCESSORY_TYPES for kind in kinds):
            return "accessory", []
        if not all(kind in PHONE_TYPES for kind in kinds):
            return "unknown", ["Product type is unrecognised or conflicting; confirm whether this is a phone."]
    # A phone-shaped record without a category is accepted, as used by the
    # supplied phones.json. Required fields and IMEI still need full validation.
    return "phone", []


def _quantity_issues(record):
    supplied = [(key, record[key]) for key in QUANTITY_FIELDS if key in record]
    if not supplied:
        return []
    quantities = []
    for key, value in supplied:
        if isinstance(value, bool) or value is None:
            return [f"{key} is not a valid whole-phone count."]
        try:
            quantity = Decimal(str(value).strip())
        except (ValueError, ArithmeticError):
            return [f"{key} is not a valid whole-phone count."]
        if not quantity.is_finite() or quantity != quantity.to_integral_value() or quantity < 0:
            return [f"{key} must be a nonnegative whole-phone count."]
        quantities.append(quantity)
    if len(set(quantities)) != 1:
        return ["Legacy quantity fields disagree; confirm the actual physical devices."]
    quantity = quantities[0]
    if quantity == 0:
        return ["Zero quantity does not prove a completed sale; retain for reconciliation without creating sales history."]
    if quantity > 1:
        return ["Bulk phone row requires one separately verified record and a real distinct primary IMEI for every physical device."]
    return []


def _status_issues(record):
    if record.get("sold") is True or record.get("is_sold") is True:
        return ["The source marks this phone as sold; historical sales cannot be inferred or imported by this inventory importer."]
    status = record.get("status")
    if status is None or status == "":
        return []
    if not isinstance(status, str):
        return ["Legacy status is invalid; confirm physical availability."]
    if status.strip().casefold().replace("_", " ") in {"available", "in stock"}:
        return []
    return [f"Legacy status '{status.strip()}' is not Available; reconcile it without a status reversal or invented sale."]


def _added_timestamp(record, now):
    values = [(key, record[key]) for key in ("added_at", "date_added", "added_date")
              if record.get(key) not in (None, "")]
    if not values:
        return utc_iso(now), "imported", [], ["Added timestamp is the import time, not a historical purchase date."]
    if len({str(value) for _, value in values}) > 1:
        return None, None, ["Legacy added-date fields disagree; supply the verified timestamp."], []
    value = values[0][1]
    if not isinstance(value, str):
        return None, None, ["Legacy added date must be an ISO timestamp with a timezone."], []
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("Missing timezone")
        return utc_iso(parsed), "legacy", [], []
    except (ValueError, OverflowError):
        return None, None, ["Legacy added date is invalid or lacks a timezone; supply the accurate timestamp."], []


def _normalised_imei(record):
    try:
        return validate_imei(record.get("imei"))
    except (ValidationError, TypeError, AttributeError):
        return None


def preview_legacy(source_path, now: datetime) -> dict:
    """Preview every source row without mutation.

The counts always reconcile to the number of source records. Only the service
may apply candidate phones, after preserving the original bytes and checking
that the fingerprint still matches the administrator's preview.
    """
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValidationError("Migration time must include a timezone.")
    now = now.astimezone(timezone.utc)
    path, data, rows, raw_rows = _load(source_path)
    fingerprint = hashlib.sha256(data).hexdigest()
    imeis = Counter()
    for row in rows:
        if isinstance(row, dict) and _classification(row)[0] != "accessory":
            identifier = _normalised_imei(row)
            if identifier is not None:
                imeis[identifier] += 1

    result = {
        "source_name": path.name,
        "source_fingerprint": fingerprint,
        "previewed_at": utc_iso(now),
        "counts": {"imported": 0, "excluded": 0, "unresolved": 0, "total": len(rows)},
        "records": [], "warnings": [], "already_applied": False,
        "candidate_phones": [], "unresolved_records": [], "excluded_records": [], "mapping": {},
    }
    for index, (row, raw) in enumerate(zip(rows, raw_rows), start=1):
        legacy_id = _legacy_id(row, index)
        summary = {"index": index, "legacy_id": legacy_id, "classification": "unresolved",
                   "reasons": [], "warnings": []}
        if not isinstance(row, dict):
            summary["reasons"].append("Legacy row is not a record object.")
        else:
            kind, type_issues = _classification(row)
            if kind == "accessory":
                summary["classification"] = "excluded"
                summary["reasons"].append("Accessory excluded from Release 1 phone inventory; original record retained.")
                result["excluded_records"].append({"index": index, "legacy_id": legacy_id,
                                                    "raw": raw, "issues": list(summary["reasons"])})
                result["counts"]["excluded"] += 1
                result["records"].append(summary)
                continue
            summary["reasons"].extend(type_issues)
            summary["reasons"].extend(_quantity_issues(row))
            summary["reasons"].extend(_status_issues(row))
            fields = {key: row.get(key) for key in ("imei", "brand", "model", "storage", "colour", "selling_price")}
            fields["purchase_price"] = row.get("purchase_price", row.get("purchase_cost"))
            fields["notes"] = row.get("notes", "")
            if "purchase_price" in row and "purchase_cost" in row:
                try:
                    if Decimal(str(row["purchase_price"])) != Decimal(str(row["purchase_cost"])):
                        summary["reasons"].append("Legacy purchase_price and purchase_cost disagree; confirm the actual cost.")
                except (ValueError, ArithmeticError):
                    summary["reasons"].append("Legacy purchase-price fields are invalid or conflicting.")
            try:
                clean = normalize_phone_fields(fields)
            except ValidationError as exc:
                summary["reasons"].append(str(exc))
                clean = None
            identifier = _normalised_imei(row)
            if identifier is not None and imeis[identifier] > 1:
                summary["reasons"].append("Duplicate IMEI appears in more than one source row; every occurrence requires reconciliation.")
            added_at, origin, issues, warnings = _added_timestamp(row, now)
            summary["reasons"].extend(issues)
            summary["warnings"].extend(warnings)
            if not summary["reasons"] and clean is not None:
                phone_id = uuid5(NAMESPACE_URL, f"bansab:release1:{fingerprint}:{index}").hex
                candidate = {"id": phone_id, **clean, "status": "Available", "added_at": added_at,
                             "added_at_origin": origin}
                for key in ("purchase_price", "selling_price"):
                    candidate[key] = format(clean[key], ".2f")
                if clean["selling_price"] < clean["purchase_price"]:
                    summary["warnings"].append("Selling price is below purchase cost. Applying this migration confirms that price; a sale will record negative gross profit.")
                    result["warnings"].append(f"Record {index}: selling price is below purchase cost; review before applying.")
                result["candidate_phones"].append(candidate)
                result["mapping"][f"{index}:{legacy_id}"] = phone_id
                summary["classification"] = "imported"
                summary["phone_id"] = phone_id

        classification = summary["classification"]
        result["counts"][classification] += 1
        if classification == "unresolved":
            result["unresolved_records"].append({"index": index, "legacy_id": legacy_id,
                                                  "raw": raw, "issues": list(summary["reasons"])})
        result["records"].append(summary)
    if any(phone["added_at_origin"] == "imported" for phone in result["candidate_phones"]):
        result["warnings"].append("Missing added dates use this import's timestamp, explicitly labelled imported; no purchase dates or historical sales are created.")
    if result["counts"]["unresolved"]:
        result["warnings"].append("Unresolved records remain outside active inventory. Verify physical devices and retain the reconciliation evidence.")
    return result
