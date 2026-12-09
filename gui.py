# AI Acknowledgement:
# ChatGPT was used to assist
# review indentaions errors, explanation of python concepts
# testing guidance, learning Git commands.

"""Tkinter was used.

The GUI contains presentation and interaction code only. .
"""
from __future__ import annotations

import argparse
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Callable

from bansab import theme
from bansab.errors import BansabError, BelowCostConfirmationRequired
from bansab.core import AppService
APP_TITLE = "Bansab Ventures Phone Inventory and Sales Management System"


def money(value):
    return "-" if value is None else f"NGN {value:,.2f}"


def description(phone):
    return " · ".join(str(phone.get(key, "")) for key in
                      ("brand", "model", "storage", "colour"))


class Dialogs:
    """Native dialogs; injectable so widget tests do not require a human click."""

    def __init__(self, root):
        self.root = root

    def confirm(self, title, text):
        return messagebox.askyesno(title, text, parent=self.root)

    def info(self, title, text):
        messagebox.showinfo(title, text, parent=self.root)

    def error(self, title, text):
        messagebox.showerror(title, text, parent=self.root)

    def open_file(self, title):
        return filedialog.askopenfilename(title=title, parent=self.root,
                                         filetypes=[("JSON files", "*.json"),
                                                    ("All files", "*")])


