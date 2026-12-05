"""Background tasks for the cockpit with live streaming and SQLite persistence.

Long model operations (build, spec draft, review, address) run off the HTTP
request in a daemon thread. Clients can stream updates in real time via
Server-Sent Events (``GET /api/task/stream?id=...``) or poll ``GET /api/task``.
Recent task snapshots are also persisted in ``state.db`` (``background_tasks``)
so page reloads and server restarts retain recent run visibility.
"""

from __future__ import annotations

import contextvars
import json
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

PROGRESS_KEEP = 200
MAX_RETAINED_TASKS = 200

_STEP_RE = re.compile(r"\bstep\s+(\d+)\s*/\s*(\d+)\b", re.IGNORECASE)

_ENSURE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS background_tasks (
    id       TEXT PRIMARY KEY,
    kind     TEXT NOT NULL,
    target   TEXT NOT NULL,
    status   TEXT NOT NULL,
    started  REAL NOT NULL,
    finished REAL,
    error    TEXT NOT NULL DEFAULT '',
    metrics  TEXT NOT NULL DEFAULT '{}',
    result   TEXT
)
"""


class TaskCancelledError(Exception):
    """Raised inside a worker's progress callback when the task is cancelled."""


def _cancel_flag_path(root: Path | None, task_id: str) -> Path | None:
    if root is None or not task_id:
        return None
    safe = "".join(c for c in str(task_id) if c.isalnum() or c in ("-", "_"))
    if not safe:
        return None
    return root / "private" / f"cancel-task-{safe}.flag"


def cancel_persisted_task(root: Path, task_id: str) -> dict | None:
    """Shared CLI + Cockpit helper: write a cancel flag and mark the task cancelled in state.db."""
    flag = _cancel_flag_path(root, task_id)
    if flag is not None:
        try:
            flag.parent.mkdir(parents=True, exist_ok=True)
            flag.write_text("cancelled\n", encoding="utf-8")
        except OSError:
            pass  # best-effort cross-process cancel flag
    db_path = root / "state.db"
    if not db_path.exists():
        return None
    from ctx import db
    try:
        conn = db.connect(root)
        try:
            conn.execute(_ENSURE_TABLE_SQL)
            conn.execute(
                "UPDATE background_tasks SET status = 'cancelled', error = 'cancelled by user', "
                "finished = ? WHERE id = ? AND status = 'running'",
                (time.time(), task_id),
            )
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error:
        return None
    items = _load_persisted(root, task_id=task_id, limit=1)
    return items[0] if items else None


@dataclass
class Task:
    id: str
    kind: str
    target: str
    started: float = field(default_factory=time.time)
    finished: float | None = None
    status: str = "running"  # running | done | failed | cancelled
    result: dict | None = None
    error: str = ""
    lines: list[str] = field(default_factory=list)
    line_count: int = 0  # monotonic total of lines ever appended
    metrics: dict = field(default_factory=dict)
    version: int = 0  # bumped on every state/progress/metric update
    cancelled: bool = False
    thread_alive: bool = True

    def snapshot(self) -> dict:
        end = self.finished if self.finished is not None else time.time()
        return {
            "id": self.id, "kind": self.kind, "target": self.target,
            "status": self.status, "started": self.started,
            "elapsed": round(max(0.0, end - self.started), 1),
            "error": self.error, "result": self.result,
            "metrics": dict(self.metrics),
            "progress": list(self.lines[-PROGRESS_KEEP:]),
            "progress_total": self.line_count,
        }


def _persist_task(root: Path | None, snap: dict) -> None:
    if root is None:
        return
    db_path = root / "state.db"
    if not db_path.exists():
        return
    from ctx import db
    try:
        conn = db.connect(root)
        try:
            conn.execute(_ENSURE_TABLE_SQL)
            stored_metrics = dict(snap.get("metrics") or {})
            prog = list(snap.get("progress") or [])[-40:]
            if prog:
                stored_metrics["_progress"] = prog
                stored_metrics["_progress_total"] = int(snap.get("progress_total") or len(prog))
            conn.execute(
                "INSERT INTO background_tasks "
                "(id, kind, target, status, started, finished, error, metrics, result) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET "
                "status=excluded.status, finished=excluded.finished, "
                "error=excluded.error, metrics=excluded.metrics, result=excluded.result "
                "WHERE background_tasks.status = 'running'",
                (
                    snap["id"], snap["kind"], snap["target"], snap["status"],
                    float(snap["started"]),
                    float(snap["started"]) + float(snap.get("elapsed") or 0.0),
                    str(snap.get("error") or ""),
                    json.dumps(stored_metrics),
                    json.dumps(snap["result"]) if snap.get("result") is not None else None,
                ),
            )
            # Bounded retention: trim oldest finished tasks beyond MAX_RETAINED_TASKS.
            conn.execute(
                "DELETE FROM background_tasks WHERE status != 'running' AND id NOT IN ("
                "SELECT id FROM background_tasks ORDER BY started DESC LIMIT ?)",
                (MAX_RETAINED_TASKS,),
            )
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error:
        # Best-effort persistence: never fail a running background task on DB contention.
        pass


