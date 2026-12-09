# AI Acknowledgement:
# ChatGPT was used to assist
# review indentaions errors, explanation of python concepts
# testing guidance, learning Git commands.

"""The only business API used by both interfaces.

Every authorised operation checks the current persisted account, active flag,
role and credential version. Role-specific dictionaries are created here so a
salesperson's view never receives purchase costs, profit or password material.
"""

from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
from functools import wraps
import hashlib
import json
from pathlib import Path
import secrets
import threading
import time
import uuid

from . import auth
from .errors import (AuthenticationError, BelowCostConfirmationRequired, ConflictError,
                     DataError, PermissionDenied, PersistenceError, ValidationError)
from .models import (PHONE_FIELDS, Phone, Sale, User, business_timezone, empty_state,
                     normalize_phone_fields, text, username, utc_iso)
from .reports import grouped_stock, sales_report
from .storage import StateStore, _atomic_aux, decode_state, inspect_backup

LOGIN_FAILURE = "Login failed. Check your credentials or try again shortly."


def synchronised(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        with self._mutex:
            return method(self, *args, **kwargs)
    return call


class AppService:
    def __init__(self, data_path=None, *, clock=None, monotonic=None):
        self._mutex = threading.RLock()
        self._store = StateStore(data_path)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._monotonic = monotonic or time.monotonic
        self._sessions = {}
        self._pending = {}
        self._failed_logins = 0
        self._cooldown_until = 0.0

    @property
    def needs_setup(self):
        return self._store.needs_setup

    @property
    def warnings(self):
        """Safe persistence notices; never convert a committed sale to failure."""
        return tuple(self._store.warnings)

    def _now(self):
        return utc_iso(self._clock())

    def _state(self):
        return self._store._state

    def _require(self, session, *, admin=False, allow_reset=False):
        self._store.assert_unchanged()
        entry = self._sessions.get(session) if isinstance(session, str) else None
        if entry is None or self._state() is None:
            raise AuthenticationError("Please sign in to continue.")
        user = next((u for u in self._state()["users"] if u["id"] == entry["user_id"]), None)
        if user is None or not user["active"] or user["auth_version"] != entry["auth_version"]:
            self._invalidate_user(entry["user_id"])
            raise AuthenticationError("Your session is no longer valid. Please sign in again.")
        if user["must_change_password"] and not allow_reset:
            raise PermissionDenied("Change your temporary password before using the application.")
        if admin and user["role"] != "Administrator":
            raise PermissionDenied("Administrator permission is required for this operation.")
        return user

    @staticmethod
    def _user_view(user):
        return {key: user[key] for key in ("id", "username", "full_name", "role", "active", "must_change_password")}

    def _invalidate_user(self, user_id, keep=None):
        removed = {token for token, item in self._sessions.items() if item["user_id"] == user_id and token != keep}
        for token in removed:
            self._sessions.pop(token, None)
        for token in list(self._pending):
            if self._pending[token]["session"] in removed:
                self._pending.pop(token, None)

    @synchronised
    def setup_admin(self, username_value=None, password=None, full_name=None, **kwargs):
        # Accept the documented keyword `username` without shadowing its validator.
        if username_value is None:
            username_value = kwargs.pop("username", None)
        if kwargs:
            raise ValidationError("Unsupported administrator setup field.")
        if not self.needs_setup:
            raise PermissionDenied("Administrator setup is only available for a new dataset.")
        user = User(uuid.uuid4().hex, username(username_value), text(full_name, "Full name", 100),
                    "Administrator", True, auth.hash_password(password), False, 1, self._now()).to_dict()
        candidate = empty_state()
        candidate["users"].append(user)
        self._store.commit(candidate)
        return self._user_view(user)

    @synchronised
    def login(self, username_value=None, password=None, **kwargs):
        if username_value is None:
            username_value = kwargs.pop("username", None)
        self._store.assert_unchanged()
        if self.needs_setup:
            raise AuthenticationError("Create the first administrator before signing in.")
        if self._monotonic() < self._cooldown_until:
            raise AuthenticationError(LOGIN_FAILURE)
        try:
            normalized = username(username_value)
        except ValidationError:
            normalized = None
        user = next((u for u in self._state()["users"] if u["username"] == normalized), None)
        if user is None:
            auth.dummy_check(password)
            valid = False
        else:
            valid = auth.verify_password(password, user["password"])
        if not valid or not user or not user["active"]:
            self._failed_logins += 1
            if self._failed_logins >= 3:
                self._cooldown_until = self._monotonic() + 5.0
                self._failed_logins = 0
            raise AuthenticationError(LOGIN_FAILURE)
        self._failed_logins = 0
        self._cooldown_until = 0.0
        token = secrets.token_urlsafe(32)
        self._sessions[token] = {"user_id": user["id"], "auth_version": user["auth_version"]}
        return token

    @synchronised
    def current_user(self, session):
        return self._user_view(self._require(session, allow_reset=True))

    @synchronised
    def logout(self, session):
        self._sessions.pop(session, None)
        for token in list(self._pending):
            if self._pending[token]["session"] == session:
                self._pending.pop(token, None)

    @synchronised
    def change_password(self, session, old_password, new_password):
        user = self._require(session, allow_reset=True)
        if not auth.verify_password(old_password, user["password"]):
            raise AuthenticationError("The current password is incorrect.")
        auth.validate_password(new_password)
        if old_password == new_password:
            raise ValidationError("Choose a different passphrase.")
        candidate = self._store.snapshot()
        target = next(u for u in candidate["users"] if u["id"] == user["id"])
        target["password"] = auth.hash_password(new_password)
        target["must_change_password"] = False
        target["auth_version"] += 1
        self._store.commit(candidate)
        self._invalidate_user(user["id"], keep=session)
        self._sessions[session]["auth_version"] = target["auth_version"]

    def _phone(self, phone_id):
        phone = next((p for p in self._state()["phones"] if p["id"] == phone_id), None)
        if phone is None:
            raise ValidationError("Phone not found.")
        return phone

    def _phone_view(self, phone, user):
        admin = user["role"] == "Administrator"
        sale = next((s for s in self._state()["sales"] if s["phone_id"] == phone["id"]), None)
        if phone["status"] == "Sold" and not admin:
            result = {k: phone[k] for k in ("id", "imei", "brand", "model", "storage", "colour", "status")}
            result["sold_at"] = sale["sold_at"]
            return result
        result = {k: v for k, v in phone.items() if admin or k != "purchase_price"}
        result["selling_price"] = Decimal(result["selling_price"])
        if admin:
            result["purchase_price"] = Decimal(result["purchase_price"])
        if sale:
            result.update(sold_at=sale["sold_at"], sale_id=sale["id"], seller_username=sale["seller_username"])
            if admin:
                result["gross_profit"] = Decimal(sale["selling_price"]) - Decimal(sale["purchase_price"])
        return result

    @synchronised
    def list_phones(self, session, query="", status=None):
        user = self._require(session)
        if status not in (None, "Available", "Sold"):
            raise ValidationError("Choose Available, Sold or all phones.")
        query = text(query, "Search", 200, optional=True).casefold()
        return [self._phone_view(p, user) for p in self._state()["phones"]
                if (status is None or p["status"] == status)
                and (not query or any(query in p[k].casefold() for k in ("imei", "brand", "model", "storage", "colour")))]

    @synchronised
    def get_phone(self, session, imei):
        user = self._require(session)
        phone = next((p for p in self._state()["phones"] if p["imei"] == imei), None)
        if phone is None:
            raise ValidationError("Phone not found.")
        return self._phone_view(phone, user)

    def _clean_phone(self, fields, *, exclude_id=None, allow_below_cost=False):
        cleaned = normalize_phone_fields(fields)
        if any(p["imei"] == cleaned["imei"] and p["id"] != exclude_id for p in self._state()["phones"]):
            raise ValidationError("This IMEI already belongs to an Available or Sold phone.")
        if cleaned["selling_price"] < cleaned["purchase_price"] and allow_below_cost is not True:
            raise BelowCostConfirmationRequired("Selling price is below purchase cost. A sale at this price will produce a negative gross profit. Confirm to save this price.")
        return cleaned

    @synchronised
    def add_phone(self, session, fields, *, allow_below_cost=False):
        user = self._require(session, admin=True)
        cleaned = self._clean_phone(fields, allow_below_cost=allow_below_cost)
        phone = Phone(id=uuid.uuid4().hex, status="Available", added_at=self._now(),
                      added_at_origin="recorded", **cleaned).to_dict()
        candidate = self._store.snapshot()
        candidate["phones"].append(phone)
        self._store.commit(candidate)
        return self._phone_view(phone, user)

    @synchronised
    def edit_phone(self, session, phone_id, fields, *, allow_below_cost=False):
        user = self._require(session, admin=True)
        phone = self._phone(phone_id)
        if phone["status"] != "Available":
            raise PermissionDenied("Sold phones are read-only in Release 1.")
        if not isinstance(fields, dict) or set(fields) - set(PHONE_FIELDS):
            raise ValidationError("Only the supported phone fields can be changed.")
        combined = {k: phone[k] for k in PHONE_FIELDS}
        combined.update(fields)
        cleaned = self._clean_phone(combined, exclude_id=phone_id, allow_below_cost=allow_below_cost)
        candidate = self._store.snapshot()
        edited = next(p for p in candidate["phones"] if p["id"] == phone_id)
        edited.update({k: format(v, ".2f") if isinstance(v, Decimal) else v for k, v in cleaned.items()})
        self._store.commit(candidate)
        return self._phone_view(edited, user)

    @synchronised
    def delete_phone(self, session, phone_id, *, confirmed=False):
        self._require(session, admin=True)
        phone = self._phone(phone_id)
        if phone["status"] != "Available" or any(s["phone_id"] == phone_id for s in self._state()["sales"]):
            raise PermissionDenied("Only an Available phone with no sale can be deleted.")
        if confirmed is not True:
            return False
        candidate = self._store.snapshot()
        candidate["phones"] = [p for p in candidate["phones"] if p["id"] != phone_id]
        self._store.commit(candidate)
        return True

    @synchronised
    def prepare_sale(self, session, phone_id):
        self._require(session)
        phone = self._phone(phone_id)
        if phone["status"] != "Available":
            raise ConflictError("This phone is already Sold and cannot be sold again.")
        # Expire abandoned confirmations; this does not reserve a device.
        for token in list(self._pending):
            if self._pending[token]["expires"] < self._monotonic():
                self._pending.pop(token, None)
        token = secrets.token_urlsafe(32)
        self._pending[token] = {"session": session, "phone": deepcopy(phone),
                                "expires": self._monotonic() + 600.0}
        result = {k: phone[k] for k in ("imei", "brand", "model", "storage", "colour")}
        result.update(phone_id=phone_id, selling_price=Decimal(phone["selling_price"]), confirmation_token=token)
        return result

    @synchronised
    def cancel_sale(self, session, confirmation_token):
        self._require(session)
        item = self._pending.get(confirmation_token)
        if item and item["session"] != session:
            raise PermissionDenied("This sale confirmation belongs to another session.")
        self._pending.pop(confirmation_token, None)

    @staticmethod
    def _sale_view(sale, user):
        admin = user["role"] == "Administrator"
        result = {k: v for k, v in sale.items() if admin or k != "purchase_price"}
        result["selling_price"] = Decimal(sale["selling_price"])
        if admin:
            result["purchase_price"] = Decimal(sale["purchase_price"])
            result["gross_profit"] = result["selling_price"] - result["purchase_price"]
        return result

    @synchronised
    def complete_sale(self, session, confirmation_token, *, confirmed=False):
        user = self._require(session)
        item = self._pending.get(confirmation_token)
        if item is None:
            raise ConflictError("This sale confirmation has expired or was already used. Select the phone again.")
        if item["session"] != session:
            raise PermissionDenied("This sale confirmation belongs to another session.")
        if confirmed is not True:
            self._pending.pop(confirmation_token, None)
            return None
        phone = self._phone(item["phone"]["id"])
        if phone["status"] != "Available":
            self._pending.pop(confirmation_token, None)
            raise ConflictError("This phone is already Sold. No additional sale was recorded.")
        if phone != item["phone"] or item["expires"] < self._monotonic():
            self._pending.pop(confirmation_token, None)
            raise ConflictError("Phone details or price changed, or the confirmation expired. Review the current price and confirm again.")
        sale = Sale(id=uuid.uuid4().hex, phone_id=phone["id"],
                    **{k: phone[k] for k in ("imei", "brand", "model", "storage", "colour")},
                    selling_price=Decimal(phone["selling_price"]), purchase_price=Decimal(phone["purchase_price"]),
                    seller_id=user["id"], seller_username=user["username"], sold_at=self._now()).to_dict()
        candidate = self._store.snapshot()
        candidate["sales"].append(sale)
        next(p for p in candidate["phones"] if p["id"] == phone["id"])["status"] = "Sold"
        self._store.commit(candidate)
        self._pending.pop(confirmation_token, None)
        return self._sale_view(sale, user)

    def _sales_scope(self, user, seller_id):
        if user["role"] == "Salesperson":
            if seller_id not in (None, user["id"]):
                raise PermissionDenied("Salespeople can view only their own detailed sales and financial reports.")
            return user["id"], "Own sales — " + user["username"]
        if seller_id is None:
            return None, "All store sales"
        seller = next((u for u in self._state()["users"] if u["id"] == seller_id), None)
        if seller is None:
            raise ValidationError("Salesperson account not found.")
        return seller_id, "Sales by " + seller["username"]

    @synchronised
    def sales_history(self, session, *, seller_id=None):
        user = self._require(session)
        seller_id, _ = self._sales_scope(user, seller_id)
        return [self._sale_view(sale, user) for sale in sorted(self._state()["sales"], key=lambda s: s["sold_at"], reverse=True)
                if seller_id is None or sale["seller_id"] == seller_id]

    @synchronised
    def report(self, session, period, value, *, seller_id=None):
        user = self._require(session)
        if period == "yearly" and user["role"] != "Administrator":
            raise PermissionDenied("Yearly reports are available to administrators only.")
        seller_id, scope = self._sales_scope(user, seller_id)
        return sales_report(self._state(), period, value, seller_id=seller_id,
                            admin=user["role"] == "Administrator", scope=scope)

    @synchronised
    def business_today(self, session):
        self._require(session)
        zone = business_timezone(self._state()["settings"]["business_timezone"])
        return self._clock().astimezone(zone).date().isoformat()

    @synchronised
    def dashboard(self, session, period="daily", value=None):
        user = self._require(session)
        if value is None:
            today = self.business_today(session)
            value = today if period == "daily" else today[:7] if period == "monthly" else today[:4]
        report = self.report(session, period, value)
        report["available_phones"] = report["available_stock"]
        report["sold_phones"] = (sum(p["status"] == "Sold" for p in self._state()["phones"])
                                   if user["role"] == "Administrator" else report["phones_sold"])
        return report

    @synchronised
    def stock_groups(self, session):
        self._require(session)
        return grouped_stock(self._state())

    @synchronised
    def list_users(self, session):
        self._require(session, admin=True)
        return [self._user_view(user) for user in self._state()["users"]]

    @synchronised
    def create_salesperson(self, session, username_value=None, password=None, full_name=None, **kwargs):
        self._require(session, admin=True)
        if username_value is None:
            username_value = kwargs.pop("username", None)
        if kwargs:
            raise ValidationError("Unsupported account field.")
        name = username(username_value)
        if any(user["username"] == name for user in self._state()["users"]):
            raise ValidationError("This username is already in use, including inactive accounts.")
        user = User(uuid.uuid4().hex, name, text(full_name, "Full name", 100), "Salesperson", True,
                    auth.hash_password(password), True, 1, self._now()).to_dict()
        candidate = self._store.snapshot()
        candidate["users"].append(user)
        self._store.commit(candidate)
        return self._user_view(user)

    def _account(self, user_id):
        target = next((u for u in self._state()["users"] if u["id"] == user_id), None)
        if target is None:
            raise ValidationError("Account not found.")
        return target

    @synchronised
    def set_user_active(self, session, user_id, active):
        self._require(session, admin=True)
        target = self._account(user_id)
        if type(active) is not bool:
            raise ValidationError("Account active status must be true or false.")
        if target["role"] == "Administrator":
            if not active and sum(u["role"] == "Administrator" and u["active"] for u in self._state()["users"]) <= 1:
                raise PermissionDenied("The last active administrator cannot be disabled.")
            raise PermissionDenied("Account management changes salesperson accounts only.")
        candidate = self._store.snapshot()
        changed = next(u for u in candidate["users"] if u["id"] == user_id)
        changed["active"] = active
        changed["auth_version"] += 1
        self._store.commit(candidate)
        self._invalidate_user(user_id)
        return self._user_view(changed)

    @synchronised
    def reset_salesperson_password(self, session, user_id, new_password):
        self._require(session, admin=True)
        if self._account(user_id)["role"] != "Salesperson":
            raise PermissionDenied("Only salesperson passwords can be reset by an administrator.")
        candidate = self._store.snapshot()
        changed = next(u for u in candidate["users"] if u["id"] == user_id)
        changed["password"] = auth.hash_password(new_password)
        changed["must_change_password"] = True
        changed["auth_version"] += 1
        self._store.commit(candidate)
        self._invalidate_user(user_id)

    @synchronised
    def get_settings(self, session):
        self._require(session, admin=True)
        return dict(self._state()["settings"], data_path=str(self._store.path), backup_path=str(self._store.backup_path))

    @synchronised
    def update_settings(self, session, *, business_timezone, low_stock_threshold):
        self._require(session, admin=True)
        from .models import business_timezone as parse_zone
        parse_zone(business_timezone)
        if type(low_stock_threshold) is not int or not 0 <= low_stock_threshold <= 100000:
            raise ValidationError("Low-stock threshold must be a whole number from 0 to 100000.")
        candidate = self._store.snapshot()
        candidate["settings"] = {"business_timezone": business_timezone, "low_stock_threshold": low_stock_threshold}
        self._store.commit(candidate)
        return self.get_settings(session)

    @synchronised
    def create_backup(self, session):
        self._require(session, admin=True)
        return str(self._store.create_backup())

    @synchronised
    def validate_backup(self, session, path):
        self._require(session, admin=True)
        return inspect_backup(path)

    @synchronised
    def list_backups(self, session):
        self._require(session, admin=True)
        paths = [self._store.backup_path] + sorted(self._store.backup_dir.glob("backup-*.json"), reverse=True)
        result = []
        for path in paths:
            if not path.is_file():
                continue
            try:
                inspect_backup(path)
                result.append({"name": path.name, "path": str(path),
                               "created_at": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()})
            except (DataError, OSError):
                continue
        return result

    @staticmethod
    def _public_preview(preview):
        return {k: deepcopy(v) for k, v in preview.items()
                if k not in {"candidate_phones", "unresolved_records", "excluded_records", "mapping"}}

    def _migration_preview(self, source_path):
        from .migration import preview_legacy
        preview = preview_legacy(source_path, self._clock())
        preview["already_applied"] = any(m["source_fingerprint"] == preview["source_fingerprint"] for m in self._state()["migration"])
        if (self._state()["phones"] or self._state()["sales"] or self._state()["migration"]) and not preview["already_applied"]:
            preview["warnings"].append("This dataset is established; migration can only be applied to a fresh dataset with no phones, sales or earlier migration.")
        return preview

    @synchronised
    def preview_migration(self, session, source_path):
        self._require(session, admin=True)
        return self._public_preview(self._migration_preview(source_path))

    @synchronised
    def apply_migration(self, session, source_path, expected_fingerprint, *, confirmed=False):
        self._require(session, admin=True)
        preview = self._migration_preview(source_path)
        if not secrets.compare_digest(preview["source_fingerprint"], str(expected_fingerprint)):
            raise ConflictError("The legacy source changed after preview. Preview it again before applying.")
        result = self._public_preview(preview)
        result["applied"] = False
        if preview["already_applied"]:
            previous = next(m for m in self._state()["migration"] if m["source_fingerprint"] == preview["source_fingerprint"])
            result.update(evidence_path=previous["evidence_path"], backup_path=previous["backup_path"])
            return result
        if self._state()["phones"] or self._state()["sales"] or self._state()["migration"]:
            raise ConflictError("Migration requires a newly initialised dataset with no phones, sales or previous migration. Existing inventory was not merged or overwritten.")
        if confirmed is not True:
            return result
        source = Path(source_path).expanduser().resolve()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        label = stamp + "-" + preview["source_fingerprint"][:12]
        backup_dir = self._store.backup_dir / ("pre-migration-" + label)
        evidence_path = self._store.evidence_dir / ("migration-" + label + ".json")
        preserved = []
        try:
            paths = {source}
            for name in ("phones.json", "products.json", "inventory.json", "sales.json", "users.json", "user.json", "returns.json", "warranties.json"):
                adjacent = source.parent / name
                if adjacent.is_file():
                    paths.add(adjacent)
            for path in sorted(paths):
                raw = path.read_bytes()
                if path == source and hashlib.sha256(raw).hexdigest() != preview["source_fingerprint"]:
                    raise ConflictError("The legacy source changed during migration. Preview it again.")
                destination = backup_dir / "legacy" / path.name
                _atomic_aux(destination, raw)
                if destination.read_bytes() != raw:
                    raise OSError
                preserved.append({"file": path.name, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)})
            _atomic_aux(backup_dir / "release1-before-import.json", self._store._payload)
            decode_state((backup_dir / "release1-before-import.json").read_bytes())
            evidence = deepcopy(preview)
            evidence.update(prepared_at=self._now(), preserved_files=preserved,
                            commit_note="Prepared evidence. A matching fingerprint in authoritative state migration metadata confirms apply.")
            # Raw legacy numbers may be Decimal; evidence text preserves exact value.
            _atomic_aux(evidence_path, (json.dumps(evidence, ensure_ascii=False, indent=2, default=str, allow_nan=False) + "\n").encode("utf-8"))
            if hashlib.sha256(source.read_bytes()).hexdigest() != preview["source_fingerprint"]:
                raise ConflictError("The legacy source changed during migration. Preview it again.")
        except OSError:
            raise PersistenceError("Pre-migration backups or evidence could not be verified. No inventory was imported; original files remain unchanged.") from None
        candidate = self._store.snapshot()
        candidate["phones"] = deepcopy(preview["candidate_phones"])
        candidate["migration"].append({"source_fingerprint": preview["source_fingerprint"], "source_name": preview["source_name"],
                                       "applied_at": self._now(), "counts": deepcopy(preview["counts"]),
                                       "mapping": deepcopy(preview["mapping"]), "evidence_path": str(evidence_path), "backup_path": str(backup_dir)})
        self._store.commit(candidate)
        result.update(applied=True, evidence_path=str(evidence_path), backup_path=str(backup_dir))
        return result

    @synchronised
    def close(self):
        self._sessions.clear()
        self._pending.clear()
        self._store.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
        