class BansabApp:
    """One window and one authenticated session; no import-time side effects."""

    def __init__(self, root, service, *, dialogs=None):
        self.root = root
        self.service = service
        self.dialogs = dialogs or Dialogs(root)
        self.session = None
        self.user = None
        self.widgets = {}
        self.view_name = "welcome"
        self.inventory_rows = {}
        self.account_rows = {}
        self.sales_rows = {}
        self.migration_preview = None
        self.preview_source = None
        self._seller_selection = {}
        self._backup_paths = {}
        self.busy = False
        self._closed = False
        self.status = tk.StringVar(root, "Release 1 · Local phone inventory and sales")
        self.font = theme.configure(root)
        root.title(APP_TITLE)
        root.geometry("1180x740")
        root.minsize(960, 640)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.shell = ttk.Frame(root)
        self.shell.pack(fill="both", expand=True)
        self.show_welcome()

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            if self.session:
                self.service.logout(self.session)
        finally:
            self.session = None
            self.user = None
            self.service.close()
            self.root.destroy()

    def _run(self, action: Callable):
        try:
            return action()
        except BansabError as exc:
            self.dialogs.error("Unable to continue", str(exc))
            if self.session:
                try:
                    self.service.current_user(self.session)
                except BansabError:
                    self.session = None
                    self.user = None
                    self.show_login()
            return None

    def _show_save_warnings(self):
        notices = self.service.warnings
        if notices:
            self.dialogs.info("Saved with a notice", "Saved successfully.\n\n" + "\n".join(notices))

    def _button(self, parent, key, text, command, primary=False, **pack):
        button = ttk.Button(parent, text=text,
                            style="Primary.TButton" if primary else "TButton",
                            command=lambda: self._run(command))
        self.widgets[key] = button
        if pack:
            button.pack(**pack)
        return button

    def _entry(self, parent, key, label, row, column=0, value="", password=False):
        cell = ttk.Frame(parent)
        cell.grid(row=row, column=column, sticky="ew", padx=(0, 18), pady=(0, 12))
        ttk.Label(cell, text=label).pack(anchor="w", pady=(0, 5))
        entry = ttk.Entry(cell, show="*" if password else "")
        entry.pack(fill="x")
        entry.insert(0, str(value))
        self.widgets[key] = entry
        return entry

    def _text(self, parent, key, height=10):
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True, pady=(8, 0))
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        widget = tk.Text(frame, height=height, wrap="word", background=theme.PANEL,
                         foreground=theme.TEXT, insertbackground=theme.TEXT,
                         borderwidth=0, padx=12, pady=10, font=(self.font, 10),
                         highlightthickness=1, highlightcolor=theme.GOLD,
                         highlightbackground=theme.SURFACE)
        widget.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=widget.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        widget.configure(yscrollcommand=scrollbar.set, state="disabled")
        self.widgets[key] = widget
        return widget

    @staticmethod
    def _wrap_label(label, container, padding=0):
        container.bind("<Configure>", lambda event: label.configure(
            wraplength=max(180, event.width - padding)), add="+")

    @staticmethod
    def _set_text(widget, text):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.configure(state="disabled")

    def _table(self, parent, key, columns, *, height=6):
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True, pady=(8, 8))
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        tree = ttk.Treeview(frame, columns=[c[0] for c in columns], show="headings",
                            selectmode="browse", height=height)
        for name, label, width in columns:
            tree.heading(name, text=label)
            tree.column(name, width=width, minwidth=75, stretch=True)
        tree.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
        horizontal.grid(row=1, column=0, sticky="ew")
        tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.widgets[key] = tree
        return tree

    def _screen(self, name, title, subtitle="", *, authenticated=True, navigation=True):
        for child in self.shell.winfo_children():
            child.destroy()
        self.widgets.clear()
        self.inventory_rows.clear()
        self.account_rows.clear()
        self.sales_rows.clear()
        self.migration_preview = None
        self.preview_source = None
        self._seller_selection = {}
        self._backup_paths = {}
        self.view_name = name
        if authenticated:
            self.user = self.service.current_user(self.session)
        header = ttk.Frame(self.shell)
        header.pack(fill="x", padx=25, pady=(17, 10))
        ttk.Label(header, text="BANSAB VENTURES", style="Gold.TLabel",
                  font=(self.font, 17, "bold")).pack(side="left")
        if authenticated:
            ttk.Label(header, text=f"{self.user['full_name']}  ·  {self.user['role']}",
                      style="Muted.TLabel").pack(side="right")
        ttk.Separator(self.shell).pack(fill="x", padx=25)
        ttk.Label(self.shell, textvariable=self.status, style="Muted.TLabel",
                  anchor="w").pack(side="bottom", fill="x", padx=25, pady=(0, 11))
        body = ttk.Frame(self.shell)
        body.pack(fill="both", expand=True, padx=25, pady=18)
        if authenticated and navigation:
            nav = ttk.Frame(body, width=170)
            nav.pack(side="left", fill="y", padx=(0, 22))
            nav.pack_propagate(False)
            items = [("dashboard", "Dashboard", self.show_dashboard),
                     ("inventory", "Phone inventory", self.show_inventory),
                     ("record_sale", "Record sale", self.show_record_sale),
                     ("reports", "History & reports", self.show_reports)]
            if self.user["role"] == "Administrator":
                items += [("accounts", "Accounts", self.show_accounts),
                          ("settings", "Migration & settings", self.show_settings)]
            for key, label, action in items:
                button = self._button(nav, "nav_" + key, label, action)
                button.configure(style="Nav.TButton")
                button.pack(fill="x", pady=(0, 6))
            ttk.Label(nav, text="ONE DEVICE · LOCAL DATA", style="Muted.TLabel",
                      font=(self.font, 8)).pack(side="bottom", pady=(14, 0))
            self._button(nav, "logout", "Log out", self.logout, side="bottom",
                         fill="x", pady=(6, 0))
            self._button(nav, "nav_password", "Change password", self.show_password,
                         side="bottom", fill="x")
        content = ttk.Frame(body)
        content.pack(side="left", fill="both", expand=True)
        if title:
            ttk.Label(content, text=title, style="Title.TLabel").pack(anchor="w")
        if subtitle:
            subtitle_label = ttk.Label(content, text=subtitle, style="Subtitle.TLabel",
                                       wraplength=700, justify="left")
            subtitle_label.pack(anchor="w", pady=(6, 14))
            self._wrap_label(subtitle_label, content)
        self.content = content
        return content

    def show_welcome(self):
        content = self._screen("welcome", "", authenticated=False)
        hero = ttk.Frame(content)
        hero.pack(fill="both", expand=True, padx=20, pady=(15, 10))
        left = ttk.Frame(hero)
        left.pack(side="left", fill="both", expand=True)
        ttk.Label(left, text="PHONE INVENTORY & SALES", style="Gold.TLabel",
                  font=(self.font, 11, "bold")).pack(anchor="w", pady=(18, 12))
        ttk.Label(left, text="Welcome to\nBansab Ventures",
                  font=(self.font, 35, "bold"), justify="left").pack(anchor="w")
        ttk.Label(left, text="Manage smarter. Grow stronger.", style="Gold.TLabel",
                  font=(self.font, 15, "bold")).pack(anchor="w", pady=(18, 16))
        ttk.Label(left, text="Know every phone. Record each sale.\nSee your business clearly.",
                  style="Muted.TLabel", font=(self.font, 12),
                  justify="left").pack(anchor="w", pady=(0, 22))
        self._button(left, "get_started", "Get Started  >", self.show_login,
                     primary=True, anchor="w", ipadx=20, ipady=4)
        canvas = tk.Canvas(hero, width=390, height=350, background=theme.BACKGROUND,
                           highlightthickness=0)
        canvas.pack(side="right", padx=(20, 0), anchor="center")
        self.widgets["phone_motif"] = canvas
        canvas.create_oval(20, 20, 370, 350, fill=theme.PANEL, outline=theme.SURFACE, width=2)
        canvas.create_oval(40, 40, 350, 330, outline=theme.GOLD, width=1)
        self._rounded_phone(canvas, 75, 60, 220, 297, theme.SURFACE)
        for x, y in [(99, 84), (142, 84), (99, 128)]:
            canvas.create_oval(x, y, x + 29, y + 29, fill=theme.BACKGROUND,
                               outline=theme.GOLD, width=2)
        self._rounded_phone(canvas, 181, 88, 317, 320, "#0B1524")
        canvas.create_rectangle(190, 104, 308, 302, fill=theme.BACKGROUND, outline=theme.SURFACE)
        canvas.create_text(249, 195, text="B", font=(self.font, 54, "bold"), fill=theme.GOLD)
        canvas.create_text(249, 244, text="BANSAB", font=(self.font, 10, "bold"), fill=theme.GOLD)
        canvas.create_line(228, 309, 270, 309, fill=theme.GOLD, width=3)
        cards = ttk.Frame(content)
        cards.pack(fill="x", padx=20, pady=(0, 16))
        for title, text in [("Every phone, identified", "IMEI-led inventory"),
                            ("Sales you can trust", "Permanent transaction history"),
                            ("Clear responsibilities", "Administrator and Salesperson")]:
            card = ttk.Frame(cards, style="Panel.TFrame", padding=18)
            card.pack(side="left", fill="both", expand=True, padx=(0, 10))
            ttk.Label(card, text=title, style="Panel.TLabel",
                      font=(self.font, 11, "bold")).pack(anchor="w")
            ttk.Label(card, text=text, style="Panel.TLabel").pack(anchor="w", pady=(8, 0))
        self.widgets["get_started"].focus_set()

    @staticmethod
    def _rounded_phone(canvas, x1, y1, x2, y2, fill):
        radius = 40
        points = [x1+radius, y1, x2-radius, y1, x2, y1, x2, y1+radius,
                  x2, y2-radius, x2, y2, x2-radius, y2, x1+radius, y2,
                  x1, y2, x1, y2-radius, x1, y1+radius, x1, y1]
        canvas.create_polygon(points, smooth=True, splinesteps=24, fill=fill,
                              outline=theme.GOLD, width=3)

    def show_login(self):
        setup = self.service.needs_setup
        content = self._screen("setup" if setup else "login",
                               "Create your administrator" if setup else "Welcome back",
                               "Create the first account for this new dataset." if setup else
                               "Sign in to your personal workspace.", authenticated=False)
        form = ttk.Frame(content, width=470)
        form.pack(anchor="n", pady=12)
        form.columnconfigure(0, weight=1, minsize=430)
        row = 0
        if setup:
            self._entry(form, "full_name", "Full name", row)
            row += 1
        self._entry(form, "username", "Username", row)
        row += 1
        self._entry(form, "password", "Password / passphrase", row, password=True)
        row += 1
        if setup:
            self._entry(form, "confirm_password", "Confirm passphrase", row, password=True)
            row += 1
            ttk.Label(form, text="Use 12-1024 characters. Spaces and Unicode are preserved.",
                      style="Muted.TLabel").grid(row=row, column=0, sticky="w", pady=(0, 14))
            row += 1
        button = self._button(form, "submit_login", "Create account & sign in" if setup else "Sign in",
                              self._submit_login, primary=True)
        button.grid(row=row, column=0, sticky="ew", padx=(0, 18), pady=(0, 10))
        self._button(form, "back_welcome", "Back to welcome", self.show_welcome).grid(
            row=row+1, column=0, sticky="w")
        self.widgets["username"].focus_set()
        self.widgets["password"].bind("<Return>", lambda event: self._run(self._submit_login))

    def _submit_login(self):
        username = self.widgets["username"].get()
        password = self.widgets["password"].get()
        if self.service.needs_setup:
            if password != self.widgets["confirm_password"].get():
                self.dialogs.error("Passphrases differ", "Enter the same passphrase in both fields.")
                return
            self.service.setup_admin(username, password, self.widgets["full_name"].get())
            self._show_save_warnings()
        try:
            self.session = self.service.login(username, password)
        finally:
            self.widgets["password"].delete(0, "end")
            if "confirm_password" in self.widgets:
                self.widgets["confirm_password"].delete(0, "end")
        self.user = self.service.current_user(self.session)
        self.status.set("Signed in successfully.")
        if self.user["must_change_password"]:
            self.show_password(forced=True)
        else:
            self.show_dashboard()

    def logout(self):
        if self.session:
            self.service.logout(self.session)
        self.session = None
        self.user = None
        self.inventory_rows.clear()
        self.sales_rows.clear()
        self.account_rows.clear()
        self.migration_preview = None
        self.preview_source = None
        self.status.set("Logged out. Sign in to continue.")
        self.show_login()

    def show_password(self, forced=False):
        user = self.service.current_user(self.session)
        forced = forced or user["must_change_password"]
        content = self._screen("password", "Change your passphrase",
                               "Set a new passphrase before accessing inventory or sales." if forced else
                               "Your passphrase is stored as a salted, derived hash.", navigation=not forced)
        form = ttk.Frame(content)
        form.pack(fill="x", pady=15)
        form.columnconfigure(0, weight=1)
        self._entry(form, "old_password", "Current / temporary passphrase", 0, password=True)
        self._entry(form, "new_password", "New passphrase", 1, password=True)
        self._entry(form, "confirm_password", "Confirm new passphrase", 2, password=True)
        ttk.Label(form, text="Use 12-1024 characters. Spaces and Unicode are preserved.", style="Muted.TLabel").grid(
            row=3, column=0, sticky="w", pady=(0, 15))
        buttons = ttk.Frame(content)
        buttons.pack(fill="x")
        self._button(buttons, "save_password", "Save passphrase", self._save_password,
                     primary=True, side="left")
        self._button(buttons, "password_logout", "Log out", self.logout, side="left", padx=10)
        self.widgets["old_password"].focus_set()

    def _save_password(self):
        if self.widgets["new_password"].get() != self.widgets["confirm_password"].get():
            self.dialogs.error("Passphrases differ", "Enter the same new passphrase in both fields.")
            return
        self.service.change_password(self.session, self.widgets["old_password"].get(),
                                     self.widgets["new_password"].get())
        self._show_save_warnings()
        self.status.set("Passphrase changed successfully.")
        self.show_dashboard()

    def _period_controls(self, parent, period, value, action):
        bar = ttk.Frame(parent)
        bar.pack(fill="x", pady=(0, 10))
        ttk.Label(bar, text="Period").pack(side="left", padx=(0, 7))
        periods = ["daily", "monthly", "yearly"] if self.user["role"] == "Administrator" else ["daily", "monthly"]
        combo = ttk.Combobox(bar, values=periods, state="readonly", width=10)
        combo.set(period)
        combo.pack(side="left", padx=(0, 10))
        entry = ttk.Entry(bar, width=15)
        entry.insert(0, value)
        entry.pack(side="left", padx=(0, 10))
        self.widgets["period"] = combo
        self.widgets["period_value"] = entry
        self._button(bar, "apply_period", "Apply", action, primary=True, side="left")
        label = ttk.Label(bar, text="YYYY-MM-DD / YYYY-MM / YYYY", style="Muted.TLabel")
        label.pack(side="left", padx=12)
        def changed(event=None):
            today = self.service.business_today(self.session)
            selected = combo.get()
            entry.delete(0, "end")
            entry.insert(0, today if selected == "daily" else today[:7] if selected == "monthly" else today[:4])
        combo.bind("<<ComboboxSelected>>", lambda event: self._run(changed))

    def show_dashboard(self, period="daily", value=None):
        today = self.service.business_today(self.session)
        value = value or (today if period == "daily" else today[:7] if period == "monthly" else today[:4])
        report = self.service.dashboard(self.session, period, value)
        content = self._screen("dashboard", "Your business at a glance",
                               "Available stock is store-wide. Financial figures cover the selected period.")
        self._period_controls(content, period, value, lambda: self.show_dashboard(
            self.widgets["period"].get(), self.widgets["period_value"].get()))
        scope_label = ttk.Label(content, text=f"{report['scope']}  ·  {report['timezone']}  ·  {report['start']} to {report['end']} (end excluded)",
                                style="Muted.TLabel", wraplength=700)
        scope_label.pack(anchor="w", pady=(0, 14))
        self._wrap_label(scope_label, content)
        metrics = [("Available phones · store", str(report["available_phones"])),
                   ("Sold phones · store" if self.user["role"] == "Administrator" else "My phones sold · period",
                    str(report["sold_phones"])),
                   ("Revenue · selected period", money(report["sales_revenue"]))]
        if "gross_profit" in report:
            metrics.append(("Gross profit · period", money(report["gross_profit"])))
        cards = ttk.Frame(content)
        cards.pack(fill="x", pady=(0, 18))
        card_widgets = []
        for index, (title, value_text) in enumerate(metrics):
            card = ttk.Frame(cards, style="Panel.TFrame", padding=12)
            card_widgets.append(card)
            card.grid(row=0, column=index, sticky="nsew", padx=(0, 8), pady=(0, 8))
            cards.columnconfigure(index, weight=1)
            title_label = ttk.Label(card, text=title, style="Panel.TLabel", font=(self.font, 9))
            title_label.pack(anchor="w")
            self.widgets[f"metric_title_{index}"] = title_label
            metric = ttk.Label(card, text=value_text, style="Metric.TLabel",
                               font=(self.font, 14, "bold"))
            metric.pack(anchor="w", pady=(10, 0))
            self.widgets[f"metric_{index}"] = metric
        def arrange_cards(event):
            columns = 2 if event.width < 880 else len(card_widgets)
            if len(card_widgets) == 3 and event.width >= 650:
                columns = 3
            for index in range(len(card_widgets)):
                cards.columnconfigure(index, weight=1 if index < columns else 0)
            for index, card in enumerate(card_widgets):
                card.grid_configure(row=index // columns, column=index % columns)
        cards.bind("<Configure>", arrange_cards)
        if "gross_profit" in report:
            ttk.Label(content, text="Gross profit = sales revenue - recorded phone costs. Expenses and taxes are excluded.",
                      style="Muted.TLabel", wraplength=840).pack(anchor="w", pady=(0, 12))
        ttk.Label(content, text="Stock by brand, model and storage", font=(self.font, 13, "bold")).pack(anchor="w")
        tree = self._table(content, "stock_table", [("brand", "Brand", 115), ("model", "Model", 155),
                           ("storage", "Storage", 95), ("available", "Available", 80),
                           ("sold", "Sold", 75), ("threshold", "Stock limit", 100), ("alert", "Stock alert", 120)], height=6)
        for i, group in enumerate(self.service.stock_groups(self.session)):
            alert = "Out of stock" if group["available"] == 0 else "Low stock" if group["low_stock"] else "Available"
            tree.insert("", "end", iid=str(i), values=[group[k] for k in
                        ("brand", "model", "storage", "available", "sold", "threshold")] + [alert])
        if report.get("message"):
            self.status.set(report["message"])

    def show_inventory(self, query="", status="Available"):
        phones = self.service.list_phones(self.session, query, None if status == "All" else status)
        content = self._screen("inventory", "Phone inventory", "One physical phone per record. Search by IMEI or description.")
        bar = ttk.Frame(content)
        bar.pack(fill="x")
        search = ttk.Entry(bar)
        search.insert(0, query)
        search.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.widgets["search"] = search
        choice = ttk.Combobox(bar, values=["Available", "Sold", "All"], width=12, state="readonly")
        choice.set(status)
        choice.pack(side="left", padx=(0, 10))
        self.widgets["status_filter"] = choice
        refresh = lambda: self.show_inventory(search.get(), choice.get())
        self._button(bar, "search_button", "Search", refresh, primary=True, side="left")
        search.bind("<Return>", lambda event: self._run(refresh))
        choice.bind("<<ComboboxSelected>>", lambda event: self._run(refresh))
        admin = self.user["role"] == "Administrator"
        columns = [("brand", "Brand", 110), ("model", "Model", 145), ("storage", "Storage", 85),
                   ("colour", "Colour", 95), ("imei", "IMEI", 160)]
        if admin or status != "Sold":
            columns.append(("selling_price", "Selling price", 135))
        if admin:
            columns.append(("purchase_price", "Purchase price", 135))
        columns.append(("status", "Status", 95))
        if status != "Available":
            columns.append(("sold_at", "Sale date (UTC)", 200))
        tree = self._table(content, "inventory_table", columns)
        self.inventory_rows = {phone["id"]: phone for phone in phones}
        for phone in phones:
            values = [money(phone.get(key)) if key.endswith("price") else phone.get(key, "-")
                      for key, _, _ in columns]
            tree.insert("", "end", iid=phone["id"], values=values)
        actions = ttk.Frame(content)
        actions.pack(fill="x", pady=(4, 0))
        self._button(actions, "phone_details", "View details", self._show_phone_details, side="left", padx=(0, 8))
        self._button(actions, "sell_phone", "Record sale", self._sell_selected, primary=True, side="left", padx=(0, 8))
        if admin:
            self._button(actions, "add_phone", "Add phone", self.show_phone_form, side="left", padx=(0, 8))
            self._button(actions, "edit_phone", "Edit", lambda: self.show_phone_form(self._selected_phone()), side="left", padx=(0, 8))
            self._button(actions, "delete_phone", "Delete", self._delete_selected, side="left")
        def selection_changed(event=None):
            selection = tree.selection()
            eligible = bool(selection and self.inventory_rows[selection[0]]["status"] == "Available")
            for key in ("sell_phone", "edit_phone", "delete_phone"):
                if key in self.widgets:
                    self.widgets[key].configure(state="normal" if eligible else "disabled")
        tree.bind("<<TreeviewSelect>>", selection_changed)
        tree.bind("<Double-1>", lambda event: self._run(self._show_phone_details))
        selection_changed()
        ttk.Label(content, text=f"{len(phones)} phone(s) shown. Sold records are read-only.", style="Muted.TLabel").pack(anchor="w", pady=(10, 0))

    def _selected_phone(self):
        key = "sale_table" if "sale_table" in self.widgets else "inventory_table"
        selection = self.widgets[key].selection()
        if not selection:
            self.dialogs.info("Select a phone", "Choose a phone in the table first.")
            return None
        return self.inventory_rows[selection[0]]

    def _show_phone_details(self):
        phone = self._selected_phone()
        if phone is None:
            return
        phone = self.service.get_phone(self.session, phone["imei"])
        lines = [description(phone), f"IMEI: {phone['imei']}", f"Status: {phone['status']}"]
        for key, label in [("selling_price", "Selling price"), ("purchase_price", "Purchase price"),
                           ("gross_profit", "Realised gross profit")]:
            if key in phone:
                lines.append(f"{label}: {money(phone[key])}")
        for key, label in [("added_at", "Added (UTC)"), ("added_at_origin", "Added-date origin"),
                           ("sold_at", "Sold (UTC)"), ("sale_id", "Sale ID"),
                           ("seller_username", "Sold by"), ("notes", "Notes")]:
            if phone.get(key):
                lines.append(f"{label}: {phone[key]}")
        self.dialogs.info("Phone details", "\n".join(lines))

    def show_phone_form(self, phone=None):
        self.service.get_settings(self.session)  # Shared admin gate, also on direct navigation.
        if phone is not None:
            phone = self.service.get_phone(self.session, phone["imei"])
            if phone["status"] != "Available":
                self.dialogs.info("Read-only phone", "Sold phones cannot be edited.")
                return
        content = self._screen("phone_form", "Edit phone" if phone else "Add a phone",
                               "Use the primary 15-digit IMEI. Format checking does not verify device legitimacy.")
        form = ttk.Frame(content)
        form.pack(fill="x", pady=10)
        form.columnconfigure(0, weight=1)
        form.columnconfigure(1, weight=1)
        fields = [("imei", "Primary IMEI"), ("brand", "Brand"), ("model", "Model"),
                  ("storage", "Storage"), ("colour", "Colour"), ("purchase_price", "Purchase price (NGN)"),
                  ("selling_price", "Selling price (NGN)"), ("notes", "Notes (optional)")]
        for index, (key, label) in enumerate(fields):
            self._entry(form, key, label, index // 2, index % 2,
                        value=phone.get(key, "") if phone else "")
        ttk.Label(content, text="Prices must be positive, with at most two decimal places. Below-cost pricing requires confirmation.",
                  style="Muted.TLabel", wraplength=800).pack(anchor="w", pady=(6, 18))
        buttons = ttk.Frame(content)
        buttons.pack(fill="x")
        self._button(buttons, "save_phone", "Save phone", lambda: self._save_phone(phone),
                     primary=True, side="left", padx=(0, 10))
        self._button(buttons, "cancel_phone", "Cancel", self.show_inventory, side="left")
        self.widgets["imei"].focus_set()

    def _save_phone(self, original):
        fields = {key: self.widgets[key].get() for key in
                  ("imei", "brand", "model", "storage", "colour", "purchase_price", "selling_price", "notes")}
        def save(confirmed):
            if original:
                return self.service.edit_phone(self.session, original["id"], fields, allow_below_cost=confirmed)
            return self.service.add_phone(self.session, fields, allow_below_cost=confirmed)
        try:
            phone = save(False)
        except BelowCostConfirmationRequired as exc:
            if not self.dialogs.confirm("Selling below purchase cost", str(exc)):
                self.status.set("Phone was not saved. Below-cost pricing was cancelled.")
                return
            phone = save(True)
        self._show_save_warnings()
        self.status.set(f"Saved phone {phone['imei']}.")
        self.show_inventory()

    def _delete_selected(self):
        phone = self._selected_phone()
        if phone and self.dialogs.confirm("Delete Available phone", f"Delete {description(phone)}?\nIMEI: {phone['imei']}\nThis removes this unsold record."):
            self.service.delete_phone(self.session, phone["id"], confirmed=True)
            self._show_save_warnings()
            self.status.set(f"Deleted Available phone {phone['imei']}.")
            self.show_inventory()

    def show_record_sale(self, query=""):
        phones = self.service.list_phones(self.session, query, "Available")
        content = self._screen("record_sale", "Record a phone sale", "Select the exact device. Its configured selling price is fixed for this sale.")
        bar = ttk.Frame(content)
        bar.pack(fill="x")
        search = ttk.Entry(bar)
        search.insert(0, query)
        search.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.widgets["search"] = search
        self._button(bar, "search_button", "Search Available phones", lambda: self.show_record_sale(search.get()), primary=True, side="left")
        search.bind("<Return>", lambda event: self._run(lambda: self.show_record_sale(search.get())))
        columns = [("brand", "Brand", 110), ("model", "Model", 145), ("storage", "Storage", 90),
                   ("colour", "Colour", 100), ("imei", "IMEI", 165), ("selling_price", "Selling price", 145)]
        tree = self._table(content, "sale_table", columns)
        self.inventory_rows = {phone["id"]: phone for phone in phones}
        for phone in phones:
            tree.insert("", "end", iid=phone["id"], values=[money(phone[key]) if key == "selling_price" else phone[key]
                                                            for key, _, _ in columns])
        self._button(content, "confirm_sale", "Review & confirm selected sale", self._sell_selected,
                     primary=True, anchor="e", pady=(8, 0))
        self.widgets["confirm_sale"].configure(state="disabled")
        tree.bind("<<TreeviewSelect>>", lambda event: self.widgets["confirm_sale"].configure(
            state="normal" if tree.selection() else "disabled"))

    def _sell_selected(self):
        if self.busy:
            return
        phone = self._selected_phone()
        if phone is None:
            return
        self.busy = True
        button = self.widgets.get("confirm_sale") or self.widgets.get("sell_phone")
        if button:
            button.configure(state="disabled")
        try:
            quote = self.service.prepare_sale(self.session, phone["id"])
            prompt = (f"{description(quote)}\n\nPrimary IMEI: {quote['imei']}\n"
                      f"Selling price: {money(quote['selling_price'])}\n\n"
                      "Complete this sale? The phone and sale become read-only.")
            if not self.dialogs.confirm("Confirm exact phone sale", prompt):
                self.service.cancel_sale(self.session, quote["confirmation_token"])
                self.status.set("Sale cancelled. No stock or financial records changed.")
                return
            sale = self.service.complete_sale(self.session, quote["confirmation_token"], confirmed=True)
            self._show_save_warnings()
            self.dialogs.info("Sale completed", f"Sale ID: {sale['id']}\nIMEI: {sale['imei']}\nAmount: {money(sale['selling_price'])}\nSaved successfully.")
            self.status.set(f"Sale {sale['id']} saved successfully.")
            self.show_record_sale()
        finally:
            self.busy = False
            if button and button.winfo_exists():
                button.configure(state="normal")

    def show_reports(self, period="daily", value=None, seller_id=None):
        today = self.service.business_today(self.session)
        value = value or (today if period == "daily" else today[:7] if period == "monthly" else today[:4])
        report = self.service.report(self.session, period, value, seller_id=seller_id)
        history = self.service.sales_history(self.session, seller_id=seller_id)
        content = self._screen("reports", "Sales history & reports", "Completed transactions retain the device, price and seller details recorded at the time of sale.")
        def refresh():
            seller = self._seller_selection.get(self.widgets["seller_filter"].get()) if "seller_filter" in self.widgets else None
            self.show_reports(self.widgets["period"].get(), self.widgets["period_value"].get(), seller)
        self._period_controls(content, period, value, refresh)
        if self.user["role"] == "Administrator":
            bar = ttk.Frame(content)
            bar.pack(fill="x", pady=(0, 8))
            ttk.Label(bar, text="Salesperson / seller").pack(side="left", padx=(0, 10))
            users = self.service.list_users(self.session)
            self._seller_selection = {"All sales": None}
            self._seller_selection.update({f"{u['username']} ({'active' if u['active'] else 'disabled'})": u["id"] for u in users})
            selector = ttk.Combobox(bar, values=list(self._seller_selection), state="readonly", width=32)
            selector.set(next((label for label, uid in self._seller_selection.items() if uid == seller_id), "All sales"))
            selector.pack(side="left")
            self.widgets["seller_filter"] = selector
            selector.bind("<<ComboboxSelected>>", lambda event: self._run(refresh))
        scope = (f"{report['scope']} · {report['timezone']}\n"
                 f"Report: {report['start']} to {report['end']} (end excluded)\n"
                 f"Phones sold: {report['phones_sold']}     Sales revenue: {money(report['sales_revenue'])}")
        if "gross_profit" in report:
            scope += f"\nCost of phones sold: {money(report['cost_of_phones_sold'])}     Gross profit: {money(report['gross_profit'])}"
        label = ttk.Label(content, text=scope, wraplength=840, justify="left")
        label.pack(anchor="w", pady=(3, 8))
        self._wrap_label(label, content)
        self.widgets["report_summary"] = label
        ttk.Label(content, text="Detailed history · all dates within the selected seller scope", style="Gold.TLabel").pack(anchor="w", pady=(2, 0))
        columns = [("id", "Sale ID", 165), ("imei", "IMEI", 155), ("description", "Phone", 225),
                   ("selling_price", "Sale price", 135), ("seller_username", "Sold by", 110), ("sold_at", "Sold at (UTC)", 195)]
        if self.user["role"] == "Administrator":
            columns += [("purchase_price", "Recorded cost", 135), ("gross_profit", "Gross profit", 135)]
        tree = self._table(content, "history_table", columns, height=4)
        self.sales_rows = {sale["id"]: sale for sale in history}
        for sale in history:
            values = [description(sale) if key == "description" else money(sale[key]) if key in
                      ("selling_price", "purchase_price", "gross_profit") else sale[key] for key, _, _ in columns]
            tree.insert("", "end", iid=sale["id"], values=values)
        self._button(content, "transaction_details", "View selected transaction", self._show_sale_details,
                     anchor="e", pady=(2, 0))
        tree.bind("<Double-1>", lambda event: self._run(self._show_sale_details))
        self.status.set(report.get("message") or "Gross profit excludes operating expenses and taxes." if self.user["role"] == "Administrator" else
                        report.get("message") or "Your financial reports and transaction history cover your own sales only.")

    def _show_sale_details(self):
        selection = self.widgets["history_table"].selection()
        if not selection:
            self.dialogs.info("Select a transaction", "Choose a transaction in the table first.")
            return
        sale = next((row for row in self.service.sales_history(self.session) if row["id"] == selection[0]), None)
        if sale is None:
            self.dialogs.info("Transaction unavailable", "This transaction is outside your permitted history.")
            return
        lines = [f"Sale ID: {sale['id']}", f"IMEI: {sale['imei']}", description(sale),
                 f"Selling price: {money(sale['selling_price'])}", f"Sold by: {sale['seller_username']}",
                 f"Sold at (UTC): {sale['sold_at']}"]
        if "purchase_price" in sale:
            lines += [f"Recorded cost: {money(sale['purchase_price'])}", f"Gross profit: {money(sale['gross_profit'])}"]
        self.dialogs.info("Completed transaction", "\n".join(lines))

    def show_accounts(self):
        users = self.service.list_users(self.session)
        content = self._screen("accounts", "Salesperson accounts", "Disabled accounts remain available for historical sale attribution.")
        columns = [("username", "Username", 150), ("full_name", "Full name", 215),
                   ("role", "Role", 140), ("active", "Status", 100), ("must_change_password", "Password change", 150)]
        tree = self._table(content, "accounts_table", columns)
        self.account_rows = {user["id"]: user for user in users}
        for user in users:
            tree.insert("", "end", iid=user["id"], values=[user["username"], user["full_name"], user["role"],
                         "Active" if user["active"] else "Disabled", "Required" if user["must_change_password"] else "Not required"])
        actions = ttk.Frame(content)
        actions.pack(fill="x")
        self._button(actions, "create_account", "Create salesperson", self.show_account_form,
                     primary=True, side="left", padx=(0, 10))
        self._button(actions, "toggle_account", "Disable / reactivate", self._toggle_account, side="left", padx=(0, 10))
        self._button(actions, "reset_account", "Reset passphrase", self._reset_account, side="left")
        def selected(event=None):
            selection = tree.selection()
            eligible = bool(selection and self.account_rows[selection[0]]["role"] == "Salesperson")
            for key in ("toggle_account", "reset_account"):
                self.widgets[key].configure(state="normal" if eligible else "disabled")
        tree.bind("<<TreeviewSelect>>", selected)
        selected()

    def _selected_account(self):
        selection = self.widgets["accounts_table"].selection()
        if not selection:
            self.dialogs.info("Select an account", "Choose a salesperson account first.")
            return None
        return self.account_rows[selection[0]]

    def _toggle_account(self):
        user = self._selected_account()
        if user is None:
            return
        action = "Disable" if user["active"] else "Reactivate"
        if self.dialogs.confirm(f"{action} account", f"{action} {user['username']}?\nHistorical sales will remain intact."):
            self.service.set_user_active(self.session, user["id"], not user["active"])
            self._show_save_warnings()
            self.status.set(f"Account {user['username']} updated.")
            self.show_accounts()

    def _reset_account(self):
        user = self._selected_account()
        if user:
            self.show_account_form(user)

    def show_account_form(self, user=None):
        self.service.list_users(self.session)
        content = self._screen("account_form", "Reset salesperson passphrase" if user else "Create a salesperson",
                               "The salesperson must change the temporary passphrase at next login.")
        form = ttk.Frame(content)
        form.pack(fill="x", pady=15)
        form.columnconfigure(0, weight=1)
        if user:
            ttk.Label(form, text=f"Account: {user['username']} · {user['full_name']}", style="Gold.TLabel").grid(
                row=0, column=0, sticky="w", pady=(0, 15))
        else:
            self._entry(form, "account_full_name", "Full name", 0)
            self._entry(form, "account_username", "Username", 1)
        self._entry(form, "account_password", "Temporary passphrase", 2, password=True)
        self._entry(form, "account_confirm", "Confirm temporary passphrase", 3, password=True)
        buttons = ttk.Frame(content)
        buttons.pack(fill="x", pady=10)
        self._button(buttons, "save_account", "Save account", lambda: self._save_account(user), primary=True, side="left", padx=(0, 10))
        self._button(buttons, "cancel_account", "Cancel", self.show_accounts, side="left")

    def _save_account(self, user):
        password = self.widgets["account_password"].get()
        if password != self.widgets["account_confirm"].get():
            self.dialogs.error("Passphrases differ", "Enter the same temporary passphrase in both fields.")
            return
        if user:
            self.service.reset_salesperson_password(self.session, user["id"], password)
        else:
            self.service.create_salesperson(self.session, self.widgets["account_username"].get(), password,
                                            self.widgets["account_full_name"].get())
        self._show_save_warnings()
        self.status.set("Salesperson account saved. A passphrase change is required at next login.")
        self.show_accounts()

    def show_settings(self):
        settings = self.service.get_settings(self.session)
        content = self._screen("settings", "Migration, settings & backups", "Administration for this computer's local dataset.")
        notebook = ttk.Notebook(content)
        notebook.pack(fill="both", expand=True)
        self.widgets["settings_tabs"] = notebook
        settings_tab = ttk.Frame(notebook, padding=16)
        backups_tab = ttk.Frame(notebook, padding=16)
        migration_tab = ttk.Frame(notebook, padding=16)
        notebook.add(settings_tab, text="  Settings  ")
        notebook.add(backups_tab, text="  Backups  ")
        notebook.add(migration_tab, text="  Legacy migration  ")
        form = ttk.Frame(settings_tab)
        form.pack(fill="x")
        form.columnconfigure(0, weight=1)
        form.columnconfigure(1, weight=1)
        self._entry(form, "business_timezone", "Reporting timezone (fixed UTC offset)", 0, value=settings["business_timezone"])
        self._entry(form, "low_stock_threshold", "Low-stock threshold", 0, 1, value=settings["low_stock_threshold"])
        self._button(settings_tab, "save_settings", "Save settings", self._save_settings, primary=True, anchor="w", pady=(0, 18))
        ttk.Label(settings_tab, text="All stored timestamps use UTC. Report boundaries use the saved business timezone.\n"
                  "Low-stock warnings count Available devices within brand / model / storage groups.",
                  style="Muted.TLabel", wraplength=760, justify="left").pack(anchor="w", pady=(0, 15))
        ttk.Label(settings_tab, text=f"Authoritative state:\n{settings['data_path']}\n\nLast-valid backup:\n{settings['backup_path']}",
                  wraplength=760, justify="left").pack(anchor="w")
        ttk.Label(settings_tab, text="Application permissions do not prevent unrestricted operating-system access to local files.",
                  style="Muted.TLabel", wraplength=760).pack(anchor="w", pady=(18, 0))
        bar = ttk.Frame(backups_tab)
        bar.pack(fill="x")
        self._button(bar, "create_backup", "Create validated backup", self._create_backup, primary=True, side="left", padx=(0, 10))
        self._button(bar, "validate_backup", "Validate selected backup", self._validate_backup, side="left")
        tree = self._table(backups_tab, "backup_table", [("name", "Backup file", 420), ("created_at", "Created (UTC)", 205)], height=6)
        self._backup_paths = {}
        for index, item in enumerate(self.service.list_backups(self.session)):
            iid = str(index)
            self._backup_paths[iid] = item["path"]
            tree.insert("", "end", iid=iid, values=[item["name"], item["created_at"]])
        ttk.Label(backups_tab, text="Recovery is an explicit offline operation. Close the application and see the backup recovery instructions in README.md.\n"
                  "No backup is restored automatically, and a live dataset lock must never be bypassed.",
                  style="Muted.TLabel", wraplength=760).pack(anchor="w", pady=(5, 0))
        source_bar = ttk.Frame(migration_tab)
        source_bar.pack(fill="x")
        source = ttk.Entry(source_bar)
        source.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.widgets["migration_source"] = source
        self._button(source_bar, "browse_migration", "Browse", self._browse_migration, side="left", padx=(0, 8))
        self._button(source_bar, "preview_migration", "Preview / dry run", self._preview_migration, primary=True, side="left")
        self._text(migration_tab, "migration_output", height=10)
        self._set_text(self.widgets["migration_output"], "Select a legacy JSON file and preview every record before importing.\n\n"
                       "The target must have no phones or sales. Accounts and settings are preserved.\n"
                       "Missing or ambiguous inventory facts remain unresolved; no sales history is invented.")
        self._button(migration_tab, "apply_migration", "Apply reviewed migration", self._apply_migration,
                     primary=True, anchor="e", pady=(10, 0))
        self.widgets["apply_migration"].configure(state="disabled")

    def _save_settings(self):
        text = self.widgets["low_stock_threshold"].get()
        try:
            threshold = int(text)
        except ValueError:
            self.dialogs.error("Invalid threshold", "Enter a whole number for the low-stock threshold.")
            return
        self.service.update_settings(self.session, business_timezone=self.widgets["business_timezone"].get(), low_stock_threshold=threshold)
        self._show_save_warnings()
        self.status.set("Settings saved. New reports use these boundaries and threshold.")
        self.show_settings()

    def _create_backup(self):
        path = self.service.create_backup(self.session)
        self.dialogs.info("Backup created", f"Validated backup saved:\n{path}")
        self.show_settings()
        self.widgets["settings_tabs"].select(1)

    def _validate_backup(self):
        selection = self.widgets["backup_table"].selection()
        if not selection:
            self.dialogs.info("Select a backup", "Choose a backup from the table first.")
            return
        result = self.service.validate_backup(self.session, self._backup_paths[selection[0]])
        self.dialogs.info("Backup validation", f"Valid: {result['valid']}\nSchema: {result['schema_version']}\n"
                          f"Phones: {result['phones']}\nSales: {result['sales']}\nUsers: {result['users']}")

    def _browse_migration(self):
        path = self.dialogs.open_file("Select legacy inventory JSON")
        if path:
            self.widgets["migration_source"].delete(0, "end")
            self.widgets["migration_source"].insert(0, path)
            self.migration_preview = None
            self.widgets["apply_migration"].configure(state="disabled")

    @staticmethod
    def _migration_text(preview):
        counts = preview["counts"]
        lines = [f"Source: {preview['source_name']}",
                 f"Total: {counts['total']}    Imported: {counts['imported']}    Excluded: {counts['excluded']}    Unresolved: {counts['unresolved']}",
                 "Already applied: " + ("Yes" if preview.get("already_applied") else "No"), ""]
        for record in preview.get("records", []):
            reasons = record.get("reasons", [])
            if isinstance(reasons, str):
                reasons = [reasons]
            lines.append(f"Record {record.get('index', '?')}: {record.get('classification', '?')} - {'; '.join(reasons) or 'eligible'}")
        for warning in preview.get("warnings", []):
            lines.append(f"Notice: {warning}")
        for key, label in [("evidence_path", "Migration evidence"), ("backup_path", "Original-data backup")]:
            if preview.get(key):
                lines.append(f"{label}: {preview[key]}")
        return "\n".join(lines)

    def _preview_migration(self):
        source = self.widgets["migration_source"].get()
        self.migration_preview = self.service.preview_migration(self.session, source)
        self.preview_source = source
        self._set_text(self.widgets["migration_output"], self._migration_text(self.migration_preview))
        self.widgets["apply_migration"].configure(state="normal")

    def _apply_migration(self):
        if self.migration_preview is None:
            self.dialogs.info("Preview required", "Preview the source before applying migration.")
            return
        if self.widgets["migration_source"].get() != self.preview_source:
            self.dialogs.info("Preview required", "The source path changed. Preview it again before importing.")
            return
        counts = self.migration_preview["counts"]
        prompt = (f"Import {counts['imported']} Available phone(s)?\n"
                  f"Excluded: {counts['excluded']} · Unresolved: {counts['unresolved']}\n"
                  "Original data and unresolved records will be preserved. No historical sales will be created.")
        if any("below purchase cost" in str(warning).lower() for warning in self.migration_preview.get("warnings", [])):
            prompt += ("\n\nWARNING: The preview contains selling prices below purchase cost. "
                       "A sale at those prices will produce negative gross profit. "
                       "Do you explicitly accept those below-cost prices and apply this migration?")
        if not self.dialogs.confirm("Apply migration", prompt):
            self.status.set("Migration cancelled. No inventory changed.")
            return
        result = self.service.apply_migration(self.session, self.preview_source,
                                              self.migration_preview["source_fingerprint"], confirmed=True)
        self._show_save_warnings()
        self.migration_preview = result
        self._set_text(self.widgets["migration_output"], self._migration_text(result))
        self.widgets["apply_migration"].configure(state="disabled")
        self.status.set("Migration already applied; no records duplicated." if result.get("already_applied") else
                        "Migration saved. Review the preserved unresolved-data evidence.")
        self.dialogs.info("Migration result", self.status.get())


def main(argv=None):
    parser = argparse.ArgumentParser(description=APP_TITLE)
    parser.add_argument("--data", help="Authoritative state JSON path; the default is project/data/bansab_state.json")
    args = parser.parse_args(argv)
    service = None
    root = None
    try:
        service = AppService(args.data)
        root = tk.Tk()
        BansabApp(root, service)
        root.mainloop()
        return 0
    except BansabError as exc:
        print(f"Bansab: {exc}", file=sys.stderr)
        if root:
            messagebox.showerror("Bansab could not start", str(exc), parent=root)
        return 1
    except tk.TclError as exc:
        print(f"Bansab GUI requires a working Tk display: {exc}", file=sys.stderr)
        return 1
    finally:
        if service:
            service.close()


if __name__ == "__main__":
    raise SystemExit(main())
