# -*- coding: utf-8 -*-
"""SQLite state store: deduplication, human takeover pause, logs, and daily reports."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_iso(dt: datetime | None = None) -> str:
    return (dt or utc_now()).astimezone(timezone.utc).isoformat()


def parse_iso(raw: str | None) -> datetime | None:
    if not raw or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def hash_psid(psid: str, salt: str = "emtroly-fanpage") -> str:
    clean = str(psid or "").strip()
    if not clean:
        return "psid_unknown"
    digest = hashlib.sha256(f"{salt}:{clean}".encode("utf-8")).hexdigest()[:12]
    return f"psid_{digest}"


class FanpageDatabase:
    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.init_schema()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self._tx() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS processed_events (
                    event_key TEXT PRIMARY KEY,
                    channel TEXT NOT NULL,
                    item_id TEXT NOT NULL DEFAULT '',
                    thread_id TEXT NOT NULL DEFAULT '',
                    user_hash TEXT NOT NULL DEFAULT '',
                    user_name TEXT NOT NULL DEFAULT '',
                    inbound_text TEXT NOT NULL DEFAULT '',
                    reply_text TEXT NOT NULL DEFAULT '',
                    sent_message_id TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'replied',
                    error TEXT NOT NULL DEFAULT '',
                    dry_run INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_events_created ON processed_events(created_at);
                CREATE INDEX IF NOT EXISTS idx_events_sent_id ON processed_events(sent_message_id);

                CREATE TABLE IF NOT EXISTS conversation_pauses (
                    thread_id TEXT PRIMARY KEY,
                    user_hash TEXT NOT NULL DEFAULT '',
                    paused_until TEXT NOT NULL DEFAULT '',
                    permanent INTEGER NOT NULL DEFAULT 0,
                    reason TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS activity_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    level TEXT NOT NULL DEFAULT 'INFO',
                    event_type TEXT NOT NULL DEFAULT '',
                    detail TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS daily_reports (
                    report_date TEXT PRIMARY KEY,
                    summary_json TEXT NOT NULL,
                    markdown_path TEXT NOT NULL DEFAULT '',
                    csv_path TEXT NOT NULL DEFAULT '',
                    sent_telegram INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                """
            )

    def is_event_processed(self, event_key: str) -> bool:
        with self._tx() as conn:
            row = conn.execute(
                "SELECT 1 FROM processed_events WHERE event_key = ?",
                (event_key,),
            ).fetchone()
            return row is not None

    def is_known_bot_message_id(self, message_id: str) -> bool:
        clean = str(message_id or "").strip()
        if not clean:
            return False
        with self._tx() as conn:
            row = conn.execute(
                "SELECT 1 FROM processed_events WHERE sent_message_id = ? LIMIT 1",
                (clean,),
            ).fetchone()
            return row is not None

    def record_event(
        self,
        *,
        event_key: str,
        channel: str,
        item_id: str = "",
        thread_id: str = "",
        user_hash: str = "",
        user_name: str = "",
        inbound_text: str = "",
        reply_text: str = "",
        sent_message_id: str = "",
        status: str = "replied",
        error: str = "",
        dry_run: bool = False,
        created_at: str | None = None,
    ) -> None:
        ts = created_at or utc_iso()
        with self._tx() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO processed_events (
                    event_key, channel, item_id, thread_id, user_hash, user_name,
                    inbound_text, reply_text, sent_message_id, status, error,
                    dry_run, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_key,
                    channel,
                    item_id,
                    thread_id,
                    user_hash,
                    user_name,
                    inbound_text,
                    reply_text,
                    sent_message_id,
                    status,
                    error,
                    1 if dry_run else 0,
                    ts,
                ),
            )

    def get_pause_state(self, thread_id: str, now: datetime | None = None) -> dict[str, Any]:
        clean = str(thread_id or "").strip()
        if not clean:
            return {"paused": False, "permanent": False, "paused_until": "", "reason": ""}
        current = now or utc_now()
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM conversation_pauses WHERE thread_id = ?",
                (clean,),
            ).fetchone()
            if row is None:
                return {"paused": False, "permanent": False, "paused_until": "", "reason": ""}
            permanent = bool(row["permanent"])
            paused_until_str = str(row["paused_until"] or "")
            if permanent:
                return {
                    "paused": True,
                    "permanent": True,
                    "paused_until": paused_until_str,
                    "reason": str(row["reason"] or ""),
                    "user_hash": str(row["user_hash"] or ""),
                }
            until_dt = parse_iso(paused_until_str)
            if until_dt and current < until_dt:
                return {
                    "paused": True,
                    "permanent": False,
                    "paused_until": paused_until_str,
                    "reason": str(row["reason"] or ""),
                    "user_hash": str(row["user_hash"] or ""),
                }
            conn.execute("DELETE FROM conversation_pauses WHERE thread_id = ? AND permanent = 0", (clean,))
            return {"paused": False, "permanent": False, "paused_until": "", "reason": ""}

    def set_timed_pause(
        self,
        thread_id: str,
        *,
        user_hash: str = "",
        minutes: int = 60,
        reason: str = "human_takeover",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        current = now or utc_now()
        until = current + timedelta(minutes=max(1, minutes))
        with self._tx() as conn:
            existing = conn.execute(
                "SELECT permanent FROM conversation_pauses WHERE thread_id = ?",
                (thread_id,),
            ).fetchone()
            keep_perm = 1 if (existing and existing["permanent"]) else 0
            conn.execute(
                """
                INSERT OR REPLACE INTO conversation_pauses (
                    thread_id, user_hash, paused_until, permanent, reason, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (thread_id, user_hash, until.isoformat(), keep_perm, reason, current.isoformat()),
            )
        return self.get_pause_state(thread_id, now=current)

    def set_permanent_pause(
        self,
        thread_id: str,
        *,
        user_hash: str = "",
        permanent: bool = True,
        reason: str = "admin_pause",
        now: datetime | None = None,
    ) -> None:
        current = now or utc_now()
        with self._tx() as conn:
            if not permanent:
                conn.execute("DELETE FROM conversation_pauses WHERE thread_id = ?", (thread_id,))
                return
            conn.execute(
                """
                INSERT OR REPLACE INTO conversation_pauses (
                    thread_id, user_hash, paused_until, permanent, reason, updated_at
                ) VALUES (?, ?, ?, 1, ?, ?)
                """,
                (thread_id, user_hash, "", reason, current.isoformat()),
            )

    def clear_pause(self, thread_id: str) -> None:
        with self._tx() as conn:
            conn.execute("DELETE FROM conversation_pauses WHERE thread_id = ?", (thread_id,))

    def list_pauses(self, *, active_only: bool = True, now: datetime | None = None) -> list[dict[str, Any]]:
        current = now or utc_now()
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT * FROM conversation_pauses ORDER BY updated_at DESC"
            ).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            perm = bool(row["permanent"])
            until_dt = parse_iso(row["paused_until"])
            active = perm or (until_dt is not None and current < until_dt)
            if active_only and not active:
                continue
            items.append(
                {
                    "thread_id": str(row["thread_id"]),
                    "user_hash": str(row["user_hash"]),
                    "paused_until": str(row["paused_until"]),
                    "permanent": perm,
                    "active": active,
                    "reason": str(row["reason"]),
                    "updated_at": str(row["updated_at"]),
                }
            )
        return items

    def log_activity(self, level: str, event_type: str, detail: str, created_at: str | None = None) -> None:
        ts = created_at or utc_iso()
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO activity_logs (level, event_type, detail, created_at) VALUES (?, ?, ?, ?)",
                (level.upper(), event_type, detail[:2000], ts),
            )

    def get_recent_logs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT id, level, event_type, detail, created_at FROM activity_logs ORDER BY id DESC LIMIT ?",
                (max(1, min(500, limit)),),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_recent_events(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT * FROM processed_events ORDER BY created_at DESC LIMIT ?",
                (max(1, min(500, limit)),),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_events_for_date(self, report_date_local: str, tz_offset_hours: float = 7.0) -> list[dict[str, Any]]:
        tz = timezone(timedelta(hours=tz_offset_hours))
        try:
            day_start_local = datetime.strptime(report_date_local, "%Y-%m-%d").replace(tzinfo=tz)
        except ValueError:
            return []
        day_end_local = day_start_local + timedelta(days=1)
        start_utc = day_start_local.astimezone(timezone.utc)
        end_utc = day_end_local.astimezone(timezone.utc)
        with self._tx() as conn:
            rows = conn.execute("SELECT * FROM processed_events ORDER BY created_at ASC").fetchall()
        matched: list[dict[str, Any]] = []
        for r in rows:
            dt = parse_iso(r["created_at"])
            if dt and start_utc <= dt < end_utc:
                matched.append(dict(r))
        return matched

    def save_daily_report(
        self,
        *,
        report_date: str,
        summary: dict[str, Any],
        markdown_path: str,
        csv_path: str,
        sent_telegram: bool,
    ) -> None:
        with self._tx() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO daily_reports (
                    report_date, summary_json, markdown_path, csv_path, sent_telegram, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    report_date,
                    json.dumps(summary, ensure_ascii=False),
                    markdown_path,
                    csv_path,
                    1 if sent_telegram else 0,
                    utc_iso(),
                ),
            )

    def get_daily_report(self, report_date: str) -> dict[str, Any] | None:
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM daily_reports WHERE report_date = ?",
                (report_date,),
            ).fetchone()
        if row is None:
            return None
        data = dict(row)
        try:
            data["summary"] = json.loads(data.get("summary_json") or "{}")
        except ValueError:
            data["summary"] = {}
        return data

    def list_daily_reports(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT * FROM daily_reports ORDER BY report_date DESC LIMIT ?",
                (max(1, min(180, limit)),),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            try:
                item["summary"] = json.loads(item.get("summary_json") or "{}")
            except ValueError:
                item["summary"] = {}
            out.append(item)
        return out
