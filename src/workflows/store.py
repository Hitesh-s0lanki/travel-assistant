"""SQLite work queue for the local travel assistant."""

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from time import time
from uuid import NAMESPACE_URL, uuid5

from .planning import plan_result, task_result


@contextmanager
def open_store(path: Path):
    import fcntl

    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # The process owns the queue until shutdown or a crash releases the lock.
    # This also protects the API's in-process conversation guard.
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        db = sqlite3.connect(path)
        try:
            yield WorkflowStore(db)
        finally:
            db.close()


class WorkflowStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        db.row_factory = sqlite3.Row
        db.executescript("""
            PRAGMA journal_mode = WAL;
            CREATE TABLE IF NOT EXISTS workflow_calls (
                id TEXT PRIMARY KEY, conversation TEXT NOT NULL, user_id TEXT NOT NULL,
                session_id TEXT NOT NULL, invocation TEXT NOT NULL, call_id TEXT NOT NULL,
                tool TEXT NOT NULL, format TEXT NOT NULL, spec TEXT NOT NULL,
                expires_at REAL, result TEXT, receipt TEXT, delivered INTEGER NOT NULL DEFAULT 0,
                attempts INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS workflow_conversation
                ON workflow_calls(user_id, conversation);
            CREATE INDEX IF NOT EXISTS workflow_pending
                ON workflow_calls(delivered) WHERE delivered = 0;
            CREATE TABLE IF NOT EXISTS workflow_tasks (
                id TEXT PRIMARY KEY, plan TEXT NOT NULL, spec TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued', result TEXT,
                attempts INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS workflow_plan ON workflow_tasks(plan);
            CREATE TABLE IF NOT EXISTS workflow_plan_events (
                sequence INTEGER PRIMARY KEY, plan TEXT NOT NULL,
                task_id TEXT, status TEXT NOT NULL, at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS workflow_events_by_plan ON workflow_plan_events(plan);
        """)

    def _plan_event(self, plan, status, task_id=None):
        self.db.execute(
            "INSERT INTO workflow_plan_events(plan, task_id, status, at) VALUES (?, ?, ?, ?)",
            (plan, task_id, status, time()),
        )

    def _task_events(self, rows, status):
        for row in rows:
            spec = json.loads(row["spec"])
            self._plan_event(row["plan"], status, spec["key"])

    def enqueue(
        self,
        *,
        conversation,
        user_id,
        session_id,
        invocation,
        call_id,
        tool,
        prompt_format,
        spec,
        expires_at=None,
        tasks=(),
    ):
        request_id = str(uuid5(NAMESPACE_URL, f"{session_id}/{invocation}/{call_id}"))
        with self.db:
            if self.db.execute(
                """
                SELECT 1 FROM workflow_calls WHERE session_id = ? AND result IS NULL AND id != ?
            """,
                (session_id, request_id),
            ).fetchone():
                return False
            inserted = self.db.execute(
                """
                INSERT OR IGNORE INTO workflow_calls
                    (id, conversation, user_id, session_id, invocation, call_id,
                     tool, format, spec, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    request_id,
                    conversation,
                    user_id,
                    session_id,
                    invocation,
                    call_id,
                    tool,
                    prompt_format,
                    json.dumps(spec),
                    expires_at,
                ),
            )
            if inserted.rowcount:
                waiting = self.db.execute(
                    """
                    UPDATE workflow_tasks SET status = 'waiting'
                    WHERE id = ? AND status = 'running' RETURNING plan, spec
                """,
                    (session_id,),
                ).fetchall()
                self._task_events(waiting, "waiting")
                self.db.executemany(
                    """
                    INSERT INTO workflow_tasks (id, plan, spec) VALUES (?, ?, ?)
                """,
                    (
                        (
                            str(uuid5(NAMESPACE_URL, f"{request_id}/{task['key']}")),
                            request_id,
                            json.dumps(task),
                        )
                        for task in tasks
                    ),
                )
                if tasks:
                    self._plan_event(request_id, "created")
                    for task in tasks:
                        self._plan_event(request_id, "queued", task["key"])
        return True

    def pending(self, user_id=None, conversation=None):
        if conversation is None:
            return self.db.execute("""
                SELECT * FROM workflow_calls WHERE delivered = 0 ORDER BY rowid
            """).fetchall()
        return self.db.execute(
            """
            SELECT * FROM workflow_calls WHERE user_id = ? AND conversation = ?
            ORDER BY rowid
        """,
            (user_id, conversation),
        ).fetchall()

    def tasks(self, plan):
        return self.db.execute(
            """
            SELECT * FROM workflow_tasks WHERE plan = ? ORDER BY rowid
        """,
            (plan,),
        ).fetchall()

    def task(self, task_id):
        return self.db.execute(
            "SELECT * FROM workflow_tasks WHERE id = ?", (task_id,)
        ).fetchone()

    def start_task(self, task_id):
        with self.db:
            rows = self.db.execute(
                """
                UPDATE workflow_tasks SET status = 'running', attempts = attempts + 1
                WHERE id = ? AND status IN ('queued', 'running') RETURNING plan, spec
            """,
                (task_id,),
            ).fetchall()
            self._task_events(rows, "running")
        return bool(rows)

    def finish_task(self, task_id, status, result=None):
        with self.db:
            rows = self.db.execute(
                """
                UPDATE workflow_tasks SET status = ?, result = ?
                WHERE id = ? AND status NOT IN ('done', 'failed', 'cancelled')
                AND status != ? RETURNING plan, spec
            """,
                (status, result, task_id, status),
            ).fetchall()
            self._task_events(rows, status)

    def resolve(self, request_id, result):
        with self.db:
            self.db.execute(
                """
                UPDATE workflow_calls SET result = ? WHERE id = ? AND result IS NULL
            """,
                (json.dumps(result), request_id),
            )
        return json.loads(
            self.db.execute(
                "SELECT result FROM workflow_calls WHERE id = ?", (request_id,)
            ).fetchone()["result"]
        )

    def respond(self, user_id, conversation, request_id, status, value):
        row = next(
            (
                call
                for call in self.pending(user_id, conversation)
                if call["id"] == request_id
            ),
            None,
        )
        if row is None:
            raise LookupError("Workflow request not found.")
        if row["result"] is not None:
            return json.loads(row["result"])
        if row["tool"] != "request_human_input":
            if status != "cancelled":
                raise ValueError("Plans accept cancellation only.")
            with self.db:
                cancelled = self.db.execute(
                    """
                    UPDATE workflow_tasks SET status = 'cancelled' WHERE plan = ?
                    AND status NOT IN ('done', 'failed', 'cancelled') RETURNING plan, spec
                """,
                    (request_id,),
                ).fetchall()
                self._task_events(cancelled, "cancelled")
                task_results = {
                    json.loads(task["spec"])["key"]: self.task_result(task)
                    for task in self.tasks(request_id)
                }
                result = plan_result(
                    json.loads(row["spec"])["plan_id"] or request_id,
                    task_results,
                    status="cancelled",
                )
                self.db.execute(
                    """
                    UPDATE workflow_calls SET result = ? WHERE result IS NULL AND session_id IN
                    (SELECT id FROM workflow_tasks WHERE plan = ? AND status = 'cancelled')
                """,
                    (json.dumps({"status": "cancelled"}), request_id),
                )
                self.db.execute(
                    """
                    UPDATE workflow_calls SET result = ? WHERE id = ?
                """,
                    (json.dumps(result), request_id),
                )
            return result
        if row["expires_at"] is not None and row["expires_at"] <= time():
            return self.resolve(request_id, {"status": "expired"})
        if status == "answered":
            choices = json.loads(row["spec"])["choices"]
            if not value or (choices and value not in choices):
                raise ValueError("Enter a valid answer for this request.")
            return self.resolve(request_id, {"status": status, "value": value})
        return self.resolve(request_id, {"status": status})

    def finish_call(self, request_id, receipt):
        with self.db:
            self.db.execute(
                """
                UPDATE workflow_calls SET delivered = 1, receipt = ? WHERE id = ?
            """,
                (json.dumps(receipt), request_id),
            )

    def record_failure(self, request_id):
        with self.db:
            return self.db.execute(
                """
                UPDATE workflow_calls SET attempts = attempts + 1 WHERE id = ?
                RETURNING attempts
            """,
                (request_id,),
            ).fetchone()[0]

    @staticmethod
    def task_result(task):
        return task_result(
            task["status"],
            task["result"],
            "specialist_error" if task["status"] == "failed" else None,
        )

    def _plan_status(self, row):
        spec = json.loads(row["spec"])
        tasks = []
        for task in self.tasks(row["id"]):
            data = json.loads(task["spec"])
            tasks.append(
                {
                    "key": data["key"],
                    "title": data.get("title", data["key"]),
                    "specialist": data["specialist"],
                    "status": task["status"],
                }
            )
        events = self.db.execute(
            "SELECT task_id, status, at FROM workflow_plan_events WHERE plan = ? ORDER BY sequence",
            (row["id"],),
        ).fetchall()
        return {
            "id": row["id"],
            "plan_id": spec["plan_id"] or row["id"],
            "title": spec.get("title", "Background plan"),
            "status": json.loads(row["result"])["status"]
            if row["result"]
            else "running",
            "tasks": tasks,
            "events": [dict(event) for event in events],
        }

    def status(self, user_id, conversation):
        calls = self.pending(user_id, conversation)
        return {
            "active": any(not row["delivered"] for row in calls),
            "requests": [
                {
                    "id": row["id"],
                    **json.loads(row["spec"]),
                    "expires_at": row["expires_at"],
                }
                for row in calls
                if row["tool"] == "request_human_input" and row["result"] is None
            ],
            "plans": [
                self._plan_status(row)
                for row in calls
                if row["tool"] != "request_human_input"
            ],
            "updates": [
                {"id": row["id"], **json.loads(row["receipt"])}
                for row in calls
                if row["receipt"] and row["receipt"] != "{}"
            ],
        }
