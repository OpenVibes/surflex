"""The processing queue: two lanes of worker threads (media work with ffmpeg, and the models), with
each job's progress stored in the database so the Server page can show it live."""

from __future__ import annotations

import logging
import threading
import time
import traceback
from typing import Any

from .db import DB, jdump, jload, now
from .pipeline import CRITICAL, LABELS, LANE, Pipeline, Skip, next_stage, stages_for

log = logging.getLogger("surflex.jobs")


class Queue:
    def __init__(self, db: DB, pipeline: Pipeline):
        self.db = db
        self.p = pipeline
        self.stop = threading.Event()
        self.wake = {"media": threading.Event(), "ml": threading.Event()}
        self.threads: list[threading.Thread] = []
        self.current: dict[str, int | None] = {"media": None, "ml": None}
        self.paused = False

    # ------------------------------------------------------------------ control

    def start(self) -> None:
        self.db.x("UPDATE jobs SET state='queued', progress=0, started=NULL WHERE state='running'")
        for lane in ("media", "ml"):
            t = threading.Thread(target=self._loop, args=(lane,), name=f"surflex-{lane}", daemon=True)
            t.start()
            self.threads.append(t)

    def shutdown(self) -> None:
        self.stop.set()
        for e in self.wake.values():
            e.set()

    def enqueue(self, item_id: str, stage: str) -> None:
        if self.db.one("SELECT id FROM jobs WHERE item_id=? AND stage=? AND state IN ('queued','running')",
                       (item_id, stage)):
            return
        lane = LANE[stage]
        self.db.x("INSERT INTO jobs(item_id, stage, lane, state, created) VALUES(?,?,?,?,?)",
                  (item_id, stage, lane, "queued", now()))
        self.wake[lane].set()

    def process(self, item_id: str, from_stage: str | None = None) -> None:
        """(Re)run an item's pipeline from the start or from one stage."""
        it = self.db.one("SELECT kind FROM items WHERE id=?", (item_id,))
        if not it:
            return
        stages = stages_for(it["kind"])
        stage = from_stage if from_stage in stages else stages[0]
        self.db.x("DELETE FROM jobs WHERE item_id=? AND state IN ('queued','failed','skipped','done')", (item_id,))
        self.db.x("UPDATE items SET status='processing', error=NULL WHERE id=?", (item_id,))
        self.enqueue(item_id, stage)

    def retry(self, job_id: int) -> None:
        j = self.db.one("SELECT * FROM jobs WHERE id=?", (job_id,))
        if j and j["state"] in ("failed", "skipped", "done"):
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
        except Exception as e:  # noqa: BLE001 - one bad file must not stop the queue
            state, error = "failed", f"{type(e).__name__}: {e}"[:500]
            log.warning("%s failed for %s: %s", j["stage"], item["title"], error)
            log.debug(traceback.format_exc())
        self.db.x("UPDATE jobs SET state=?, note=?, error=?, finished=?, progress=? WHERE id=?",
                  (state, (note or "")[:300], error, now(), 1.0 if state == "done" else 0, j["id"]))
        if state == "failed" and j["stage"] in CRITICAL:
            self.db.x("UPDATE items SET status='error', error=? WHERE id=?", (error, j["item_id"]))
            return
        nxt = next_stage(item["kind"], j["stage"])
        if nxt:
            self.enqueue(j["item_id"], nxt)
        else:
            self.db.x("UPDATE items SET status='ready', error=NULL WHERE id=?", (j["item_id"],))

    # ------------------------------------------------------------------ views

    def list(self, state: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        order = "CASE j.state WHEN 'running' THEN 0 WHEN 'queued' THEN 1 WHEN 'failed' THEN 2 ELSE 3 END, " \
                "CASE WHEN j.state IN ('queued','running') THEN j.id END ASC, j.finished DESC"
        rows = self.db.q(f"SELECT j.*, i.title, i.kind FROM jobs j JOIN items i ON i.id=j.item_id "
                         f"WHERE (? IS NULL OR j.state=?) ORDER BY {order} LIMIT ?", (state, state, limit))
        for r in rows:
            r["label"] = LABELS.get(r["stage"], r["stage"])
        return rows

    def counts(self) -> dict[str, int]:
        out = {"queued": 0, "running": 0, "failed": 0, "done": 0, "skipped": 0}
        for r in self.db.q("SELECT state, COUNT(*) n FROM jobs GROUP BY state"):
            out[r["state"]] = r["n"]
        return out
