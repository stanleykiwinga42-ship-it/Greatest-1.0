"""File storage inside the GitHub repository (no database).

config.json   settings you edit            state.json    scanner memory
journal.json  trade journal                (state + journal are committed back
                                            to the repo by the monitor)
"""

from __future__ import annotations

import json
import os
import subprocess
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(os.environ.get("SCANNER_ROOT", Path(__file__).resolve().parent))
GIT_PUSH = os.environ.get("GIT_PUSH", "on").lower() != "off"


def read_json(name: str, default: Any = None) -> Any:
    try:
        return json.loads((ROOT / name).read_text())
    except (FileNotFoundError, ValueError):
        return default


def write_json(name: str, data: Any) -> None:
    path = ROOT / name
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(path)


# ------------------------------------------------------------------ journal
def load_journal() -> list:
    data = read_json("journal.json", [])
    return data if isinstance(data, list) else []


def journal_add(trade: dict) -> str:
    journal = load_journal()
    entry = {"id": uuid.uuid4().hex[:12], "symbol": "XAUUSD", **trade}
    journal.insert(0, entry)
    write_json("journal.json", journal)
    return entry["id"]


def journal_update(trade_id: str, fields: dict) -> None:
    if not trade_id:
        return
    journal = load_journal()
    for entry in journal:
        if entry.get("id") == trade_id:
            entry.update(fields)
            break
    write_json("journal.json", journal)


# ---------------------------------------------------------------------- git
def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)


def is_repo() -> bool:
    return GIT_PUSH and (ROOT / ".git").exists()


def pull() -> None:
    """Fetch changes you made on github.com (for example config.json)."""
    if is_repo():
        _git("pull", "--rebase", "--autostash", "-q")


def commit_push(message: str) -> bool:
    """Commit state.json + journal.json and push. Returns True when pushed."""
    if not is_repo():
        return False
    _git("add", "state.json", "journal.json")
    if _git("diff", "--cached", "--quiet").returncode == 0:
        return False                                   # nothing changed
    _git("commit", "-q", "-m", message)
    for _ in range(3):
        _git("pull", "--rebase", "--autostash", "-q")
        if _git("push", "-q").returncode == 0:
            return True
    print("git push failed", flush=True)
    return False
