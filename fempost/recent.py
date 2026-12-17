"""User-local history of structural runs. Headless sessions keep history in memory."""
from __future__ import annotations

import json
import os
from pathlib import Path

MAX_RECENT = 12
_KEY = "recent"


def user_settings():
    """The per-user store of the recent list (Windows registry: KurtsFEM / fempostRecent)."""
    from PySide6 import QtCore
    return QtCore.QSettings("KurtsFEM-Structural", "fempostRecent")


class RecentStore:
    """Most-recent-first list of ``{"path", "kind"}`` records, without duplicates."""

    def __init__(self, settings=None):
        self.settings = settings
        self._memory: list[dict] = []

    def entries(self) -> list[dict]:
        if self.settings is None:
            return [dict(e) for e in self._memory]
        self.settings.sync()                 # another fempost window may have written since
        try:
            data = json.loads(self.settings.value(_KEY, "[]") or "[]")
        except (TypeError, ValueError):
            return []
        return [{"path": str(e["path"]), "kind": e.get("kind")} for e in data
                if isinstance(e, dict) and e.get("path")][:MAX_RECENT]

    def _write(self, entries: list[dict]) -> None:
        entries = entries[:MAX_RECENT]
        if self.settings is None:
            self._memory = entries
        else:
            self.settings.setValue(_KEY, json.dumps(entries))
            self.settings.sync()

    def add(self, path, kind: str | None = None) -> None:
        text = str(Path(path).expanduser().resolve())
        key = os.path.normcase(text)
        rest = [e for e in self.entries() if os.path.normcase(e["path"]) != key]
        self._write([{"path": text, "kind": kind}] + rest)

    def remove(self, path) -> None:
        key = os.path.normcase(str(path))
        self._write([e for e in self.entries() if os.path.normcase(e["path"]) != key])

    def clear(self) -> None:
        self._write([])


def entry_button_text(entry: dict) -> str:
    """Two lines for a start-page button: the run's name, then the folder it lives in."""
    path = Path(entry["path"])
    name = f"{path.parent.name} / {path.name}" if path.parent.name else path.name
    prefix = ""
    return f"{prefix}{name}\n{path.parent.parent}".replace("&", "&&")


def entry_label(entry: dict, width: int = 64) -> str:
    """``refinement-study / native-run  ·  …\\analysis-project``.

    Run folders are often called ``native-run`` or ``run``, so the folder above is part of the name;
    the rest of the path follows, cut from the left so the nearest folders stay readable.
    """
    path = Path(entry["path"])
    name = f"{path.parent.name} / {path.name}" if path.parent.name else path.name
    where = str(path.parent.parent)
    if len(where) > width:
        where = "…" + where[-(width - 1):]
    prefix = ""
    return f"{prefix}{name}  ·  {where}".replace("&", "&&")


def fill_menu(menu, store: RecentStore, open_entry, *, kinds=None) -> int:
    """Rebuild ``menu`` from ``store``; ``open_entry(entry)`` runs when one is chosen. Returns the count."""
    menu.clear()
    menu.setToolTipsVisible(True)
    shown = [e for e in store.entries() if kinds is None or e.get("kind") in kinds]
    for number, entry in enumerate(shown, 1):
        label = entry_label(entry)
        action = menu.addAction(f"&{number}  {label}" if number < 10 else label)
        action.setToolTip(entry["path"])
        if Path(entry["path"]).exists():
            action.triggered.connect(lambda _checked=False, e=entry: open_entry(e))
        else:
            action.setText(action.text() + "  (not found)")
            action.setEnabled(False)
    if not shown:
        menu.addAction("No recent results").setEnabled(False)
        return 0
    menu.addSeparator()
    menu.addAction("Clear this list", store.clear)
    return len(shown)
