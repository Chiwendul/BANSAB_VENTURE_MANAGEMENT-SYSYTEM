# AI Acknowledgement:
# ChatGPT was used to assist
# review indentaions errors, explanation of python concepts
# testing guidance, learning Git commands.

"""Interactive terminal menus. All business decisions belong to AppService."""
from __future__ import annotations

import argparse
import getpass
import os
import sys
import warnings
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from bansab.errors import BansabError, BelowCostConfirmationRequired, ValidationError
from bansab.core import AppService


def hidden_password(prompt: str) -> str:
    """Refuse getpass's echoing fallback when no secure terminal is available."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt)
        except getpass.GetPassWarning as exc:
            raise BansabError(
                "Secure password entry is unavailable. Use an interactive terminal; "
                "passwords cannot be supplied by redirected input."
            ) from exc


def money(value: Any) -> str:
    return f"NGN {Decimal(value):,.2f}"


def _windows_clear_mode(stream) -> str:
    """Enable VT when supported, otherwise clear the native console buffer.

    The existing standard-output handle belongs to Python and is not closed.
    Native buffer clearing cannot erase a terminal host's external transcripts.
    """
    import ctypes
    from ctypes import wintypes
    import msvcrt

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = wintypes.HANDLE(msvcrt.get_osfhandle(stream.fileno()))
    mode = wintypes.DWORD()
    if not kernel.GetConsoleMode(handle, ctypes.byref(mode)):
        return "unavailable"
    if kernel.SetConsoleMode(handle, wintypes.DWORD(mode.value | 0x0004)):
        return "ansi"  # ENABLE_VIRTUAL_TERMINAL_PROCESSING

    class Coord(ctypes.Structure):
        _fields_ = [("X", wintypes.SHORT), ("Y", wintypes.SHORT)]

    class SmallRect(ctypes.Structure):
        _fields_ = [(name, wintypes.SHORT) for name in ("Left", "Top", "Right", "Bottom")]

    class BufferInfo(ctypes.Structure):
        _fields_ = [("size", Coord), ("cursor", Coord), ("attributes", wintypes.WORD),
                    ("window", SmallRect), ("maximum", Coord)]

    info = BufferInfo()
    if not kernel.GetConsoleScreenBufferInfo(handle, ctypes.byref(info)):
        return "unavailable"
    cells = info.size.X * info.size.Y
    origin, written = Coord(0, 0), wintypes.DWORD()
    if cells <= 0 or not kernel.FillConsoleOutputCharacterW(
            handle, ctypes.c_wchar(" "), wintypes.DWORD(cells), origin, ctypes.byref(written)):
        return "unavailable"
    if not kernel.FillConsoleOutputAttribute(
            handle, wintypes.WORD(info.attributes), wintypes.DWORD(cells), origin, ctypes.byref(written)):
        return "unavailable"
    return "cleared" if kernel.SetConsoleCursorPosition(handle, origin) else "unavailable"


def clear_terminal(stream=None) -> bool:
    """Best-effort screen/scrollback clear; never write escapes to a pipe or file.

    Return whether a clear was attempted successfully, not an erasure guarantee.
    Terminal emulators may retain history or external logging independently.
    """
    stream = sys.stdout if stream is None else stream
    try:
        if not stream.isatty():
            return False
        stream.flush()
        if os.name == "nt":
            mode = _windows_clear_mode(stream)
            if mode != "ansi":
                return mode == "cleared"
        elif os.environ.get("TERM") == "dumb":
            return False
        stream.write("\033[2J\033[3J\033[H")  # Screen, saved scrollback, cursor home.
        stream.flush()
        return True
    except (AttributeError, ImportError, OSError, TypeError, ValueError):
        return False


class BansabCLI:
    """Thin menus with injectable input, output and no-echo password functions."""

    def __init__(self, service: AppService, *, input_fn: Callable | None = None,
                 output_fn: Callable | None = None, password_fn: Callable | None = None,
                 clear_fn: Callable | None = None):
        self.service = service
        self.input = input_fn or input
        self.output = output_fn or print
        self.password = password_fn or hidden_password
        # Custom output adapters own their view; tests can inject a matching clear.
        self.clear = clear_fn if clear_fn is not None else (
            clear_terminal if output_fn is None else lambda: False
        )
        self.session: str | None = None
        self.running = True

    def say(self, text: str = "") -> None:
        self.output(text)

    def saved(self, message: str) -> None:
        """Report the commit before any optional durability notices."""
        self.say(message)
        for notice in self.service.warnings:
            self.say(f"Notice: {notice}")

    def ask(self, prompt: str) -> str:
        return self.input(prompt).strip()

    def confirm(self, prompt: str) -> bool:
        return self.ask(f"{prompt} Type yes to confirm: ").casefold() == "yes"

    def user(self) -> dict:
        return self.service.current_user(self.session)

    def is_admin(self) -> bool:
        return self.user()["role"] == "Administrator"

    def new_password(self, label: str = "New passphrase") -> str:
        # Password whitespace is significant. Never strip, truncate or echo it.
        first = self.password(f"{label}: ")
        if first != self.password("Confirm passphrase: "):
            raise ValidationError("Passphrases do not match.")
        return first

    def run(self) -> int:
        self.say("BANSAB VENTURES")
        self.say("Phone Inventory and Sales Management System — Release 1")
        self.say("Manage smarter. Grow stronger.")
        try:
            while self.running:
                try:
                    if self.service.needs_setup:
                        self.setup()
                    elif self.session is None:
                        self.login()
                    elif self.user()["must_change_password"]:
                        self.say("You must change your passphrase before using this account.")
                        if self.ask("1 Change passphrase / 0 Log out: ") == "1":
                            self.change_password()
                        else:
                            self.logout()
                    else:
                        self.menu()
                except BansabError as exc:
                    self.say(f"Error: {exc}")
                    if self.session is not None:
                        try:
                            self.user()
                        except BansabError:
                            self._end_session()
                            self.say("Your session has ended. Please sign in again.")
        except (EOFError, KeyboardInterrupt):
            self.say("\nSession closed.")
        finally:
            if self.session is not None:
                try:
                    self._end_session()
                except BansabError:
                    pass
        return 0

    def setup(self) -> None:
        self.say("\nFIRST ADMINISTRATOR SETUP")
        self.say("Use 12–1024 characters; spaces and Unicode are preserved. Do not use only whitespace.")
        full_name = self.ask("Administrator full name (blank to exit): ")
        if not full_name:
            self.running = False
            return
        username = self.ask("Username (3–32 letters/digits/._-): ")
        password = self.new_password("Administrator passphrase")
        self.service.setup_admin(username, password, full_name)
        self.saved("Administrator account saved. Sign in with your new credentials.")

    def login(self) -> None:
        self.say("\nSIGN IN")
        username = self.ask("Username (blank to exit): ")
        if not username:
            self.running = False
            return
        self.session = self.service.login(username, self.password("Passphrase: "))
        user = self.user()
        self.say(f"Signed in as {user['full_name']} ({user['username']}) — {user['role']}.")
        if not user["must_change_password"]:
            self.show_dashboard()

    def _end_session(self) -> None:
        """Invalidate credentials before clearing the previous role's output."""
        try:
            if self.session is not None:
                self.service.logout(self.session)
        finally:
            self.session = None
            try:
                self.clear()
            except (OSError, ValueError):
                pass  # A terminal failure must never keep a session authenticated.

    def logout(self) -> None:
        self._end_session()
        self.say("Signed out. The previous session is no longer valid.")

    def change_password(self) -> None:
        old = self.password("Current passphrase: ")
        self.service.change_password(self.session, old, self.new_password())
        self.saved("Passphrase changed.")

    def menu(self) -> None:
        user = self.user()
        self.say(f"\nWORKSPACE — {user['username']} | {user['role']}")
        for line in ("1 Dashboard", "2 Available phones / search", "3 Sold phones / search",
                     "4 Record sale", "5 Sales history", "6 Reports", "7 Stock groups / low stock"):
            self.say(line)
        if user["role"] == "Administrator":
            for line in ("8 Add phone", "9 Edit Available phone", "10 Delete Available phone",
                         "11 Salesperson accounts", "12 Migration preview / apply", "13 Settings and backups"):
                self.say(line)
        self.say("P Change own passphrase | L Log out | 0 Exit")
        choice = self.ask("Choose: ").casefold()
        actions = {
            "1": self.dashboard, "2": lambda: self.inventory("Available"),
            "3": lambda: self.inventory("Sold"), "4": self.record_sale,
            "5": self.history, "6": self.reports, "7": self.stock, "8": self.add_phone,
            "9": self.edit_phone, "10": self.delete_phone, "11": self.accounts,
            "12": self.migration, "13": self.settings, "p": self.change_password, "l": self.logout,
        }
        if choice == "0":
            self.running = False
        elif choice in actions:
            # A typed hidden menu number still reaches service-level authorisation.
            actions[choice]()
        else:
            self.say("Choose one of the displayed actions.")

    def show_phones(self, phones: list[dict]) -> None:
        if not phones:
            self.say("No phones match this selection.")
        else:
            self.say(f"Phones shown: {len(phones)}")
        for phone in phones:
            self.say(f"IMEI {phone['imei']} | {phone['brand']} {phone['model']} | "
                     f"{phone['storage']} | {phone['colour']} | {phone['status']}")
            if "selling_price" in phone:
                self.say(f"  Selling price: {money(phone['selling_price'])}")
            if "purchase_price" in phone:
                self.say(f"  Purchase price: {money(phone['purchase_price'])}")
            if phone.get("sold_at"):
                self.say(f"  Sale date (UTC): {phone['sold_at']}")
            if phone.get("added_at"):
                self.say(f"  Added (UTC): {phone['added_at']} | Timestamp origin: {phone['added_at_origin']}")
            if phone.get("notes"):
                self.say(f"  Notes: {phone['notes']}")
            if phone.get("sale_id"):
                self.say(f"  Sale ID: {phone['sale_id']} | Seller: {phone['seller_username']}")
            if "gross_profit" in phone:
                self.say(f"  Gross profit: {money(phone['gross_profit'])}")

    def inventory(self, status: str) -> None:
        self.say(f"\n{status.upper()} PHONES — STORE INVENTORY")
        query = self.ask("Search IMEI, brand, model, storage or colour (blank for all): ")
        self.show_phones(self.service.list_phones(self.session, query=query, status=status))

    def phone_fields(self, current: dict | None = None) -> dict[str, str]:
        fields = {}
        labels = (("imei", "Primary IMEI (15 ASCII digits)"), ("brand", "Brand"),
                  ("model", "Model"), ("storage", "Storage"), ("colour", "Colour"),
                  ("purchase_price", "Purchase price (NGN)"), ("selling_price", "Selling price (NGN)"),
                  ("notes", "Notes (optional)"))
        if current:
            self.say("Leave a field blank to keep it. Enter - in Notes to clear notes.")
        for field, label in labels:
            suffix = f" [{current.get(field, '')}]" if current else ""
            value = self.ask(f"{label}{suffix}: ")
            if current and value == "":
                value = str(current.get(field, ""))
            if field == "notes" and current and value == "-":
                value = ""
            fields[field] = value
        return fields

    def _save_phone(self, fields: dict, phone_id: str | None = None) -> None:
        def save(allow_below_cost: bool = False) -> dict:
            if phone_id is None:
                return self.service.add_phone(self.session, fields, allow_below_cost=allow_below_cost)
            return self.service.edit_phone(self.session, phone_id, fields, allow_below_cost=allow_below_cost)
        try:
            phone = save()
        except BelowCostConfirmationRequired as exc:
            self.say(f"Warning: {exc}")
            if not self.confirm("Save this below-cost selling price?"):
                self.say("Phone change cancelled. Nothing was saved.")
                return
            phone = save(True)
        self.saved(f"Phone saved: IMEI {phone['imei']}.")

    def add_phone(self) -> None:
        self.service.get_settings(self.session)  # Authorise before requesting protected fields.
        self.say("\nADD ONE PHYSICAL PHONE")
        self._save_phone(self.phone_fields())

    def edit_phone(self) -> None:
        self.service.get_settings(self.session)
        imei = self.ask("IMEI of the Available phone to edit (blank to cancel): ")
        if not imei:
            return
        phone = self.service.get_phone(self.session, imei)
        if phone["status"] != "Available":
            self.say("Only Available phones can be edited.")
            return
        self._save_phone(self.phone_fields(phone), phone["id"])

    def delete_phone(self) -> None:
        self.service.get_settings(self.session)
        imei = self.ask("IMEI of the Available phone to delete (blank to cancel): ")
        if not imei:
            return
        phone = self.service.get_phone(self.session, imei)
        if phone["status"] != "Available":
            self.say("Only Available phones can be deleted.")
            return
        self.show_phones([phone])
        confirmed = self.confirm("Permanently delete this Available phone?")
        deleted = self.service.delete_phone(self.session, phone["id"], confirmed=confirmed)
        if deleted:
            self.saved("Phone deleted.")
        else:
            self.say("Deletion cancelled.")

    def record_sale(self) -> None:
        self.say("\nRECORD ONE PHONE SALE")
        query = self.ask("Search IMEI, brand, model, storage or colour (blank for all): ")
        phones = self.service.list_phones(self.session, query=query, status="Available")
        self.show_phones(phones)
        if not phones:
            return
        imei = self.ask("Exact IMEI to sell (blank to cancel): ")
        if not imei:
            self.say("Sale cancelled.")
            return
        phone = self.service.get_phone(self.session, imei)
        quote = self.service.prepare_sale(self.session, phone["id"])
        self.say(f"Confirm device: IMEI {quote['imei']} | {quote['brand']} {quote['model']} | "
                 f"{quote['storage']} | {quote['colour']}")
        self.say(f"Authorised selling price: {money(quote['selling_price'])}")
        token = quote["confirmation_token"]
        try:
            confirmed = self.confirm("Complete this sale at the displayed price?")
        except (EOFError, KeyboardInterrupt):
            self.service.cancel_sale(self.session, token)
            raise
        if not confirmed:
            self.service.cancel_sale(self.session, token)
            self.say("Sale cancelled. Inventory is unchanged.")
            return
        sale = self.service.complete_sale(self.session, token, confirmed=True)
        # Success is shown only after persistence has committed.
        self.saved(f"SALE SAVED — Sale ID: {sale['id']}")
        self.say(f"IMEI {sale['imei']} | {money(sale['selling_price'])} | Status: Sold")
        self.say(f"Seller: {sale['seller_username']} | UTC: {sale['sold_at']}")
        try:
            self.show_dashboard()
        except BansabError as exc:
            self.say(f"The sale is saved. Dashboard refresh was unavailable: {exc}")

    def seller_filter(self) -> str | None:
        if not self.is_admin():
            return None
        users = self.service.list_users(self.session)
        self.say("Sellers: " + ", ".join(user["username"] for user in users))
        username = self.ask("Filter by seller username (blank for all sales): ")
        if not username:
            return None
        for user in users:
            if user["username"].casefold() == username.casefold():
                return user["id"]
        raise ValidationError("No account has that username.")

    def history(self) -> None:
        seller_id = self.seller_filter()
        sales = self.service.sales_history(self.session, seller_id=seller_id)
        scope = "Store sales" if self.is_admin() and seller_id is None else "Selected seller's sales"
        if not self.is_admin():
            scope = "Your sales only"
        self.say(f"\nSALES HISTORY — {scope}")
        if not sales:
            self.say("No sales in this history.")
        for sale in sales:
            self.say(f"Sale ID: {sale['id']} | UTC: {sale['sold_at']}")
            self.say(f"  IMEI {sale['imei']} | {sale['brand']} {sale['model']} | {sale['storage']} | {sale['colour']}")
            self.say(f"  Revenue: {money(sale['selling_price'])} | Seller: {sale['seller_username']}")
            if "purchase_price" in sale:
                self.say(f"  Cost: {money(sale['purchase_price'])} | Gross profit: {money(sale['gross_profit'])}")

    def period_selection(self) -> tuple[str, str]:
        self.say("1 Daily / 2 Monthly" + (" / 3 Yearly" if self.is_admin() else ""))
        choice = self.ask("Report period (blank = daily): ") or "1"
        periods = {"1": ("daily", 10, "YYYY-MM-DD"), "2": ("monthly", 7, "YYYY-MM"), "3": ("yearly", 4, "YYYY")}
        if choice not in periods:
            raise ValidationError("Choose a displayed reporting period.")
        period, length, label = periods[choice]
        default = self.service.business_today(self.session)[:length]
        return period, self.ask(f"Period {label} (blank = {default}): ") or default

    def show_report(self, report: dict, *, dashboard: bool = False) -> None:
        self.say(f"\n{'DASHBOARD' if dashboard else 'REPORT'} — {report['scope']}")
        self.say(f"Period: {report['period']} {report['value']} | Reporting timezone: {report['timezone']}")
        self.say(f"From {report['start']} inclusive to {report['end']} exclusive")
        self.say(f"Available phones now (store): {report.get('available_phones', report['available_stock'])}")
        if dashboard and "sold_phones" in report:
            label = "Sold phones (store lifetime)" if self.is_admin() else "Your phones sold (selected period)"
            self.say(f"{label}: {report['sold_phones']}")
        self.say(f"Phones sold in period: {report['phones_sold']}")
        self.say(f"Sales revenue: {money(report['sales_revenue'])}")
        if "cost_of_phones_sold" in report:
            self.say(f"Cost of phones sold: {money(report['cost_of_phones_sold'])}")
            self.say(f"Gross profit: {money(report['gross_profit'])}")
            self.say("Gross profit excludes operating expenses and taxes.")
        if report.get("message"):
            self.say(report["message"])

    def show_dashboard(self, period: str = "daily", value: str | None = None) -> None:
        self.show_report(self.service.dashboard(self.session, period, value), dashboard=True)

    def dashboard(self) -> None:
        self.show_dashboard(*self.period_selection())

    def reports(self) -> None:
        period, value = self.period_selection()
        self.show_report(self.service.report(self.session, period, value, seller_id=self.seller_filter()))

    def stock(self) -> None:
        groups = self.service.stock_groups(self.session)
        self.say("\nSTOCK BY BRAND, MODEL AND STORAGE — STORE COUNTS")
        if not groups:
            self.say("No phone groups recorded yet.")
        for group in groups:
            status = "Out of stock" if group["available"] == 0 else ("Low stock" if group["low_stock"] else "In stock")
            self.say(f"{group['brand']} | {group['model']} | {group['storage']} | Available: {group['available']} | "
                     f"Sold: {group['sold']} | Threshold: {group['threshold']} | {status}")

    def show_accounts(self) -> list[dict]:
        users = self.service.list_users(self.session)
        self.say("\nACCOUNTS")
        for user in users:
            self.say(f"{user['username']} | {user['full_name']} | {user['role']} | "
                     f"{'Active' if user['active'] else 'Disabled'} | "
                     f"{'Passphrase change required' if user['must_change_password'] else 'Ready'}")
        return users

    def accounts(self) -> None:
        users = self.show_accounts()
        self.say("1 Create salesperson / 2 Disable / 3 Reactivate / 4 Reset passphrase / 0 Back")
        choice = self.ask("Choose: ")
        if choice == "0":
            return
        if choice == "1":
            full_name = self.ask("Salesperson full name: ")
            username = self.ask("Username: ")
            password = self.new_password("Temporary passphrase")
            user = self.service.create_salesperson(self.session, username, password, full_name)
            self.saved(f"Account saved: {user['username']}. A passphrase change is required at first login.")
            return
        if choice not in {"2", "3", "4"}:
            raise ValidationError("Choose a displayed account action.")
        username = self.ask("Salesperson username (blank to cancel): ")
        if not username:
            return
        selected = next((u for u in users if u["username"].casefold() == username.casefold()), None)
        if selected is None:
            raise ValidationError("No account has that username.")
        if choice == "4":
            password = self.new_password("New temporary passphrase")
            if self.confirm(f"Reset the passphrase for {selected['username']}?"):
                self.service.reset_salesperson_password(self.session, selected["id"], password)
                self.saved("Passphrase reset. The account must change it at next login.")
        else:
            active = choice == "3"
            if self.confirm(f"{'Reactivate' if active else 'Disable'} {selected['username']}?"):
                self.service.set_user_active(self.session, selected["id"], active)
                self.saved("Account status saved.")

    def show_migration(self, report: dict) -> None:
        counts = report["counts"]
        self.say(f"\nMIGRATION PREVIEW — {report['source_name']}")
        self.say(f"Total: {counts['total']} | Importable: {counts['imported']} | "
                 f"Excluded: {counts['excluded']} | Unresolved: {counts['unresolved']}")
        self.say(f"Source fingerprint: {report['source_fingerprint']}")
        for record in report.get("records", []):
            reasons = record.get("reasons", [])
            if isinstance(reasons, str):
                reasons = [reasons]
            self.say(f"Row {record.get('index', '?')}: {record.get('classification', 'unresolved')}"
                     + (" — " + "; ".join(reasons) if reasons else ""))
        for warning in report.get("warnings", []):
            self.say(f"Warning: {warning}")

    def migration(self) -> None:
        self.service.get_settings(self.session)
        source = self.ask("Legacy inventory JSON file (blank to cancel): ")
        if not source:
            return
        report = self.service.preview_migration(self.session, source)
        self.show_migration(report)
        if report.get("already_applied"):
            self.say("This source was already applied. No records will be duplicated.")
            return
        self.say("Preview does not change inventory. Original legacy records remain unchanged.")
        if not self.confirm("Apply the importable phones to this empty Release 1 inventory?"):
            self.say("Migration not applied.")
            return
        result = self.service.apply_migration(self.session, source, report["source_fingerprint"], confirmed=True)
        if result.get("already_applied"):
            self.say("This source was already applied. No changes were made.")
        elif result.get("applied"):
            self.saved("Migration committed.")
            self.say(f"Evidence and unresolved records: {result['evidence_path']}")
            self.say(f"Pre-migration backup: {result['backup_path']}")

    def settings(self) -> None:
        settings = self.service.get_settings(self.session)
        self.say("\nSETTINGS AND BACKUPS")
        self.say(f"Business reporting timezone: UTC{settings['business_timezone']}")
        self.say(f"Low-stock threshold: {settings['low_stock_threshold']}")
        self.say(f"State file: {settings['data_path']}")
        self.say(f"Last-valid backup: {settings['backup_path']}")
        self.say("1 Edit settings / 2 Create backup / 3 List backups / 4 Validate backup / 0 Back")
        choice = self.ask("Choose: ")
        if choice == "0":
            return
        if choice == "1":
            zone = self.ask(f"UTC offset [+HH:MM/-HH:MM] (blank = {settings['business_timezone']}): ")
            threshold = self.ask(f"Low-stock threshold (blank = {settings['low_stock_threshold']}): ")
            try:
                count = int(threshold) if threshold else settings["low_stock_threshold"]
            except ValueError as exc:
                raise ValidationError("Low-stock threshold must be a whole number.") from exc
            self.service.update_settings(self.session, business_timezone=zone or settings["business_timezone"],
                                         low_stock_threshold=count)
            self.saved("Settings saved. Report boundaries use the configured business timezone.")
        elif choice == "2":
            self.say(f"Validated backup created: {self.service.create_backup(self.session)}")
        elif choice == "3":
            backups = self.service.list_backups(self.session)
            if not backups:
                self.say("No valid backups found.")
            for backup in backups:
                self.say(f"{backup['name']} | {backup['created_at']} | {backup['path']}")
        elif choice == "4":
            result = self.service.validate_backup(self.session, self.ask("Backup JSON path: "))
            self.say(f"Backup valid: {result['valid']} | Schema: {result['schema_version']} | "
                     f"Phones: {result['phones']} | Sales: {result['sales']} | Users: {result['users']}")
            self.say("Recovery is an explicit offline operation; see the backup recovery instructions in README.md.")
        else:
            raise ValidationError("Choose a displayed settings action.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bansab Ventures Phone Inventory and Sales Management System — Release 1")
    parser.add_argument("--data", metavar="STATE_JSON", help="Explicit state JSON path for an isolated dataset")
    args = parser.parse_args(argv)
    try:
        with AppService(args.data) as service:
            return BansabCLI(service).run()
    except BansabError as exc:
        print(f"Unable to open Bansab: {exc}", file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\nSession closed.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
