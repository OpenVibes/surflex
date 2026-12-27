"""Standalone Pingdesk alert sender with a transactional SQLite outbox.

Copy this single file into any Python 3.11+ app (stdlib only, no shared package).
Set NOTIFY_URL and NOTIFY_KEY (scope `post`) to turn it on; empty means off and
nothing is written to the outbox.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import random
import sqlite3
import threading
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

__all__ = ["Notifier", "init_outbox", "OUTBOX_SCHEMA"]

log = logging.getLogger("notify")

MAX_BATCH = 100
MAX_SUMMARY = 200
MAX_REJECTED_KEEP = 200
USER_AGENT = "notify.py/1"

OUTBOX_SCHEMA = """
CREATE TABLE IF NOT EXISTS notify_outbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  payload TEXT NOT NULL,
  created_at REAL NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  next_try_at REAL NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  last_error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_notify_outbox_due
  ON notify_outbox(status, next_try_at, id);
"""


def init_outbox(conn: sqlite3.Connection) -> None:
    """Create the notify_outbox table and index idempotently."""
    conn.executescript(OUTBOX_SCHEMA)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow redirects so NOTIFY_KEY is never sent anywhere except NOTIFY_URL."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _valid_base_url(raw: str) -> str:
    url = (raw or "").strip().rstrip("/")
    if not url:
        return ""
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        log.warning("Ignoring invalid NOTIFY_URL (must be http:// or https:// with a host)")
        return ""
    return url


def _zone(name: str) -> Any:
    try:
        return ZoneInfo((name or "UTC").strip())
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        return timezone.utc


def _clean_summary(text: str, fallback: str) -> str:
    clean = " ".join((text or "").split())
    if not clean:
        clean = fallback
    if len(clean) <= MAX_SUMMARY:
        return clean
    return clean[: MAX_SUMMARY - 1].rstrip() + "…"


def _whole_text(text: str) -> str:
    """Replace half characters (a cut emoji), which neither SQLite nor UTF-8 can hold."""
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def _retry_after(headers: Any) -> float | None:
    if not headers:
        return None
    raw = headers.get("Retry-After")
    if not raw:
        return None
    try:
        secs = float(raw.strip())
        return max(1.0, min(300.0, secs))
    except ValueError:
        return None


def _backoff(attempts: int, retry_after: float | None = None) -> float:
    if retry_after is not None:
        return retry_after
    base = min(300.0, 2.0 * (2 ** min(max(attempts - 1, 0), 8)))
    return base * random.uniform(0.8, 1.2)


class Notifier:
    """Transactional outbox + background sender for Pingdesk alerts."""

    def __init__(
        self,
        app: str,
        db_path: str | Path,
        url: str = "",
        key: str = "",
        tz: str = "UTC",
        batch_size: int = 50,
        poll_seconds: float = 2.0,
        timeout: float = 10.0,
        max_pending: int = 10_000,
    ) -> None:
        self.app = (app or "").strip().lower()
        self.db_path = Path(db_path)
        self.url = _valid_base_url(url)
        self.key = (key or "").strip()
        self.tz = tz or "UTC"
        self.batch_size = max(1, min(MAX_BATCH, int(batch_size)))
        self.poll_seconds = max(0.05, float(poll_seconds))
        self.timeout = max(0.5, float(timeout))
        self.max_pending = max(1, int(max_pending))

        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._state_lock = threading.Lock()
        self._last_sent_at: float | None = None
        self._last_error: str = ""

    @classmethod
    def from_env(
        cls,
        app: str,
        db_path: str | Path,
        tz: str = "UTC",
        **kwargs: Any,
    ) -> "Notifier":
        return cls(
            app=app,
            db_path=db_path,
            url=os.environ.get("NOTIFY_URL", ""),
            key=os.environ.get("NOTIFY_KEY", ""),
            tz=tz,
            **kwargs,
        )

    @property
    def enabled(self) -> bool:
        return bool(self.app and self.url and self.key)

    @property
    def endpoint(self) -> str:
        return f"{self.url}/api/v1/alerts"

    # ---------------------------------------------------------------- enqueue

    def enqueue(
        self,
        conn: sqlite3.Connection,
        *,
        kind: str,
        object: str = "",  # noqa: A002
        summary: str,
        actor: dict[str, Any],
        needs: str | None = None,
        priority: str = "normal",
        fetch: dict[str, Any] | None = None,
        at: str | None = None,
    ) -> int | None:
        """Write one alert row inside the caller's open SQLite transaction.

        Never calls conn.commit(). Returns the outbox row id, or None when disabled.
        """
        if not self.enabled:
            return None

        full_kind = (kind or "").strip().lower()
        if full_kind and not full_kind.startswith(f"{self.app}."):
            full_kind = f"{self.app}.{full_kind}"

        actor_type = str((actor or {}).get("type") or "app")
        actor_name = str((actor or {}).get("name") or self.app)[:60]
        actor_via = str((actor or {}).get("via") or "system")
        resolved_needs = needs if needs in ("agent", "info") else ("agent" if actor_type == "me" else "info")
        resolved_priority = priority if priority in ("urgent", "normal", "low") else "normal"
        now = time.time()
        at_str = at or datetime.fromtimestamp(now, _zone(self.tz)).isoformat(timespec="seconds")

        body: dict[str, Any] = {
            "app": self.app,
            "kind": full_kind,
            "object": str(object or "")[:128],
            "summary": _clean_summary(summary, full_kind),
            "actor": {"type": actor_type, "name": actor_name, "via": actor_via},
            "needs": resolved_needs,
            "priority": resolved_priority,
            "fetch": fetch,
            "at": at_str,
        }
        payload = _whole_text(json.dumps(body, ensure_ascii=False, separators=(",", ":")))

        self._enforce_cap(conn)
        cur = conn.execute(
            "INSERT INTO notify_outbox(payload, created_at, attempts, next_try_at, status, last_error) "
            "VALUES (?, ?, 0, ?, 'pending', '')",
            (payload, now, now),
        )
        return int(cur.lastrowid)

    def _enforce_cap(self, conn: sqlite3.Connection) -> None:
        row = conn.execute("SELECT COUNT(*) FROM notify_outbox WHERE status='pending'").fetchone()
        pending = int(row[0]) if row else 0
        if pending < self.max_pending:
            return
        drop = pending - self.max_pending + 1
        # Drop oldest info rows first, then oldest remaining rows.
        rows = conn.execute(
            "SELECT id, payload FROM notify_outbox WHERE status='pending' ORDER BY id ASC LIMIT ?",
            (max(drop * 4, 200),),
        ).fetchall()
        info_ids: list[int] = []
        other_ids: list[int] = []
        for r in rows:
            try:
                is_info = json.loads(r[1]).get("needs") == "info"
            except (ValueError, TypeError):
                is_info = True
            (info_ids if is_info else other_ids).append(int(r[0]))
        victims = (info_ids + other_ids)[:drop]
        if victims:
            marks = ",".join("?" * len(victims))
            conn.execute(f"DELETE FROM notify_outbox WHERE id IN ({marks})", victims)
            log.warning("notify_outbox cap (%d) reached; dropped %d oldest row(s)", self.max_pending, len(victims))

    # ---------------------------------------------------------------- background loop

    def wake(self) -> None:
        """Signal the background worker to flush soon after a commit."""
        self._wake.set()

    def start(self) -> None:
        """Start the daemon background sender thread (no-op when disabled)."""
        if not self.enabled:
            return
        with self._state_lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name=f"notify-{self.app}", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Stop the background sender thread cleanly."""
        self._stop.set()
        self._wake.set()
        with self._state_lock:
            th = self._thread
        if th and th.is_alive():
            th.join(timeout=timeout)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                res = self.flush_once()
                if res["sent"] or res["rejected"]:
                    # Drain another batch right away if there is more due work.
                    if self._has_due():
                        continue
            except Exception as e:  # noqa: BLE001
                self._record_error(f"{type(e).__name__}: {e}")
                log.warning("notify loop error: %s", e)
            self._wake.wait(self.poll_seconds)
            self._wake.clear()

    # ---------------------------------------------------------------- delivery

    def _open_db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        init_outbox(conn)
        return conn

    def _has_due(self) -> bool:
        try:
            with self._open_db() as conn:
                row = conn.execute(
                    "SELECT 1 FROM notify_outbox WHERE status='pending' AND next_try_at <= ? LIMIT 1",
                    (time.time(),),
                ).fetchone()
                return row is not None
        except sqlite3.Error:
            return False

    def flush_once(self) -> dict[str, int]:
        """Synchronously send up to batch_size due rows. Safe for tests and the worker loop."""
        counts = {"sent": 0, "rejected": 0, "retry": 0}
        if not self.enabled:
            return counts
        now = time.time()
        with self._open_db() as conn:
            rows = conn.execute(
                "SELECT id, payload, attempts, created_at FROM notify_outbox "
                "WHERE status='pending' AND next_try_at <= ? ORDER BY id ASC LIMIT ?",
                (now, self.batch_size),
            ).fetchall()
        if not rows:
            return counts
        items = [dict(r) for r in rows]
        self._send_items(items, counts)
        return counts

    def _alert_key(self, row: dict[str, Any]) -> str:
        """Stable across retries; the time keeps a restored or second outbox from reusing old keys."""
        return f"{self.app}:{row['id']}:{int(float(row['created_at']) * 1000)}"

    def _send_items(self, items: list[dict[str, Any]], counts: dict[str, int]) -> None:
        alerts: list[dict[str, Any]] = []
        key_to_row: dict[str, dict[str, Any]] = {}
        bad_rows: list[tuple[int, str]] = []

        for r in items:
            key = self._alert_key(r)
            try:
                obj = json.loads(r["payload"])
                if not isinstance(obj, dict):
                    raise ValueError("outbox payload is not an object")
            except (ValueError, TypeError) as e:
                bad_rows.append((int(r["id"]), f"corrupt payload: {e}"))
                continue
            obj["key"] = key
            alerts.append(obj)
            key_to_row[key] = r

        if bad_rows:
            self._mark_rejected(bad_rows)
            counts["rejected"] += len(bad_rows)
        if not alerts:
            return

        status, body, retry_after, err = self._post({"alerts": alerts})

        if status == 200 and isinstance(body, dict):
            accepted_ids: list[int] = []
            rejected_rows: list[tuple[int, str]] = []
            seen: set[str] = set()
            for entry in body.get("accepted") or []:
                k = str(entry.get("key") or "")
                if k in key_to_row:
                    seen.add(k)
                    accepted_ids.append(int(key_to_row[k]["id"]))
            for entry in body.get("rejected") or []:
                k = str(entry.get("key") or "")
                if k in key_to_row:
                    seen.add(k)
                    rejected_rows.append((int(key_to_row[k]["id"]), str(entry.get("error") or "rejected")[:500]))
            missing = [r for k, r in key_to_row.items() if k not in seen]

            if accepted_ids:
                self._delete_ids(accepted_ids)
                counts["sent"] += len(accepted_ids)
                with self._state_lock:
                    self._last_sent_at = time.time()
                    self._last_error = ""
            if rejected_rows:
                self._mark_rejected(rejected_rows)
                counts["rejected"] += len(rejected_rows)
                self._record_error(rejected_rows[-1][1])
            if missing:
                self._schedule_retry(missing, "missing from server response", None)
                counts["retry"] += len(missing)
            return

        if status in (400, 422):
            if len(items) > 1:
                # Isolate bad rows so one malformed payload cannot block valid ones.
                for single in items:
                    if self._alert_key(single) in key_to_row:
                        self._send_items([single], counts)
                return
            self._mark_rejected([(int(items[0]["id"]), err or f"HTTP {status}")])
            counts["rejected"] += 1
            self._record_error(err or f"HTTP {status}")
            return

        # Network error, timeout, redirect refusal, 401/403/404, 429, 5xx → retry with backoff.
        self._schedule_retry(list(key_to_row.values()), err or f"HTTP {status}", retry_after)
        counts["retry"] += len(key_to_row)
        self._record_error(err or f"HTTP {status}")

    def _post(self, payload: dict[str, Any]) -> tuple[int, Any, float | None, str]:
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        req = urllib.request.Request(
            self.endpoint,
            data=data,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.key}",
                "Content-Type": "application/json",
                "User-Agent": USER_AGENT,
            },
        )
        try:
            with _OPENER.open(req, timeout=self.timeout) as resp:
                raw = resp.read()
                try:
                    parsed = json.loads(raw.decode("utf-8")) if raw else {}
                except ValueError:
                    return int(resp.status), None, None, "invalid JSON response"
                return int(resp.status), parsed, None, ""
        except urllib.error.HTTPError as e:
            code = int(e.code)
            retry_after = _retry_after(e.headers) if code == 429 else None
            detail = f"HTTP {code}"
            try:
                raw = e.read()
                parsed = json.loads(raw.decode("utf-8")) if raw else {}
                if isinstance(parsed, dict) and parsed.get("detail"):
                    detail = f"HTTP {code}: {parsed['detail']}"
            except Exception:  # noqa: BLE001
                pass
            if 300 <= code < 400:
                detail = f"HTTP {code}: redirect refused"
            return code, None, retry_after, detail[:500]
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            return 0, None, None, f"{type(e).__name__}: {e}"[:500]

    def _delete_ids(self, ids: list[int]) -> None:
        marks = ",".join("?" * len(ids))
        with self._open_db() as conn:
            conn.execute(f"DELETE FROM notify_outbox WHERE id IN ({marks})", ids)

    def _mark_rejected(self, rows: list[tuple[int, str]]) -> None:
        with self._open_db() as conn:
            conn.executemany(
                "UPDATE notify_outbox SET status='rejected', last_error=? WHERE id=?",
                [(err, rid) for rid, err in rows],
            )
            conn.execute(
                "DELETE FROM notify_outbox WHERE status='rejected' AND id NOT IN ("
                "SELECT id FROM notify_outbox WHERE status='rejected' ORDER BY id DESC LIMIT ?)",
                (MAX_REJECTED_KEEP,),
            )

    def _schedule_retry(self, rows: list[dict[str, Any]], error: str, retry_after: float | None) -> None:
        now = time.time()
        updates = []
        for r in rows:
            attempts = int(r["attempts"]) + 1
            delay = _backoff(attempts, retry_after)
            updates.append((attempts, now + delay, error[:500], int(r["id"])))
        with self._open_db() as conn:
            conn.executemany(
                "UPDATE notify_outbox SET attempts=?, next_try_at=?, last_error=? WHERE id=?",
                updates,
            )

    def _record_error(self, msg: str) -> None:
        with self._state_lock:
            self._last_error = msg[:500]

    def stats(self) -> dict[str, Any]:
        pending = 0
        rejected = 0
        if self.db_path.exists():
            try:
                with self._open_db() as conn:
                    pending = int(
                        conn.execute("SELECT COUNT(*) FROM notify_outbox WHERE status='pending'").fetchone()[0]
                    )
                    rejected = int(
                        conn.execute("SELECT COUNT(*) FROM notify_outbox WHERE status='rejected'").fetchone()[0]
                    )
            except sqlite3.Error:
                pass
        with self._state_lock:
            last_sent = self._last_sent_at
            last_err = self._last_error
        return {
            "enabled": self.enabled,
            "pending": pending,
            "rejected": rejected,
            "last_sent_at": (
                datetime.fromtimestamp(last_sent, _zone(self.tz)).isoformat(timespec="seconds") if last_sent else None
            ),
            "last_error": last_err,
        }
