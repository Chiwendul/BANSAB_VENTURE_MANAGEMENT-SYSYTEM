"""Scripted CLI journeys against the real service and temporary JSON datasets."""
from __future__ import annotations

import json
import io
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import warnings

from main import BansabCLI, clear_terminal, hidden_password, main
from bansab.errors import BansabError, PersistenceError
from bansab.services import AppService


ADMIN_PASSWORD = "Fictional admin passphrase 64"
TEMP_PASSWORD = "Fictional temporary passphrase 64"
SELLER_PASSWORD = "Fictional salesperson passphrase 64"
NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
IMEI_ONE = "000000000000001"
IMEI_TWO = "000000000000002"


def fields(imei=IMEI_ONE, **updates):
    result = {"imei": imei, "brand": "Fictional", "model": "Demo Phone", "storage": "128 GB",
              "colour": "Navy", "purchase_price": "80000.00", "selling_price": "100000.00",
              "notes": "Fictional automated test record"}
    result.update(updates)
    return result


class ScriptedIO:
    def __init__(self, answers=(), passwords=()):
        self.answers = list(answers)
        self.passwords = list(passwords)
        self.messages = []
        self.prompts = []

    def input(self, prompt):
        self.prompts.append(prompt)
        if not self.answers:
            raise EOFError
        return self.answers.pop(0)

    def password(self, prompt):
        self.prompts.append(prompt)
        if not self.passwords:
            raise AssertionError("CLI requested an unexpected password")
        return self.passwords.pop(0)

    @property
    def text(self):
        return "\n".join(self.messages)

    def app(self, service):
        return BansabCLI(service, input_fn=self.input, password_fn=self.password,
                         output_fn=self.messages.append)