def _load_persisted(root: Path | None, task_id: str | None = None,
                    limit: int = 50) -> list[dict]:
    if root is None:
        return []
    db_path = root / "state.db"
    if not db_path.exists():
        return []
    from ctx import db
    try:
        conn = db.connect(root)
        try:
            conn.execute(_ENSURE_TABLE_SQL)
            if task_id is not None:
                rows = conn.execute(
                    "SELECT * FROM background_tasks WHERE id = ?", (task_id,)
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM background_tasks ORDER BY started DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return []
    out: list[dict] = []
    for row in rows:
        started = float(row["started"])
        finished = float(row["finished"]) if row["finished"] is not None else None
        status = str(row["status"])
        # A task persisted as "running" from a previous process is no longer live.
        if status == "running":
            status = "interrupted"
        end = finished if finished is not None else started
        try:
            metrics = json.loads(row["metrics"] or "{}")
        except (ValueError, TypeError):
            metrics = {}
        saved_progress = metrics.pop("_progress", []) if isinstance(metrics, dict) else []
        saved_total = metrics.pop("_progress_total", len(saved_progress)) if isinstance(metrics, dict) else 0
        try:
            result = json.loads(row["result"]) if row["result"] else None
        except (ValueError, TypeError):
            result = None
        out.append({
            "id": str(row["id"]), "kind": str(row["kind"]), "target": str(row["target"]),
            "status": status, "started": started,
            "elapsed": round(max(0.0, end - started), 1),
            "error": str(row["error"] or ""), "result": result,
            "metrics": metrics,
            "progress": saved_progress if isinstance(saved_progress, list) else [],
            "progress_total": int(saved_total or 0),
        })
    return out


def _emit_task_notification(root: Path | None, kind: str, target: str, *, ok: bool, error: str = "") -> None:
    """Best-effort outbound notification when a background task finishes or fails."""
    if root is None:
        return
    k = (kind or "").strip().lower()
    if ok:
        if "draft" in k:
            event = "spec_drafted"
            title = f"Spec drafted: {target}"
            msg = f"Background {kind} finished for {target}. Ready for review."
        else:
            event = "build_completed"
            title = f"Task completed: {target}"
            msg = f"Background {kind} finished cleanly for {target}."
    else:
        if "repair" in k:
            event = "ci_repair_needed"
            title = f"CI repair failed: {target}"
        else:
            event = "build_failed"
            title = f"Task failed: {target}"
        msg = f"Background {kind} failed for {target}: {error or 'unknown error'}"
    try:
        from ctx.notify import send_notification
        send_notification(root, event, title, msg, details={"kind": kind, "target": target})
    except Exception:  # noqa: BLE001 — notifications must never disrupt task completion
        pass


class TaskRunner:
    """Registry of in-flight and recent tasks with Condition-based SSE notifications."""

    def __init__(self, root: Path | None = None) -> None:
        self._root = Path(root) if root is not None else None
        self._lock = threading.Lock()
        self._persist_lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._seq = 0
        self._tasks: dict[str, Task] = {}

    def _save(self, snap: dict) -> None:
        with self._persist_lock:
            _persist_task(self._root, snap)

    def _prune_locked(self) -> None:
        if len(self._tasks) <= MAX_RETAINED_TASKS:
            return
        done_ids = [tid for tid, t in self._tasks.items() if t.status != "running"]
        for tid in done_ids[: len(self._tasks) - MAX_RETAINED_TASKS]:
            self._tasks.pop(tid, None)

    def start(self, kind: str, target: str, fn) -> str:
        """Run ``fn(progress)`` in a background thread; return the task id.

        ``progress(line, metrics=None)`` appends a line (and optional structured
        metrics such as step/tokens/cost) and wakes any SSE subscribers.
        """
        with self._cond:
            self._prune_locked()
            self._seq += 1
            task_id = f"{int(time.time())}-{self._seq}"
            task = Task(id=task_id, kind=kind, target=target, version=1)
            self._tasks[task_id] = task
            initial_snap = task.snapshot()
            self._cond.notify_all()
        self._save(initial_snap)

        last_persisted = [time.monotonic()]
        flag_path = _cancel_flag_path(self._root, task_id)

        def progress(line: str, metrics: dict | None = None) -> None:
            text = str(line)
            snap_to_save: dict | None = None
            with self._cond:
                if task.cancelled or (flag_path is not None and flag_path.exists()):
                    task.cancelled = True
                    if task.status == "running":
                        task.status = "cancelled"
                        task.error = "cancelled by user"
                        task.finished = time.time()
                        task.version += 1
                        snap_to_save = task.snapshot()
                        self._cond.notify_all()
                    if snap_to_save is not None:
                        self._save(snap_to_save)
                    raise TaskCancelledError("cancelled by user")
                task.lines.append(text)
                task.line_count += 1
                del task.lines[:-PROGRESS_KEEP]
                had_metrics = isinstance(metrics, dict) and bool(metrics)
                if had_metrics:
                    task.metrics.update(metrics)
                else:
                    match = _STEP_RE.search(text)
                    if match:
                        task.metrics["step"] = int(match.group(1))
                        task.metrics["max_steps"] = int(match.group(2))
                task.version += 1
                now_m = time.monotonic()
                if had_metrics or (now_m - last_persisted[0]) >= 5.0:
                    last_persisted[0] = now_m
                    snap_to_save = task.snapshot()
                self._cond.notify_all()
            if snap_to_save is not None:
                self._save(snap_to_save)

        def run() -> None:
            try:
                res = fn(progress)
                with self._cond:
                    if task.status != "running":
                        return
                    task.result = res
                    task.finished = time.time()
                    preview = task.snapshot()
                    preview["status"] = "done"
                self._save(preview)
                with self._cond:
                    if task.status == "running":
                        task.status = "done"
                        task.version += 1
                        self._cond.notify_all()
                _emit_task_notification(self._root, kind, target, ok=True)
            except TaskCancelledError:
                with self._cond:
                    if task.status == "running":
                        task.finished = time.time()
                        preview = task.snapshot()
                        preview["status"] = "cancelled"
                        preview["error"] = "cancelled by user"
                    else:
                        preview = task.snapshot()
                self._save(preview)
                with self._cond:
                    if task.status == "running":
                        task.status = "cancelled"
                        task.error = "cancelled by user"
                        task.version += 1
                        self._cond.notify_all()
            except Exception as exc:  # noqa: BLE001 — surfaced to the poller/stream
                msg = (str(exc).splitlines()[0][:400]
                       if str(exc) else type(exc).__name__)
                with self._cond:
                    if task.status != "running":
                        return
                    task.error = msg
                    task.finished = time.time()
                    preview = task.snapshot()
                    preview["status"] = "failed"
                self._save(preview)
                with self._cond:
                    if task.status == "running":
                        task.status = "failed"
                        task.version += 1
                        self._cond.notify_all()
                _emit_task_notification(self._root, kind, target, ok=False, error=msg)
            finally:
                if flag_path is not None:
                    try:
                        flag_path.unlink(missing_ok=True)
                    except OSError:
                        pass  # best-effort cleanup of cancel flag
                with self._cond:
                    task.thread_alive = False
                    self._cond.notify_all()

        ctx = contextvars.copy_context()
        threading.Thread(target=ctx.run, args=(run,), daemon=True,
                         name=f"stead-task-{task_id}").start()
        return task_id

    def cancel(self, task_id: str) -> dict | None:
        """Signal a running task to stop and persist cancellation."""
        with self._cond:
            task = self._tasks.get(task_id)
            if task is None:
                if self._root is not None:
                    return cancel_persisted_task(self._root, task_id)
                return None
            if task.status != "running":
                return task.snapshot()
            task.cancelled = True
            task.status = "cancelled"
            task.error = "cancelled by user"
            task.finished = time.time()
            task.lines.append("cancelled by user")
            task.line_count += 1
            task.version += 1
            snap = task.snapshot()
            self._cond.notify_all()
        if self._root is not None:
            flag = _cancel_flag_path(self._root, task_id)
            if flag is not None:
                try:
                    flag.parent.mkdir(parents=True, exist_ok=True)
                    flag.write_text("cancelled\n", encoding="utf-8")
                except OSError:
                    pass  # best-effort cancel flag write
        self._save(snap)
        return snap

    def get(self, task_id: str) -> dict | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is not None:
                return task.snapshot()
        persisted = _load_persisted(self._root, task_id=task_id)
        return persisted[0] if persisted else None

    def wait_change(self, task_id: str, last_version: int,
                    timeout: float = 15.0) -> tuple[int, dict | None]:
        """Block until ``task_id`` advances past ``last_version`` or ``timeout`` expires."""
        with self._cond:
            task = self._tasks.get(task_id)
            if task is None:
                persisted = _load_persisted(self._root, task_id=task_id)
                if persisted:
                    return last_version + 1, persisted[0]
                return last_version, None
            if task.version == last_version and task.status == "running":
                self._cond.wait(timeout=timeout)
                task = self._tasks.get(task_id)
                if task is None:
                    return last_version, None
            return task.version, task.snapshot()

    def list(self) -> list[dict]:
        with self._lock:
            live = {tid: t.snapshot() for tid, t in self._tasks.items()}
        for item in _load_persisted(self._root):
            live.setdefault(item["id"], item)
        return sorted(live.values(), key=lambda t: t["started"], reverse=True)[:MAX_RETAINED_TASKS]

    def active_targets(self) -> set[str]:
        """The targets of tasks still running (or whose worker thread has not exited),
        so deletion refuses to touch a contribution a background task is using."""
        with self._lock:
            return {task.target for task in self._tasks.values()
                    if task.status == "running" or task.thread_alive}

    def wait_all(self, timeout: float = 5.0) -> bool:
        """Wait until all spawned worker threads finish persistence and cleanup."""
        deadline = time.monotonic() + max(0.0, float(timeout))
        with self._cond:
            while any(task.thread_alive for task in self._tasks.values()):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._cond.wait(timeout=remaining)
            return True
