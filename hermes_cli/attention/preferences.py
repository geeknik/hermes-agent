"""Serialize concurrent reminders without storing proposal contents or session IDs."""

import os
import sqlite3
import time
from contextlib import closing, contextmanager

from hermes_constants import get_hermes_home

from .sources import Item, fingerprint

WEEK = 7 * 86400
ACTIONS = ("ignore", "restore", "dismiss", "snooze")


@contextmanager
def _store():
    path = get_hermes_home() / "attention.sqlite3"
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise OSError("Unsafe reminder store")
    if not path.exists():
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            if path.is_symlink() or not path.is_file():
                raise
    with closing(sqlite3.connect(path, timeout=0.2)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("CREATE TABLE IF NOT EXISTS reminders (key TEXT PRIMARY KEY, mode TEXT,"
                     " version TEXT, until INTEGER)")
        yield conn


def _version(item: Item) -> str:
    return fingerprint([item.message, item.revision])


def _hidden(row: tuple, item: Item, now: int) -> bool:
    mode, version, until = row
    return (mode == "ignore" or (mode == "dismiss" and version == _version(item))
            or (mode == "snooze" and until > now))


def change(items: list[Item], action: str, key: str) -> str:
    item = next((i for i in items if i.key == key), None)
    if action not in ACTIONS:
        return "Unknown reminder. See /attention all."
    with _store() as conn:
        if action == "restore":
            if conn.execute("DELETE FROM reminders WHERE key=?", (key,)).rowcount:
                return "Reminder restored."
            return "No saved reminder for that ID."
        if item is None:
            return "Unknown reminder. See /attention all."
        until = int(time.time()) + WEEK if action == "snooze" else 0
        conn.execute("INSERT OR REPLACE INTO reminders VALUES (?, ?, ?, ?)",
                     (key, action, _version(item), until))
    return {"snooze": "Snoozed for seven days.", "ignore": "Ignored until restored.",
            "dismiss": "Dismissed until this item changes."}[action]


def visible(items: list[Item], *, notify: bool = False) -> list[Item]:
    if (not notify or not items) and not (get_hermes_home() / "attention.sqlite3").exists():
        return items
    now = int(time.time())
    with _store() as conn:
        saved = {key: (mode, version, until) for key, mode, version, until in
                 conn.execute("SELECT key, mode, version, until FROM reminders LIMIT 128")}
        if notify:
            current = {i.key for i in items}
            for key, (mode, _, _) in saved.items():
                if key not in current and mode in ("seen", "dismiss"):
                    conn.execute("DELETE FROM reminders WHERE key=?", (key,))
        result = []
        for item in items:
            row = saved.get(item.key)
            if row and _hidden(row, item, now):
                continue
            if notify:
                if row and row[0] == "seen" and (row[2] > now if item.weekly else row[1] == _version(item)):
                    continue
                conn.execute("INSERT OR REPLACE INTO reminders VALUES (?, 'seen', ?, ?)",
                             (item.key, _version(item), now + WEEK if item.weekly else 0))
            result.append(item)
    return result