class CLIJourneys(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.path = Path(self.tmp.name) / "state.json"
        self.service = AppService(self.path, clock=lambda: NOW)
        self.admin = None

    def tearDown(self):
        self.service.close()
        self.tmp.cleanup()

    def bootstrap(self):
        self.service.setup_admin("admin", ADMIN_PASSWORD, "Fictional Administrator")
        self.admin = self.service.login("admin", ADMIN_PASSWORD)

    def run_script(self, answers, passwords):
        io = ScriptedIO(answers, passwords)
        app = io.app(self.service)
        self.assertEqual(app.run(), 0)
        self.assertIsNone(app.session)
        self.assertEqual(io.answers, [], "Unconsumed input indicates an incomplete journey")
        self.assertEqual(io.passwords, [], "Unconsumed password indicates an incomplete journey")
        return io

    def test_first_run_setup_login_logout_preserves_password_spaces(self):
        password = "  A long private passphrase  "
        io = self.run_script(
            ["Fictional CLI Admin", "cli.admin", "cli.admin", "l", ""],
            [password, password, password],
        )
        self.assertIn("Administrator account saved", io.text)
        self.assertIn("Signed out", io.text)
        self.assertNotIn(password, io.text)
        self.assertFalse(self.service.needs_setup)
        token = self.service.login("cli.admin", password)
        self.assertEqual(self.service.current_user(token)["role"], "Administrator")
        self.assertNotIn(password, self.path.read_text())

    def test_admin_add_cancel_sell_reports_restart(self):
        self.bootstrap()
        io = self.run_script(
            ["admin", "8", IMEI_ONE, "Fictional", "Demo Phone", "128 GB", "Navy",
             "80000", "100000", "Fictional fixture", "4", "Fictional", IMEI_ONE, "no",
             "4", "Fictional", IMEI_ONE, "yes", "5", "", "6", "2", "2026-11", "", "7", "0"],
            [ADMIN_PASSWORD],
        )
        self.assertIn("Sale cancelled. Inventory is unchanged.", io.text)
        self.assertEqual(io.text.count("SALE SAVED"), 1)
        self.assertIn("Gross profit: NGN 20,000.00", io.text)
        self.assertIn("Out of stock", io.text)
        sales = self.service.sales_history(self.admin)
        self.assertEqual(len(sales), 1)
        self.assertEqual(sales[0]["imei"], IMEI_ONE)
        self.service.close()
        self.service = AppService(self.path, clock=lambda: NOW)
        self.admin = self.service.login("admin", ADMIN_PASSWORD)
        self.assertEqual(self.service.get_phone(self.admin, IMEI_ONE)["status"], "Sold")
        self.assertEqual(len(self.service.sales_history(self.admin)), 1)

    def test_salesperson_journey_forced_change_redaction_and_hidden_menu_denials(self):
        self.bootstrap()
        self.service.create_salesperson(self.admin, "clerk", TEMP_PASSWORD, "Fictional Clerk")
        self.service.add_phone(self.admin, fields())
        admin_phone = self.service.add_phone(self.admin, fields(IMEI_TWO, selling_price="777777.77"))
        quote = self.service.prepare_sale(self.admin, admin_phone["id"])
        admin_sale = self.service.complete_sale(self.admin, quote["confirmation_token"], confirmed=True)
        io = self.run_script(
            ["clerk", "1", "8", "11", "12", "13", "6", "3", "2026", "4", "", IMEI_ONE,
             "yes", "5", "3", "", "6", "2", "2026-11", "l", ""],
            [TEMP_PASSWORD, TEMP_PASSWORD, SELLER_PASSWORD, SELLER_PASSWORD],
        )
        self.assertIn("You must change your passphrase", io.text)
        self.assertGreaterEqual(io.text.count("Error:"), 5)
        self.assertIn("Your sales only", io.text)
        self.assertNotIn("Purchase price:", io.text)
        self.assertNotIn("Gross profit", io.text)
        self.assertNotIn("Cost of phones sold", io.text)
        self.assertNotIn("777,777.77", io.text)
        self.assertNotIn(admin_sale["id"], io.text)
        self.assertNotIn("password_hash", io.text)
        self.assertNotIn("salt", io.text)
        self.assertNotIn(TEMP_PASSWORD, io.text)
        seller = self.service.login("clerk", SELLER_PASSWORD)
        own = self.service.sales_history(seller)
        self.assertEqual(len(own), 1)
        self.assertEqual(own[0]["imei"], IMEI_ONE)
        self.assertEqual(len(self.service.sales_history(self.admin)), 2)

    def test_edit_below_cost_confirmations_and_delete_cancellation(self):
        self.bootstrap()
        phone = self.service.add_phone(self.admin, fields())
        blanks = ["", "", "", "", "", "", "75000", ""]
        io = ScriptedIO([IMEI_ONE, *blanks, "no", IMEI_ONE, *blanks, "yes",
                         IMEI_ONE, "no", IMEI_ONE, "yes"])
        app = io.app(self.service)
        app.session = self.admin
        app.edit_phone()
        unchanged = self.service.get_phone(self.admin, IMEI_ONE)
        self.assertEqual(str(unchanged["selling_price"]), "100000.00")
        app.edit_phone()
        edited = self.service.get_phone(self.admin, IMEI_ONE)
        self.assertEqual(edited["id"], phone["id"])
        self.assertEqual(str(edited["selling_price"]), "75000.00")
        app.delete_phone()
        self.assertEqual(len(self.service.list_phones(self.admin)), 1)
        app.delete_phone()
        self.assertEqual(self.service.list_phones(self.admin), [])
        self.assertIn("Warning:", io.text)
        self.assertIn("Phone change cancelled", io.text)
        self.assertIn("Deletion cancelled", io.text)
        self.assertEqual(io.answers, [])

    def test_account_lifecycle_reset_force_change_and_own_password_change(self):
        self.bootstrap()
        reset_password = "Fictional replacement temporary passphrase"
        final_password = "Fictional second private passphrase"
        io = self.run_script(
            ["admin", "11", "1", "Fictional Clerk", "clerk", "11", "2", "clerk", "yes",
             "11", "3", "clerk", "yes", "11", "4", "clerk", "yes", "l", "clerk", "1",
             "p", "l", ""],
            [ADMIN_PASSWORD, TEMP_PASSWORD, TEMP_PASSWORD, reset_password, reset_password,
             reset_password, reset_password, SELLER_PASSWORD, SELLER_PASSWORD,
             SELLER_PASSWORD, final_password, final_password],
        )
        self.assertIn("Account status saved", io.text)
        self.assertIn("Passphrase reset", io.text)
        seller = self.service.login("clerk", final_password)
        user = self.service.current_user(seller)
        self.assertTrue(user["active"])
        self.assertFalse(user["must_change_password"])
        self.assertNotIn(final_password, io.text)
        self.assertNotIn(reset_password, self.path.read_text())

    def test_settings_backup_create_list_and_validate(self):
        self.bootstrap()
        io = ScriptedIO(["1", "+02:00", "4", "2", "3"])
        app = io.app(self.service)
        app.session = self.admin
        app.settings()
        settings = self.service.get_settings(self.admin)
        self.assertEqual(settings["business_timezone"], "+02:00")
        self.assertEqual(settings["low_stock_threshold"], 4)
        app.settings()
        app.settings()
        backups = self.service.list_backups(self.admin)
        self.assertTrue(backups)
        io.answers.extend(["4", backups[0]["path"]])
        app.settings()
        self.assertIn("Validated backup created", io.text)
        self.assertIn("Backup valid: True", io.text)
        self.assertEqual(io.answers, [])

    def test_migration_preview_cancel_apply_and_repeat(self):
        self.bootstrap()
        source = Path(self.tmp.name) / "legacy-fixture.json"
        valid = fields()
        valid.update({"type": "phone", "quantity": 1, "status": "In stock"})
        rows = [valid, {"type": "accessory", "name": "Fictional case", "quantity": 1},
                {**fields(IMEI_TWO), "type": "phone", "quantity": 3, "imei": ""},
                {**fields("000000000000003"), "type": "phone", "quantity": 0, "status": "Sold"}]
        source.write_text(json.dumps(rows), encoding="utf-8")
        original = source.read_bytes()
        io = self.run_script(
            ["admin", "12", str(source), "no", "12", str(source), "yes", "12", str(source), "0"],
            [ADMIN_PASSWORD],
        )
        self.assertIn("Migration not applied", io.text)
        self.assertIn("Migration committed", io.text)
        self.assertIn("already applied", io.text)
        self.assertIn("Total: 4 | Importable: 1 | Excluded: 1 | Unresolved: 2", io.text)
        self.assertEqual(len(self.service.list_phones(self.admin)), 1)
        self.assertEqual(self.service.sales_history(self.admin), [])
        self.assertEqual(source.read_bytes(), original)

    def test_incorrect_login_does_not_open_workspace(self):
        self.bootstrap()
        io = self.run_script(["admin", ""], ["incorrect long password"])
        self.assertIn("Error:", io.text)
        self.assertNotIn("WORKSPACE", io.text)
        self.assertNotIn("DASHBOARD", io.text)
        self.assertNotIn("incorrect long password", io.text)

    def test_getpass_echo_fallback_is_refused(self):
        def unsafe_getpass(prompt):
            warnings.warn("Cannot control echo on the terminal.", __import__("getpass").GetPassWarning)
            raise AssertionError("An echoing read must never be reached")
        with patch("main.getpass.getpass", side_effect=unsafe_getpass):
            with self.assertRaisesRegex(BansabError, "interactive terminal"):
                hidden_password("Private password: ")

    def test_logout_invalidates_before_clearing_previous_role_output(self):
        self.bootstrap()
        scripted = ScriptedIO()
        cleared = []
        token = self.admin
        def clear_view():
            self.assertIsNone(app.session)
            with self.assertRaises(BansabError):
                self.service.current_user(token)
            cleared.append(scripted.text)
            scripted.messages.clear()
        app = BansabCLI(self.service, input_fn=scripted.input,
                        password_fn=scripted.password, output_fn=scripted.messages.append,
                        clear_fn=clear_view)
        app.session = token
        app.show_dashboard()
        self.assertIn("Gross profit", scripted.text)
        app.logout()
        self.assertEqual(len(cleared), 1)
        self.assertIn("Gross profit", cleared[0])
        self.assertNotIn("Gross profit", scripted.text)
        self.assertIn("Signed out", scripted.text)

    def test_invalidated_session_clears_role_view_before_next_login(self):
        self.bootstrap()
        scripted = ScriptedIO(["admin", "1", ""], [ADMIN_PASSWORD])
        stale_tokens, clears = [], []
        def read(prompt):
            answer = scripted.input(prompt)
            if prompt == "Choose: " and not stale_tokens:
                stale_tokens.append(app.session)
                self.service.change_password(self.admin, ADMIN_PASSWORD,
                                             "Fictional changed admin passphrase 75")
            return answer
        def clear_view():
            self.assertIsNone(app.session)
            with self.assertRaises(BansabError):
                self.service.current_user(stale_tokens[0])
            clears.append(scripted.text)
            scripted.messages.clear()
        app = BansabCLI(self.service, input_fn=read, password_fn=scripted.password,
                        output_fn=scripted.messages.append, clear_fn=clear_view)
        self.assertEqual(app.run(), 0)
        self.assertEqual(len(clears), 1)
        self.assertIn("Gross profit", clears[0])
        self.assertNotIn("Gross profit", scripted.text)
        self.assertIn("Your session has ended", scripted.text)
        self.assertEqual(scripted.answers, [])

    def test_terminal_clear_failure_cannot_keep_session_active(self):
        self.bootstrap()
        def unavailable():
            raise OSError("Terminal could not be cleared")
        scripted = ScriptedIO()
        app = BansabCLI(self.service, output_fn=scripted.messages.append, clear_fn=unavailable)
        app.session = self.admin
        app.logout()
        self.assertIsNone(app.session)
        with self.assertRaises(BansabError):
            self.service.current_user(self.admin)
        self.assertIn("Signed out", scripted.text)

    def test_terminal_clear_writes_escapes_only_to_a_capable_tty(self):
        redirected = io.StringIO()
        with patch("main._windows_clear_mode") as windows_mode:
            self.assertFalse(clear_terminal(redirected))
            windows_mode.assert_not_called()
        self.assertEqual(redirected.getvalue(), "")
        class Terminal(io.StringIO):
            def isatty(self):
                return True
        terminal = Terminal()
        with patch.dict(os.environ, {"TERM": "xterm"}), \
patch("main._windows_clear_mode", return_value="ansi"):            self.assertTrue(clear_terminal(terminal))
        self.assertIn("\033[2J", terminal.getvalue())
        self.assertIn("\033[3J", terminal.getvalue())
        if os.name != "nt":
            unsupported = Terminal()
            with patch.dict(os.environ, {"TERM": "dumb"}):
                self.assertFalse(clear_terminal(unsupported))
            self.assertEqual(unsupported.getvalue(), "")

    def test_sale_save_failure_shows_no_success_and_keeps_phone_available(self):
        self.bootstrap()
        self.service.add_phone(self.admin, fields())
        io = ScriptedIO(["", IMEI_ONE, "yes"])
        app = io.app(self.service)
        app.session = self.admin
        real_replace = os.replace
        def fail_state(source, target):
            if Path(target).resolve() == self.path.resolve():
                raise OSError("injected authoritative replace failure")
            return real_replace(source, target)
        with patch("bansab.storage.os.replace", side_effect=fail_state):
            with self.assertRaises(PersistenceError):
                app.record_sale()
        self.assertNotIn("SALE SAVED", io.text)
        self.assertEqual(self.service.get_phone(self.admin, IMEI_ONE)["status"], "Available")
        self.assertEqual(self.service.sales_history(self.admin), [])

    def test_postcommit_warning_reports_saved_sale_without_false_failure(self):
        self.bootstrap()
        self.service.add_phone(self.admin, fields())
        io = ScriptedIO(["", IMEI_ONE, "yes"])
        app = io.app(self.service)
        app.session = self.admin
        with patch("bansab.storage._sync_directory", side_effect=OSError("injected postcommit sync failure")):
            app.record_sale()
        self.assertIn("SALE SAVED", io.text)
        self.assertIn("Notice: Saved successfully", io.text)
        self.assertNotIn("Error:", io.text)
        self.assertEqual(self.service.get_phone(self.admin, IMEI_ONE)["status"], "Sold")
        self.assertEqual(len(self.service.sales_history(self.admin)), 1)

    def test_launcher_data_override_and_help(self):
        other = Path(self.tmp.name) / "other" / "state.json"
        with patch("builtins.input", return_value=""), patch("builtins.print"):
            self.assertEqual(main(["--data", str(other)]), 0)
        # Opening a second dataset must not initialise either one's users.
        self.assertTrue(self.service.needs_setup)
        with AppService(other) as service:
            self.assertTrue(service.needs_setup)
        launcher = Path(__file__).resolve().parents[1] / "main.py"
        result = subprocess.run([sys.executable, str(launcher), "--help"], cwd=self.tmp.name,
                                text=True, capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--data", result.stdout)


if __name__ == "__main__":
    unittest.main()
