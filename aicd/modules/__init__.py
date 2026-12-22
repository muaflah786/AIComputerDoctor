"""Registry of all troubleshooting modules."""
from __future__ import annotations

from ..core.models import Check, Repair
from . import (apps, audio, bluetooth, browser, camera, common, display, drivers, everyday, hardware, input_devices, linux, network,
               performance, power,
               printer, recovery, regional, security, storage, system, update)

MODULES = [audio, network, bluetooth, drivers, performance, power, display, system, update, apps, storage, security,
           input_devices, recovery, printer, camera, regional, browser, hardware, everyday, linux]

CHECKS: dict[str, Check] = {}
REPAIRS: dict[str, Repair] = {}

for _m in MODULES:
    for _c in _m.CHECKS:
        if _c.id in CHECKS:
            raise RuntimeError(f"duplicate check id {_c.id}")
        CHECKS[_c.id] = _c
    for _r in _m.REPAIRS:
        if _r.id in REPAIRS:
            raise RuntimeError(f"duplicate repair id {_r.id}")
        REPAIRS[_r.id] = _r
for _r in common.GENERIC_REPAIRS:
    REPAIRS[_r.id] = _r

CATEGORIES = sorted({c.category for c in CHECKS.values()})


def checks_for(categories: list[str], symptoms: set[str], broad: bool = False,
               platform: str | None = None) -> list[Check]:
    """Checks relevant to the given categories/symptoms on this platform. A broad scan runs every quick check."""
    from ..platform import current
    plat = platform or current()
    selected = []
    for c in CHECKS.values():
        if plat not in c.platforms:
            continue
        if broad and c.quick:
            selected.append(c)
        elif c.category in categories or (symptoms & set(c.symptoms)):
            selected.append(c)
    return selected
