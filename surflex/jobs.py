"""The processing queue: three lanes of worker threads (quick media work with ffmpeg, the models, and the
slow low-speed encodes), with each job's progress stored in the database so the Server page can show it live.
A job that needs the GPU while it is unavailable (GPU-only mode) is parked as "waiting" and tried again
every couple of minutes; the stages after it wait with it."""

from __future__ import annotations

import logging
import shutil
import threading
import time
import traceback
from typing import TYPE_CHECKING, Any

from . import timewords
from .db import DB, SYSTEM, jdump, jload, now
from .gpu import NeedGPU
from .pipeline import CRITICAL, LABELS, LANE, LANES, Pipeline, Skip, next_stage, stages_for

if TYPE_CHECKING:
    from .changes import Changes

log = logging.getLogger("surflex.jobs")


GPU_RETRY = 120  # seconds before a job waiting for the GPU is tried again


class Queue:
    def __init__(self, db: DB, pipeline: Pipeline, tz: str = "UTC", changes: "Changes | None" = None):
        self.db = db
        self.p = pipeline
        self.tz = timewords.zone(tz)
        self.changes = changes
        self.stop = threading.Event()
        self.wake = {lane: threading.Event() for lane in LANES}
        self.threads: list[threading.Thread] = []
        self.current: dict[str, int | None] = {lane: None for lane in LANES}
        self.paused = False

    # ------------------------------------------------------------------ control

    def start(self) -> None:
        self.db.x("UPDATE jobs SET state='queued', progress=0, started=NULL WHERE state='running'")
        for lane in LANES:
            t = threading.Thread(target=self._loop, args=(lane,), name=f"surflex-{lane}", daemon=True)
            t.start()
            self.threads.append(t)
        t = threading.Thread(target=self._gpu_retry, name="surflex-gpu-retry", daemon=True)
        t.start()
        self.threads.append(t)

    def _gpu_retry(self) -> None:
        while not self.stop.wait(30):
            try:
                n = self.db.x("UPDATE jobs SET state='queued', progress=0, started=NULL "
                              "WHERE state='waiting' AND finished < ?", (now() - GPU_RETRY,)).rowcount
            except Exception:
                log.exception("requeueing GPU jobs failed")
                continue
            if n:
                for e in self.wake.values():
                    e.set()

    def shutdown(self) -> None:
        self.stop.set()
        for e in self.wake.values():
            e.set()

    def enqueue(self, item_id: str, stage: str, only: bool = False) -> None:
        if self.db.val("SELECT missing FROM items WHERE id=?", (item_id,)) == 2:  # in the trash
            return
        if self.db.one("SELECT id FROM jobs WHERE item_id=? AND stage=? AND state IN ('queued','running','waiting')",
                       (item_id, stage)):
            return
        lane = LANE[stage]
        self.db.x("INSERT INTO jobs(item_id, stage, lane, state, created, only) VALUES(?,?,?,?,?,?)",
                  (item_id, stage, lane, "queued", now(), 1 if only else 0))
        self.wake[lane].set()

    def process(self, item_id: str, from_stage: str | None = None) -> None:
        """(Re)run an item's pipeline from the start or from one stage."""
        it = self.db.one("SELECT kind, missing FROM items WHERE id=?", (item_id,))
        if not it or it["missing"] == 2:
            return
        stages = stages_for(it["kind"])
        stage = from_stage if from_stage in stages else stages[0]
        self.db.x("DELETE FROM jobs WHERE item_id=? AND state IN ('queued','waiting','failed','skipped','done')",
                  (item_id,))
        self.db.x("UPDATE items SET status='processing', error=NULL WHERE id=?", (item_id,))
        self.enqueue(item_id, stage)

    def retry(self, job_id: int) -> None:
        j = self.db.one("SELECT * FROM jobs WHERE id=?", (job_id,))
        if j and j["state"] in ("failed", "skipped", "done", "waiting"):
            self.db.x("UPDATE jobs SET state='queued', progress=0, error=NULL, note='', started=NULL, finished=NULL "
                      "WHERE id=?", (job_id,))
            self.wake[j["lane"]].set()

    def retry_failed(self) -> int:
        n = self.db.x("UPDATE jobs SET state='queued', progress=0, error=NULL, started=NULL, finished=NULL "
                      "WHERE state='failed'").rowcount
        for e in self.wake.values():
            e.set()
        return n

    def clear_finished(self) -> int:
        return self.db.x("DELETE FROM jobs WHERE state IN ('done','skipped') AND finished < ?",
                         (now() - 3600,)).rowcount

    # ------------------------------------------------------------------ workers

    def _claim(self, lane: str) -> dict[str, Any] | None:
        if self.paused:
            return None
        with self.db.tx():
            j = self.db.one("SELECT * FROM jobs WHERE state='queued' AND lane=? ORDER BY id LIMIT 1", (lane,))
            if not j:
                return None
            self.db.x("UPDATE jobs SET state='running', started=?, progress=0 WHERE id=?", (now(), j["id"]))
        return j

    def _loop(self, lane: str) -> None:
        while not self.stop.is_set():
            try:
                j = self._claim(lane)
            except Exception:
                log.exception("claim failed")
                j = None
            if not j:
                self.wake[lane].wait(5)
                self.wake[lane].clear()
                continue
            self.current[lane] = j["id"]
            try:
                self._run(j)
            finally:
                self.current[lane] = None

    def _run(self, j: dict[str, Any]) -> None:
        last = [0.0]

        def report(frac: float) -> None:
            t = time.time()
            if t - last[0] >= 1:
                last[0] = t
                self.db.x("UPDATE jobs SET progress=? WHERE id=?", (round(frac, 4), j["id"]))

        item = self.db.one("SELECT id, kind, title FROM items WHERE id=?", (j["item_id"],))
        if not item:
            self.db.x("DELETE FROM jobs WHERE id=?", (j["id"],))
            return
        log.info("%s: %s", LABELS.get(j["stage"], j["stage"]), item["title"])
        state, note, error = "done", "", None
        try:
            note = self.p.run(j["stage"], j["item_id"], report)
        except Skip as e:
            state, note = "skipped", str(e)
        except NeedGPU as e:
            state, note = "waiting", f"waiting for the GPU: {e}"
        except Exception as e:  # noqa: BLE001 - one bad file must not stop the queue
            state, error = "failed", f"{type(e).__name__}: {e}"[:500]
            log.warning("%s failed for %s: %s", j["stage"], item["title"], error)
            log.debug(traceback.format_exc())
        if self.db.val("SELECT missing FROM items WHERE id=?", (j["item_id"],)) == 2:
            # Deleted while this ran: what it wrote went to a fresh folder the trash doesn't hold. Drop it;
            # restoring the title runs this stage again.
            self.db.x("DELETE FROM jobs WHERE id=?", (j["id"],))
            shutil.rmtree(self.p.dir(j["item_id"]), ignore_errors=True)
            return
        from .changes import title_for
        ts = now()
        try:          # reads the title's folder, so before the transaction: nothing else can write during one
            self.p.measure(j["item_id"])
        except Exception:  # noqa: BLE001 - only the storage figure would be stale
            log.debug("measuring %s failed", j["item_id"], exc_info=True)
        with self.db.tx():
            prev = self.db.one(
                "SELECT id, title, kind, series, season, episode, status, library_id FROM items WHERE id=?",
                (j["item_id"],),
            )
            self.db.x("UPDATE jobs SET state=?, note=?, error=?, finished=?, progress=? WHERE id=?",
                      (state, (note or "")[:300], error, ts, 1.0 if state == "done" else 0, j["id"]))
            if state == "failed" and j["stage"] in CRITICAL:
                self.db.x("UPDATE items SET status='error', error=?, updated=? WHERE id=?", (error, ts, j["item_id"]))
                if self.changes and prev:
                    self.changes.record("metadata.failed", object=f"title:{prev['id']}", title=title_for(prev),
                                        summary=error or "Processing failed", actor=SYSTEM,
                                        library_id=prev["library_id"],
                                        fetch={"tool": "get_title", "arguments": {"id": prev["id"]}}, at=ts)
                return
            if state == "waiting":
                # It plays already (only probe/package/photo are needed for that); the extras come later.
                if j["stage"] not in CRITICAL:
                    self.db.x("UPDATE items SET status='ready', error=NULL WHERE id=? AND status='processing'",
                              (j["item_id"],))
                return
            if j.get("only"):
                if self.changes and prev:
                    self._catchup_done(j["stage"], prev, state, ts)
                return
            nxt = next_stage(item["kind"], j["stage"])
            if nxt:
                iid = j["item_id"]
                self.db.after(lambda i=iid, s=nxt: self.enqueue(i, s))
            if not nxt or LANE[nxt] == "encode":  # low-speed versions are extra; the title is ready without them
                self.db.x("UPDATE items SET status='ready', error=NULL, updated=? WHERE id=?", (ts, j["item_id"]))
                if self.changes and prev and prev["status"] != "ready":
                    self.changes.record("metadata.done", object=f"title:{prev['id']}", title=title_for(prev),
                                        summary="Metadata finished", actor=SYSTEM, library_id=prev["library_id"],
                                        fetch={"tool": "get_title", "arguments": {"id": prev["id"]}}, at=ts)

    def _catchup_done(self, stage: str, prev: dict[str, Any], state: str, ts: float) -> None:
        from .changes import title_for
        assert self.changes is not None
        key = f"catchup:{stage}"
        batch = jload(self.db.get_meta(key), None) or {"total": 1, "done": 0, "libs": [], "last_id": prev["id"], "last_title": title_for(prev)}
        if state == "done":
            batch["done"] = int(batch.get("done", 0)) + 1
            if prev.get("library_id") and prev["library_id"] not in batch["libs"]:
                batch["libs"].append(prev["library_id"])
            batch["last_id"] = prev["id"]
            batch["last_title"] = title_for(prev)
        left = self.db.val("SELECT COUNT(*) FROM jobs WHERE stage=? AND only=1 AND state IN ('queued','running','waiting')", (stage,), 0)
        if left > 0:
            self.db.set_meta(key, jdump(batch))
            return
        self.db.x("DELETE FROM meta WHERE key=?", (key,))
        if batch["done"] <= 0:
            return
        label = LABELS.get(stage, stage)
        libs = batch.get("libs") or []
        lib_id = libs[0] if len(libs) == 1 else None
        if batch["done"] == 1:
            self.changes.record("metadata.done", object=f"title:{batch['last_id']}", title=batch["last_title"],
                                summary=f"{label} finished", actor=SYSTEM, library_id=lib_id,
                                admin_only=lib_id is None,
                                fetch={"tool": "get_title", "arguments": {"id": batch["last_id"]}}, at=ts)
        else:
            self.changes.record("metadata.done", object="", title=label,
                                summary=f"Finished for {batch['done']} titles", actor=SYSTEM,
                                library_id=lib_id, admin_only=lib_id is None,
                                fetch={"tool": "list_titles", "arguments": {"from": timewords.iso(ts, self.tz)}}, at=ts)

    # ------------------------------------------------------------------ views

    def list(self, state: str | None = None, limit: int = 200,
             from_: str | None = None, to: str | None = None, by: str | None = None) -> list[dict[str, Any]]:
        conds, targs = timewords.within(from_, to, by, self.tz, created="j.created",
                                        updated="COALESCE(j.finished, j.started, j.created)")
        where = " AND ".join(["(? IS NULL OR j.state=?)", *conds])
        order = "CASE j.state WHEN 'running' THEN 0 WHEN 'queued' THEN 1 WHEN 'waiting' THEN 2 WHEN 'failed' THEN 3 " \
                "ELSE 4 END, CASE WHEN j.state IN ('queued','running','waiting') THEN j.id END ASC, j.finished DESC"
        rows = self.db.q(f"SELECT j.*, i.title, i.kind FROM jobs j JOIN items i ON i.id=j.item_id "
                         f"WHERE {where} ORDER BY {order} LIMIT ?", (state, state, *targs, limit))
        for r in rows:
            r["label"] = LABELS.get(r["stage"], r["stage"])
            r["created_at"] = timewords.iso(r["created"], self.tz)
            r["updated_at"] = timewords.iso(r["finished"] or r["started"] or r["created"], self.tz)
        return rows

    def counts(self) -> dict[str, int]:
        out = {"queued": 0, "running": 0, "waiting": 0, "failed": 0, "done": 0, "skipped": 0}
        for r in self.db.q("SELECT state, COUNT(*) n FROM jobs GROUP BY state"):
            out[r["state"]] = r["n"]
        return out
