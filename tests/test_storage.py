"""State invariants, process locks, real-file transactions and injected I/O failures."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bansab.auth import hash_password
from bansab.errors import BansabError, DataError, LockError, PersistenceError
from bansab.models import Phone, Sale, User, empty_state, validate_state
from bansab import storage
from bansab.storage import DatasetLock, StateStore, decode_state, encode_state, inspect_backup, recover_backup


STAMP = "2026-11-30T12:00:00.000000+00:00"
USER_ID = "a" * 32
PHONE_ID = "b" * 32
SALE_ID = "c" * 32


def phone_record(*, status="Available", phone_id=PHONE_ID, imei="000000000000001"):
    return Phone(phone_id, imei, "Fictional", "Test Phone", "128 GB", "Gold",
                 Decimal("70.25"), Decimal("99.75"), status, STAMP, "recorded", "").to_dict()


def sale_record(phone, sale_id=SALE_ID):
    return Sale(sale_id, phone["id"], phone["imei"], phone["brand"], phone["model"],
                phone["storage"], phone["colour"], Decimal(phone["selling_price"]),
                Decimal(phone["purchase_price"]), USER_ID, "fixture.admin", STAMP).to_dict()


class StorageSafety(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # A fictional fixture created in memory only; no production credential.
        cls.fixture_password = hash_password("Fictional storage test passphrase")

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.path = Path(self.tmp.name) / "state.json"
        self.store = StateStore(self.path)
        self.baseline = empty_state()
        self.baseline["users"] = [User(USER_ID, "fixture.admin", "Fictional Administrator", "Administrator",
                                       True, deepcopy(self.fixture_password), False, 1, STAMP).to_dict()]
        self.store.commit(self.baseline)
        self.initial_bytes = self.path.read_bytes()

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def changed_state(self):
        candidate = deepcopy(self.baseline)
        candidate["phones"].append(phone_record())
        return candidate

    def assert_previous_state_preserved(self):
        self.assertEqual(self.path.read_bytes(), self.initial_bytes)
        self.assertEqual(self.store.snapshot(), self.baseline)
        self.assertEqual(list(Path(self.tmp.name).glob(".*.tmp")), [])

    def test_round_trip_preserves_leading_zero_imei_and_decimal_strings(self):
        candidate = self.changed_state()
        self.store.commit(candidate)
        disk = decode_state(self.path.read_bytes())
        self.assertEqual(disk["phones"][0]["imei"], "000000000000001")
        self.assertIsInstance(disk["phones"][0]["selling_price"], str)
        self.assertEqual(disk["phones"][0]["selling_price"], "99.75")
        self.store.close()
        self.store = StateStore(self.path)
        self.assertEqual(self.store.snapshot(), candidate)

    def test_snapshot_and_committed_candidate_do_not_alias_live_state(self):
        candidate = self.changed_state()
        self.store.commit(candidate)
        candidate["phones"][0]["brand"] = "Mutated caller"
        snapshot = self.store.snapshot()
        snapshot["phones"].clear()
        self.assertEqual(self.store.snapshot()["phones"][0]["brand"], "Fictional")
        self.assertEqual(decode_state(self.path.read_bytes()), self.store.snapshot())

    def test_complete_state_validation_rejects_broken_relationships(self):
        sold = self.changed_state()
        sold["phones"][0]["status"] = "Sold"
        sold["sales"] = [sale_record(sold["phones"][0])]
        validate_state(sold)
        mutations = {
            "empty_users": lambda s: s["users"].clear(),
            "disabled_last_admin": lambda s: s["users"][0].update(active=False),
            "invalid_role": lambda s: s["users"][0].update(role="Owner"),
            "incomplete_hash": lambda s: s["users"][0]["password"].pop("iterations"),
            "weak_work_factor": lambda s: s["users"][0]["password"].update(iterations=599999),
            "duplicate_user": lambda s: s["users"].append(deepcopy(s["users"][0])),
            "duplicate_phone_id": lambda s: s["phones"].append(deepcopy(s["phones"][0])),
            "duplicate_imei_across_statuses": lambda s: s["phones"].append(phone_record(phone_id="d" * 32)),
            "sold_without_sale": lambda s: s["sales"].clear(),
            "available_with_sale": lambda s: s["phones"][0].update(status="Available"),
            "duplicate_sale": lambda s: s["sales"].append(deepcopy(s["sales"][0])),
            "second_sale_same_phone": lambda s: s["sales"].append(sale_record(s["phones"][0], "e" * 32)),
            "unknown_seller": lambda s: s["sales"][0].update(seller_id="d" * 32),
            "unknown_phone": lambda s: s["sales"][0].update(phone_id="d" * 32),
            "changed_immutable_snapshot": lambda s: s["sales"][0].update(selling_price="100.00"),
            "sale_before_added": lambda s: s["sales"][0].update(sold_at="2026-11-29T12:00:00+00:00"),
            "timezone_naive": lambda s: s["sales"][0].update(sold_at="2026-11-30T12:00:00"),
            "non_utc_timestamp": lambda s: s["sales"][0].update(sold_at="2026-11-30T12:00:00+01:00"),
            "numeric_imei": lambda s: s["phones"][0].update(imei=1),
            "numeric_price": lambda s: s["phones"][0].update(selling_price=99.75),
            "status_reversal_field": lambda s: s["phones"][0].update(status="Returned"),
            "quantity_field": lambda s: s["phones"][0].update(quantity=1),
            "bool_schema": lambda s: s.update(schema_version=True),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                invalid = deepcopy(sold)
                mutate(invalid)
                with self.assertRaises(DataError):
                    validate_state(invalid)

    def test_json_parser_refuses_duplicate_keys_nan_and_invalid_encoding(self):
        for payload in [b'{"schema_version": 1, "schema_version": 2}', b'{"value": NaN}',
                        b'{"value": Infinity}', b'\xff', b'{broken', b'[]']:
            with self.subTest(payload=payload):
                with self.assertRaises(DataError):
                    decode_state(payload)

    def test_incompatible_schema_is_refused_without_overwrite(self):
        invalid = deepcopy(self.baseline)
        invalid["schema_version"] = 999
        self.store.close()
        payload = json.dumps(invalid).encode()
        self.path.write_bytes(payload)
        with self.assertRaisesRegex(DataError, "incompatible"):
            StateStore(self.path)
        self.assertEqual(self.path.read_bytes(), payload)

    def test_corrupt_open_releases_lock_and_does_not_bootstrap(self):
        self.store.close()
        self.path.write_bytes(b'{"users": ["sensitive-corrupt-value"]}')
        with self.assertRaises(DataError) as error:
            StateStore(self.path)
        self.assertNotIn("sensitive-corrupt-value", str(error.exception))
        self.assertEqual(self.path.read_bytes(), b'{"users": ["sensitive-corrupt-value"]}')
        with DatasetLock(self.path.with_name("." + self.path.name + ".lock")):
            pass

    def test_missing_state_with_prior_backup_evidence_blocks_setup(self):
        self.store.close()
        self.path.unlink()
        with self.assertRaisesRegex(DataError, "prior-data evidence"):
            StateStore(self.path)
        self.assertFalse(self.path.exists())

    def test_corrupt_legacy_users_prevent_first_admin_setup(self):
        separate = Path(self.tmp.name) / "legacy-area"
        separate.mkdir()
        (separate / "users.json").write_text("incomplete existing account material", encoding="utf-8")
        with self.assertRaisesRegex(DataError, "legacy user"):
            StateStore(separate / "release1.json")
        self.assertFalse((separate / "release1.json").exists())

    def test_initial_read_error_is_a_safe_application_error_and_unlocks(self):
        self.store.close()
        real_read = Path.read_bytes
        def read(path):
            if path.resolve() == self.path.resolve():
                raise PermissionError("private machine-specific detail")
            return real_read(path)
        with patch.object(Path, "read_bytes", read):
            with self.assertRaises(BansabError) as error:
                StateStore(self.path)
        self.assertNotIn("private machine-specific detail", str(error.exception))
        with DatasetLock(self.path.with_name("." + self.path.name + ".lock")):
            pass

    def test_second_instance_and_symlink_alias_cannot_acquire_dataset(self):
        with self.assertRaises(LockError):
            StateStore(self.path)
        alias = self.path.with_name("alias.json")
        try:
            alias.symlink_to(self.path)
        except (OSError, NotImplementedError):
            self.skipTest("This platform cannot create the symlink needed for alias locking test")
        with self.assertRaises(LockError):
            StateStore(alias)
        self.store.close()
        with StateStore(alias) as reopened:
            self.assertEqual(reopened.snapshot(), self.baseline)

    def test_real_cli_and_gui_processes_share_same_dataset_lock(self):
        root = Path(__file__).resolve().parents[1]
        for launcher in ("main.py", "gui.py"):
            with self.subTest(launcher=launcher):
                result = subprocess.run([sys.executable, str(root / launcher), "--data", str(self.path)],
                                        cwd=self.tmp.name, text=True, capture_output=True, timeout=15)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("open in another application", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
        self.assert_previous_state_preserved()

    def test_external_file_mutation_is_detected_before_write(self):
        changed_bytes = self.initial_bytes + b" "
        self.path.write_bytes(changed_bytes)
        with self.assertRaises(PersistenceError):
            self.store.commit(self.changed_state())
        self.assertEqual(self.path.read_bytes(), changed_bytes)
        self.assertEqual(self.store.snapshot(), self.baseline)

    def test_mandatory_backup_failure_prevents_commit(self):
        with patch("bansab.storage._atomic_aux", side_effect=OSError("backup disk full")):
            with self.assertRaises(PersistenceError):
                self.store.commit(self.changed_state())
        self.assert_previous_state_preserved()

    def test_mandatory_backup_verification_failure_prevents_commit(self):
        real_aux = storage._atomic_aux
        def corrupt_backup(path, payload):
            real_aux(path, payload)
            if path == self.store.backup_path:
                path.write_bytes(b"corrupted by test injection")
        with patch("bansab.storage._atomic_aux", side_effect=corrupt_backup):
            with self.assertRaises(PersistenceError):
                self.store.commit(self.changed_state())
        self.assert_previous_state_preserved()

    def test_temporary_write_failure_leaves_disk_and_memory_unchanged(self):
        real_prepare = storage._prepare_temp
        def fail_main(path, payload):
            if path.resolve() == self.path.resolve():
                raise OSError("injected write failure")
            return real_prepare(path, payload)
        with patch("bansab.storage._prepare_temp", side_effect=fail_main):
            with self.assertRaises(PersistenceError):
                self.store.commit(self.changed_state())
        self.assert_previous_state_preserved()

    def test_fsync_failure_cleans_temporary_files_and_does_not_commit(self):
        with patch("bansab.storage.os.fsync", side_effect=OSError("injected sync failure")):
            with self.assertRaises(PersistenceError):
                self.store.commit(self.changed_state())
        self.assert_previous_state_preserved()

    def test_authoritative_replace_failure_preserves_valid_previous_dataset(self):
        real_replace = os.replace
        def fail_main(source, target):
            if Path(target).resolve() == self.path.resolve():
                raise PermissionError("injected replace failure")
            return real_replace(source, target)
        with patch("bansab.storage.os.replace", side_effect=fail_main):
            with self.assertRaises(PersistenceError):
                self.store.commit(self.changed_state())
        self.assert_previous_state_preserved()
        self.assertEqual(decode_state(self.store.backup_path.read_bytes()), self.baseline)

    def test_postcommit_directory_sync_warning_keeps_success_and_memory_consistent(self):
        candidate = self.changed_state()
        with patch("bansab.storage._sync_directory", side_effect=OSError("post-commit sync failure")):
            self.store.commit(candidate)
        self.assertEqual(self.store.snapshot(), candidate)
        self.assertEqual(decode_state(self.path.read_bytes()), candidate)
        self.assertTrue(self.store.warnings)
        self.assertIn("Saved successfully", self.store.warnings[0])

    def test_post_backup_cleanup_failure_does_not_turn_commit_into_failure(self):
        candidate = self.changed_state()
        with patch.object(Path, "unlink", side_effect=OSError("optional cleanup unavailable")):
            self.store.commit(candidate)
        self.assertEqual(self.store.snapshot(), candidate)
        self.assertEqual(decode_state(self.path.read_bytes()), candidate)

    def test_last_valid_backup_is_previous_state_and_manual_backup_is_current(self):
        candidate = self.changed_state()
        self.store.commit(candidate)
        self.assertEqual(decode_state(self.store.backup_path.read_bytes()), self.baseline)
        backup = self.store.create_backup()
        self.assertEqual(decode_state(backup.read_bytes()), candidate)
        self.assertEqual(inspect_backup(backup), {"valid": True, "phones": 1, "sales": 0,
                                                "users": 1, "schema_version": 1})

    def test_recovery_previews_validates_preserves_corrupt_original_and_requires_confirmation(self):
        backup = self.store.create_backup()
        self.store.close()
        corrupt = b"unreadable original retained verbatim"
        self.path.write_bytes(corrupt)
        preview = recover_backup(self.path, backup)
        self.assertFalse(preview["applied"])
        self.assertEqual(self.path.read_bytes(), corrupt)
        result = recover_backup(self.path, backup, confirmed=True)
        self.assertTrue(result["applied"])
        self.assertEqual(Path(result["preserved_path"]).read_bytes(), corrupt)
        self.assertEqual(decode_state(self.path.read_bytes()), self.baseline)
        self.store = StateStore(self.path)
        self.assertFalse(self.store.needs_setup)

    def test_recovery_refuses_invalid_backup_and_active_lock(self):
        backup = self.store.create_backup()
        with self.assertRaises(LockError):
            recover_backup(self.path, backup, confirmed=True)
        self.store.close()
        invalid = Path(self.tmp.name) / "invalid-backup.json"
        invalid.write_bytes(b"[]")
        with self.assertRaises(DataError):
            recover_backup(self.path, invalid, confirmed=True)
        self.assertEqual(self.path.read_bytes(), self.initial_bytes)

    def test_recovery_postcommit_warning_reports_applied(self):
        backup = self.store.create_backup()
        self.store.close()
        self.path.write_bytes(b"broken")
        with patch("bansab.storage._sync_directory", side_effect=OSError("unavailable sync")):
            result = recover_backup(self.path, backup, confirmed=True)
        self.assertTrue(result["applied"])
        self.assertIn("Recovery committed", result["warning"])
        self.assertEqual(decode_state(self.path.read_bytes()), self.baseline)

    def test_closed_store_is_unusable_and_lock_release_is_idempotent(self):
        self.store.close()
        self.store.close()
        with self.assertRaises(PersistenceError):
            self.store.snapshot()
        with StateStore(self.path) as reopened:
            self.assertEqual(reopened.snapshot(), self.baseline)


if __name__ == "__main__":
    unittest.main()
