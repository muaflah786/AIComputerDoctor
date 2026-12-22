"""Rotating diagnostic log."""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from ..config import data_dir

_configured = False


def get_logger(name: str = "aicd") -> logging.Logger:
    global _configured
    if not _configured:
        root = logging.getLogger("aicd")
        root.setLevel(logging.DEBUG)
        try:
            log_dir = data_dir() / "logs"
            log_dir.mkdir(exist_ok=True)
            handler = RotatingFileHandler(log_dir / "aicd.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
            root.addHandler(handler)
        except OSError:
            root.addHandler(logging.NullHandler())
        _configured = True
    return logging.getLogger(name if name.startswith("aicd") else f"aicd.{name}")
