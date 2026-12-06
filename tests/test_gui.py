"""Real Tk widget journeys using the production AppService.

Run under a working display (including a virtual/dummy X server). No fake
manager substitutes for shared service rules. A missing display is reported as
a skipped class, never as GUI validation.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from gui import BansabApp
from bansab.services import AppService

ADMIN_PASS = "fictional administrator test passphrase"
STAFF_PASS = "fictional temporary salesperson passphrase"
CHANGED_PASS = "fictional changed salesperson passphrase"


class TestDialogs:
    __test__ = False

    def __init__(self):
        self.answers = []
        self.confirmations = []
        self.information = []
        self.errors = []
        self.file_path = ""

    def confirm(self, title, text):
        self.confirmations.append((title, text))
        return self.answers.pop(0) if self.answers else False

    def info(self, title, text):
        self.information.append((title, text))

    def error(self, title, text):
        self.errors.append((title, text))

    def open_file(self, title):
        return self.file_path


class GuiJourneys(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            root = tk.Tk()
            root.update()
            root.destroy()
        except tk.TclError as exc:
            raise unittest.SkipTest(f"Tk display unavailable: {exc}")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="bansab-gui-test-")
        self.path = Path(self.temp.name) / "state.json"
        self.service = AppService(self.path)
        self.root = tk.Tk()
        self.dialogs = TestDialogs()
        self.app = BansabApp(self.root, self.service, dialogs=self.dialogs)
        self.root.update()
        self.tk_errors = []
        self.root.report_callback_exception = lambda kind, error, trace: self.tk_errors.append(error)

    def tearDown(self):
        try:
            self.app.close()
        finally:
            self.temp.cleanup()
        self.assertEqual(self.tk_errors, [], "Tk callbacks raised unexpected exceptions")

    def fill(self, **fields):
        for key, value in fields.items():
            widget = self.app.widgets[key]
            widget.delete(0, "end")
            widget.insert(0, value)

    def click(self, key):
        self.app.widgets[key].invoke()
        self.root.update()

    def setup_admin(self):
        self.click("get_started")
        self.fill(full_name="Fictional Test Administrator", username="test.admin",
                  password=ADMIN_PASS, confirm_password=ADMIN_PASS)
        self.click("submit_login")
        self.assertEqual(self.app.view_name, "dashboard")
        self.assertFalse(self.dialogs.errors)

    def add_phone(self, *, imei="012345678901234", cost="200000.00", price="250000.00"):
        self.app.show_phone_form()
        self.fill(imei=imei, brand="Fictional", model="Model One", storage="128 GB",
                  colour="Navy", purchase_price=cost, selling_price=price, notes="Fictional fixture")
        self.click("save_phone")

    def select(self, tree_key, record_id=None):
        tree = self.app.widgets[tree_key]
        record_id = record_id or tree.get_children()[0]
        tree.selection_set(record_id)
        tree.focus(record_id)
        tree.event_generate("<<TreeviewSelect>>")
        self.root.update()
        return record_id

    def login(self, username, password):
        self.fill(username=username, password=password)
        self.click("submit_login")

    def test_first_run_setup_masked_password_and_logout_clears_views(self):
        self.click("get_started")
        self.assertEqual(self.app.view_name, "setup")
        self.assertEqual(self.app.widgets["password"].cget("show"), "*")
        self.fill(full_name="Fictional Administrator", username="test.admin",
                  password=ADMIN_PASS, confirm_password=ADMIN_PASS)
        self.click("submit_login")
        self.assertEqual(self.app.view_name, "dashboard")
        self.assertIn("nav_accounts", self.app.widgets)
        self.click("logout")
        self.assertEqual(self.app.view_name, "login")
        self.assertIsNone(self.app.session)
        self.assertIsNone(self.app.user)
        self.assertFalse(self.app.inventory_rows)
        self.assertNotIn("metric_3", self.app.widgets)
        self.assertNotIn("nav_accounts", self.app.widgets)
        self.assertEqual(self.app.widgets["password"].get(), "")

    def test_actual_phone_form_validation_edit_and_delete_confirmation(self):
        self.setup_admin()
        self.app.show_phone_form()
        self.fill(imei="123", brand="Fictional", model="One", storage="128 GB",
                  colour="Gold", purchase_price="200", selling_price="300")
        self.click("save_phone")
        self.assertTrue(self.dialogs.errors)
        self.assertEqual(self.app.view_name, "phone_form")
        self.fill(imei="012345678901234")
        self.click("save_phone")
        self.assertEqual(self.app.view_name, "inventory")
        record_id = self.select("inventory_table")
        self.click("edit_phone")
        self.fill(imei="012345678901235", colour="Black")
        self.click("save_phone")
        self.assertEqual(list(self.app.inventory_rows), [record_id])
        self.assertEqual(self.app.inventory_rows[record_id]["imei"], "012345678901235")
        self.select("inventory_table")
        self.dialogs.answers.append(False)
        self.click("delete_phone")
        self.assertEqual(len(self.service.list_phones(self.app.session)), 1)
        self.dialogs.answers.append(True)
        self.click("delete_phone")
        self.assertEqual(len(self.service.list_phones(self.app.session)), 0)

    def test_below_cost_form_requires_confirmation(self):
        self.setup_admin()
        self.dialogs.answers.append(False)
        self.add_phone(cost="300000", price="250000")
        self.assertEqual(self.app.view_name, "phone_form")
        self.assertEqual(self.service.list_phones(self.app.session), [])
        self.dialogs.answers.append(True)
        self.click("save_phone")
        self.assertEqual(self.app.view_name, "inventory")
        self.assertEqual(len(self.service.list_phones(self.app.session)), 1)
        self.assertEqual(len(self.dialogs.confirmations), 2)

    def test_sale_selection_cancel_confirm_and_sold_protection(self):
        self.setup_admin()
        self.add_phone()
        self.click("nav_record_sale")
        self.assertIn("disabled", self.app.widgets["confirm_sale"].state())
        self.select("sale_table")
        self.dialogs.answers.append(False)
        self.click("confirm_sale")
        self.assertEqual(self.service.sales_history(self.app.session), [])
        self.assertEqual(self.service.list_phones(self.app.session)[0]["status"], "Available")
        self.dialogs.answers.append(True)
        self.click("confirm_sale")
        self.assertEqual(len(self.service.sales_history(self.app.session)), 1)
        self.assertEqual(self.service.list_phones(self.app.session)[0]["status"], "Sold")
        self.assertEqual(self.app.widgets["sale_table"].get_children(), ())
        self.assertIn("012345678901234", self.dialogs.confirmations[-1][1])
        self.assertIn("250,000.00", self.dialogs.confirmations[-1][1])
        self.app.show_inventory(status="Sold")
        self.select("inventory_table")
        for key in ("sell_phone", "edit_phone", "delete_phone"):
            self.assertIn("disabled", self.app.widgets[key].state())
        sale = self.service.sales_history(self.app.session)[0]
        self.assertIn(sale["id"], self.dialogs.information[-1][1])
        self.click("phone_details")
        self.assertIn(sale["id"], self.dialogs.information[-1][1])
        self.assertIn("Realised gross profit", self.dialogs.information[-1][1])
        self.click("nav_reports")
        self.select("history_table")
        self.click("transaction_details")
        self.assertIn(sale["id"], self.dialogs.information[-1][1])
        self.assertIn("Gross profit", self.dialogs.information[-1][1])

    def test_failed_save_shows_error_and_never_success(self):
        self.setup_admin()
        self.add_phone()
        self.app.show_record_sale()
        self.select("sale_table")
        self.dialogs.answers.append(True)
        replace = os.replace
        def fail_authoritative_replace(source, destination):
            if Path(destination).resolve() == self.path.resolve():
                raise OSError("Injected write failure")
            return replace(source, destination)

        with patch("bansab.storage.os.replace", side_effect=fail_authoritative_replace):
            self.click("confirm_sale")

        self.assertTrue(self.dialogs.errors)
        self.assertFalse(any(title == "Sale completed" for title, _ in self.dialogs.information))
        self.assertEqual(self.service.sales_history(self.app.session), [])
        self.assertEqual(self.service.list_phones(self.app.session)[0]["status"], "Available")

    def test_post_commit_sync_notice_still_reports_a_successful_sale(self):
        self.setup_admin()
        self.add_phone()
        self.app.show_record_sale()
        self.select("sale_table")
        self.dialogs.answers.append(True)
        with patch("bansab.storage._sync_directory", side_effect=OSError("Injected sync warning")):
            self.click("confirm_sale")
        self.assertFalse(self.dialogs.errors)
        self.assertEqual(len(self.service.sales_history(self.app.session)), 1)
        self.assertTrue(any(title == "Saved with a notice" for title, _ in self.dialogs.information))
        self.assertTrue(any(title == "Sale completed" for title, _ in self.dialogs.information))

    def test_changed_price_requires_a_new_confirmation(self):
        self.setup_admin()
        self.add_phone()
        self.app.show_record_sale()
        phone_id = self.select("sale_table")
        def price_changes_during_confirmation(title, message):
            self.service.edit_phone(self.app.session, phone_id, {
                "imei": "012345678901234", "brand": "Fictional", "model": "Model One",
                "storage": "128 GB", "colour": "Navy", "purchase_price": "200000.00",
                "selling_price": "260000.00", "notes": "Fictional fixture"
            })
            return True
        self.dialogs.confirm = price_changes_during_confirmation
        self.click("confirm_sale")
        self.assertTrue(self.dialogs.errors)
        self.assertEqual(self.service.sales_history(self.app.session), [])
        self.assertFalse(any(title == "Sale completed" for title, _ in self.dialogs.information))

    def test_create_salesperson_forced_change_and_financial_redaction(self):
        self.setup_admin()
        self.add_phone()
        self.click("nav_accounts")
        self.click("create_account")
        self.fill(account_full_name="Fictional Salesperson", account_username="test.seller",
                  account_password=STAFF_PASS, account_confirm=STAFF_PASS)
        self.click("save_account")
        self.click("logout")
        self.login("test.seller", STAFF_PASS)
        self.assertEqual(self.app.view_name, "password")
        self.assertNotIn("nav_inventory", self.app.widgets)
        self.fill(old_password=STAFF_PASS, new_password=CHANGED_PASS, confirm_password=CHANGED_PASS)
        self.click("save_password")
        self.assertEqual(self.app.view_name, "dashboard")
        self.assertNotIn("nav_accounts", self.app.widgets)
        self.assertNotIn("metric_3", self.app.widgets)
        self.click("nav_inventory")
        self.assertNotIn("purchase_price", self.app.widgets["inventory_table"]["columns"])
        self.assertNotIn("add_phone", self.app.widgets)
        self.assertTrue(all("purchase_price" not in row for row in self.app.inventory_rows.values()))
        self.select("inventory_table")
        self.dialogs.answers.append(True)
        self.click("sell_phone")
        self.click("nav_reports")
        self.assertNotIn("yearly", self.app.widgets["period"]["values"])
        self.assertNotIn("purchase_price", self.app.widgets["history_table"]["columns"])
        self.assertNotIn("gross_profit", self.app.widgets["history_table"]["columns"])
        self.assertNotIn("Gross profit", self.app.widgets["report_summary"].cget("text"))
        self.select("history_table")
        self.click("transaction_details")
        self.assertNotIn("Gross profit", self.dialogs.information[-1][1])
        self.assertNotIn("Recorded cost", self.dialogs.information[-1][1])
        self.app.show_inventory(status="Sold")
        self.assertNotIn("selling_price", self.app.widgets["inventory_table"]["columns"])
        self.assertNotIn("purchase_price", self.app.widgets["inventory_table"]["columns"])
        self.app._run(self.app.show_accounts)
        self.assertTrue(self.dialogs.errors)
        self.assertEqual(self.app.view_name, "inventory")

    def test_account_disable_reactivate_and_password_reset_widgets(self):
        self.setup_admin()
        user = self.service.create_salesperson(self.app.session, "test.seller", STAFF_PASS, "Fictional Salesperson")
        self.app.show_accounts()
        self.select("accounts_table", user["id"])
        self.dialogs.answers.append(True)
        self.click("toggle_account")
        self.assertFalse(self.app.account_rows[user["id"]]["active"])
        self.select("accounts_table", user["id"])
        self.dialogs.answers.append(True)
        self.click("toggle_account")
        self.assertTrue(self.app.account_rows[user["id"]]["active"])
        self.select("accounts_table", user["id"])
        self.click("reset_account")
        self.fill(account_password=CHANGED_PASS, account_confirm=CHANGED_PASS)
        self.click("save_account")
        self.assertTrue(self.app.account_rows[user["id"]]["must_change_password"])
        self.click("logout")
        self.login("test.seller", CHANGED_PASS)
        self.assertEqual(self.app.view_name, "password")

    def test_settings_backup_and_migration_preview_cancel_apply(self):
        self.setup_admin()
        legacy = Path(self.temp.name) / "fictional_legacy.json"
        legacy.write_text(json.dumps([{
            "sku": "FIXTURE-ONLY", "category": "phone", "quantity": 1,
            "imei": "012345678901234", "brand": "Fictional", "model": "One",
            "storage": "128 GB", "colour": "Gold", "purchase_cost": "200000.00",
            "selling_price": "150000.00"
        }]), encoding="utf-8")
        self.click("nav_settings")
        self.fill(business_timezone="+02:00", low_stock_threshold="3")
        self.click("save_settings")
        self.assertEqual(self.service.get_settings(self.app.session)["business_timezone"], "+02:00")
        self.click("create_backup")
        self.assertTrue(self.app.widgets["backup_table"].get_children())
        self.select("backup_table")
        self.click("validate_backup")
        self.assertIn("Valid: True", self.dialogs.information[-1][1])
        self.app.widgets["settings_tabs"].select(2)
        self.fill(migration_source=str(legacy))
        self.click("preview_migration")
        self.assertIn("Imported: 1", self.app.widgets["migration_output"].get("1.0", "end"))
        self.assertEqual(self.service.list_phones(self.app.session), [])
        self.dialogs.answers.append(False)
        self.click("apply_migration")
        self.assertEqual(self.service.list_phones(self.app.session), [])
        self.dialogs.answers.append(True)
        self.click("apply_migration")
        self.assertEqual(len(self.service.list_phones(self.app.session)), 1)
        self.assertIn("negative gross profit", self.dialogs.confirmations[-1][1])
        self.assertTrue(legacy.exists())

    def test_layout_at_laptop_sizes_and_no_out_of_bounds_primary_controls(self):
        # Actual geometry is checked after layout; visual inspection remains separate.
        for width, height in [(1180, 740), (1024, 768), (960, 640)]:
            self.root.geometry(f"{width}x{height}")
            self.root.update()
            button = self.app.widgets["get_started"]
            self.assertGreater(button.winfo_width(), 80)
            self.assertLessEqual(button.winfo_rootx() + button.winfo_width(), self.root.winfo_rootx() + self.root.winfo_width())
            self.assertLessEqual(button.winfo_rooty() + button.winfo_height(), self.root.winfo_rooty() + self.root.winfo_height())
        self.setup_admin()
        self.add_phone(cost="2000000.00", price="3500000.00")
        phone = self.service.list_phones(self.app.session)[0]
        quote = self.service.prepare_sale(self.app.session, phone["id"])
        self.service.complete_sale(self.app.session, quote["confirmation_token"], confirmed=True)
        self.app.show_dashboard()
        for width, height in [(1366, 768), (1000, 650), (960, 640)]:
            self.root.geometry(f"{width}x{height}")
            self.root.update()
            for index in range(4):
                for key in (f"metric_{index}", f"metric_title_{index}"):
                    widget = self.app.widgets[key]
                    self.assertGreaterEqual(widget.winfo_width(), widget.winfo_reqwidth())
                    self.assertLessEqual(widget.winfo_rootx() + widget.winfo_width(),
                                         self.app.content.winfo_rootx() + self.app.content.winfo_width())
        for method in [self.app.show_inventory, self.app.show_record_sale, self.app.show_phone_form,
                       self.app.show_reports, self.app.show_accounts, self.app.show_settings]:
            method()
            self.root.update()
            for key in ["logout", "nav_inventory"]:
                button = self.app.widgets[key]
                self.assertGreater(button.winfo_height(), 20)
                self.assertLessEqual(button.winfo_rooty() + button.winfo_height(), self.root.winfo_rooty() + self.root.winfo_height())
        self.assertFalse(self.dialogs.errors)


if __name__ == "__main__":
    unittest.main(verbosity=2)
