"""Colours, fonts and ttk styles."""
from __future__ import annotations

import os
import sys
import tkinter as tk
from tkinter import ttk

BG = "#F4F6FA"
SURFACE = "#FFFFFF"
SIDEBAR = "#16213A"
SIDEBAR_HOVER = "#22304F"
SIDEBAR_ACTIVE = "#2B3B60"
TEXT = "#1B2333"
MUTED = "#5F6B7F"
BORDER = "#DCE1EA"
ACCENT = "#2563EB"
ACCENT_DARK = "#1D4FC4"
GOOD = "#16A34A"
WARN = "#D97706"
BAD = "#DC2626"
INFO = "#64748B"

OUTCOME_COLOURS = {
    "resolved": GOOD, "reboot_required": GOOD, "partial": WARN, "unverified": WARN, "failed": BAD, "manual": WARN,
    "declined": INFO, "skipped": INFO,
}
SEVERITY_COLOURS = {"critical": BAD, "warning": WARN, "info": INFO}

FONT = "Segoe UI" if sys.platform == "win32" else os.environ.get("AICD_FONT", "DejaVu Sans")


def f(size: int = 10, weight: str = "normal"):
    return (FONT, size, weight)


def apply(root: tk.Tk):
    root.configure(bg=BG)
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.configure(".", background=BG, foreground=TEXT, font=f(10))
    style.configure("TFrame", background=BG)
    style.configure("Card.TFrame", background=SURFACE)
    style.configure("TLabel", background=BG, foreground=TEXT)
    style.configure("Card.TLabel", background=SURFACE)
    style.configure("Muted.TLabel", background=BG, foreground=MUTED)
    style.configure("CardMuted.TLabel", background=SURFACE, foreground=MUTED)
    style.configure("H1.TLabel", font=f(20, "bold"), background=BG)
    style.configure("H2.TLabel", font=f(13, "bold"), background=BG)
    style.configure("CardH.TLabel", font=f(11, "bold"), background=SURFACE)
    style.configure("Accent.TButton", background=ACCENT, foreground="white", font=f(11, "bold"), padding=(18, 9),
                    borderwidth=0, focusthickness=0)
    style.map("Accent.TButton", background=[("disabled", "#9DB5EE"), ("active", ACCENT_DARK)])
    style.configure("TButton", padding=(12, 6), background=SURFACE, bordercolor=BORDER, font=f(10))
    style.map("TButton", background=[("active", "#EEF2F8")])
    style.configure("Chip.TButton", padding=(10, 4), background="#E8EEFB", foreground=ACCENT_DARK, borderwidth=0, font=f(9))
    style.map("Chip.TButton", background=[("active", "#D6E1FA")])
    style.configure("Danger.TButton", background="#FDECEC", foreground=BAD)
    style.configure("TCheckbutton", background=BG)
    style.configure("Card.TCheckbutton", background=SURFACE)
    style.configure("Horizontal.TProgressbar", troughcolor="#E3E8F0", background=ACCENT, bordercolor="#E3E8F0",
                    lightcolor=ACCENT, darkcolor=ACCENT, thickness=8)
    style.configure("Treeview", background=SURFACE, fieldbackground=SURFACE, rowheight=26, bordercolor=BORDER)
    style.configure("Treeview.Heading", font=f(10, "bold"), background="#EEF2F8")
    return style
