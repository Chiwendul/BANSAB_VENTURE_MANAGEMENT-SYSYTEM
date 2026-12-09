# AI Acknowledgement:
# ChatGPT was used to assist
# review indentaions errors, explanation of python concepts
# testing guidance, learning Git commands.

"""Reusable navy-and-gold palette for the local Tkinter application."""
from tkinter import font as tkfont, ttk

BACKGROUND = "#101D30"
PANEL = "#1B2D45"
GOLD = "#D4AF68"
SURFACE = "#26374B"
TEXT = "#F5F7FA"
MUTED = "#BFCCDC"
SUCCESS = "#A5D6BC"
DANGER = "#F5B6B6"
FONT = "Segoe UI"


def configure(root):
    """Use portable ttk styles; no external fonts or images are required."""
    available = {name.casefold() for name in tkfont.families(root)}
    family = next((name for name in (FONT, "Noto Sans", "DejaVu Sans", "Helvetica")
                   if name.casefold() in available), tkfont.nametofont("TkDefaultFont", root).actual("family"))
    root.configure(background=BACKGROUND)
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        tkfont.nametofont(name, root).configure(family=family, size=10)
    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")
    style.configure(".", font=(family, 10))
    style.configure("TFrame", background=BACKGROUND)
    style.configure("Panel.TFrame", background=PANEL)
    style.configure("TLabel", background=BACKGROUND, foreground=TEXT)
    style.configure("Muted.TLabel", foreground=MUTED)
    style.configure("Gold.TLabel", foreground=GOLD)
    style.configure("Title.TLabel", font=(family, 23, "bold"))
    style.configure("Subtitle.TLabel", foreground=MUTED, font=(family, 10))
    style.configure("Panel.TLabel", background=PANEL, foreground=TEXT)
    style.configure("Metric.TLabel", background=PANEL, foreground=GOLD,
                    font=(family, 22, "bold"))
    style.configure("TButton", background=SURFACE, foreground=TEXT,
                    padding=(12, 8), borderwidth=1, focusthickness=2,
                    focuscolor=GOLD, bordercolor=SURFACE, lightcolor=SURFACE, darkcolor=SURFACE)
    style.map("TButton", background=[("active", PANEL), ("disabled", SURFACE)],
              foreground=[("disabled", MUTED)])
    style.configure("Primary.TButton", background=GOLD, foreground=BACKGROUND,
                    bordercolor=GOLD, lightcolor=GOLD, darkcolor=GOLD,
                    font=(family, 10, "bold"))
    style.map("Primary.TButton", background=[("active", "#E5C48C"),
                                             ("disabled", SURFACE)],
              foreground=[("disabled", MUTED), ("active", BACKGROUND)])
    style.configure("Nav.TButton", anchor="w", padding=(12, 10))
    style.configure("TEntry", fieldbackground=SURFACE, foreground=TEXT,
                    insertcolor=TEXT, padding=7, bordercolor=MUTED)
    style.map("TEntry", bordercolor=[("focus", GOLD)])
    style.configure("TCombobox", fieldbackground=SURFACE, background=SURFACE,
                    foreground=TEXT, arrowcolor=GOLD, padding=6)
    style.map("TCombobox", fieldbackground=[("readonly", SURFACE)],
              foreground=[("readonly", TEXT)], bordercolor=[("focus", GOLD)])
    root.option_add("*TCombobox*Listbox.background", SURFACE)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", GOLD)
    root.option_add("*TCombobox*Listbox.selectForeground", BACKGROUND)
    style.configure("Treeview", background=PANEL, fieldbackground=PANEL,
                    foreground=TEXT, rowheight=31, borderwidth=0,
                    font=(family, 10))
    style.configure("Treeview.Heading", background=SURFACE, foreground=GOLD,
                    font=(family, 10, "bold"), padding=(7, 9),
                    bordercolor=PANEL, lightcolor=PANEL, darkcolor=PANEL)
    style.map("Treeview", background=[("selected", GOLD)],
              foreground=[("selected", BACKGROUND)])
    style.map("Treeview.Heading", background=[("active", SURFACE)])
    style.configure("TScrollbar", background=SURFACE, troughcolor=BACKGROUND,
                    arrowcolor=GOLD)
    style.configure("TSeparator", background=GOLD)
    style.configure("TNotebook", background=BACKGROUND, borderwidth=0)
    style.configure("TNotebook.Tab", background=SURFACE, foreground=TEXT, padding=(12, 8))
    style.map("TNotebook.Tab", background=[("selected", PANEL)],
              foreground=[("selected", GOLD)])

    return family
