"""Local background scheduler and upload worker for Phase 8 automation.

Provides two daemon threads:

* **Calendar scheduler** - picks up schedules whose ``scheduled_for`` is due
  and transitions them from ``planned`` to ``done``. Optionally auto-creates
  an upload item for the linked project.
* **Upload queue worker** - picks up uploads in ``queued`` status, transitions
  them through ``uploading`` to ``uploaded`` (local simulation only; no real
  YouTube publish), records execution history in ``upload_jobs``, and supports
  retry for failed items.

Both loops use ``BEGIN IMMEDIATE`` transactions for atomic claiming, so
duplicate execution is prevented even if multiple app instances run. Pending
items are recovered automatically on every app start (the first poll pass
processes everything that is already due/queued).

No external network calls are made. YouTube publishing is NOT implemented;
uploads are only marked as locally tracked.
"""

from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime, timezone

from flask import current_app

from . import db

# --- Configuration ---------------------------------------------------------

POLL_INTERVAL_SECONDS = 30
MAX_UPLOAD_RETRIES = 3
UPLOAD_SIMULATE_DELAY_SECONDS = 1  # simulated processing time per upload


class BackgroundLoops:
    """Starts and stops the calendar scheduler and upload worker threads."""

    def __init__(self, app):
        self.app = app
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        """Start background loops. Disabled under TESTING to keep tests fast."""
        if self.app.config.get("TESTING"):
            return
        t1 = threading.Thread(target=self._calendar_loop, name="nova-calendar-scheduler", daemon=True)
        t2 = threading.Thread(target=self._upload_worker_loop, name="nova-upload-worker", daemon=True)
        self._threads = [t1, t2]
        for t in self._threads:
            t.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Signal loops to stop and wait for threads to finish."""
        self._stop.set()
        for t in self._threads:
            t.join(timeout=timeout)

    # ------------------------------------------------------------------ calendar

    def _calendar_loop(self) -> None:
        while not self._stop.is_set():
            try:
                with self.app.app_context():
                    self._process_due_schedules()
            except Exception:  # pragma: no cover - defensive, logged
                current_app.logger.exception("calendar scheduler loop error")
            self._stop.wait(POLL_INTERVAL_SECONDS)

    def _process_due_schedules(self) -> None:
        now = db.utc_now()
        due = db.query_all(
            """SELECT * FROM schedules
               WHERE status = 'planned' AND scheduled_for <= ?
               ORDER BY scheduled_for ASC LIMIT 50""",
            (now,),
        )
        for row in due:
            # Atomic claim: only one worker can flip planned -> done.
            cur = db.execute(
                """UPDATE schedules SET status='done', updated_at=?
                   WHERE id=? AND user_id=? AND status='planned' AND scheduled_for <= ?""",
                (now, row["id"], row["user_id"], now),
            )
            if cur.rowcount > 0:
                db.audit(
                    row["user_id"],
                    "calendar.schedule_executed",
                    f"Executed schedule {row['id'][:12]}: {row['title'][:80]}",
                    "",
                )
                # Auto-create an upload item when linked to a project.
                if row["video_project_id"]:
                    self._maybe_create_upload(
                        row["user_id"], row["video_project_id"], row["channel_id"]
                    )

    def _maybe_create_upload(self, user_id: str, project_id: str, channel_id: str | None) -> None:
        existing = db.query_one(
            "SELECT id FROM uploads WHERE video_project_id=? AND user_id=? LIMIT 1",
            (project_id, user_id),
        )
        if existing:
            return
        new_id = "upl_" + uuid.uuid4().hex
        now = db.utc_now()
        db.execute(
            """INSERT INTO uploads
               (id,user_id,channel_id,video_project_id,title,description,tags,destination,
                status,privacy_status,youtube_video_id,error_message,created_at,uploaded_at,scheduled_for,updated_at)
               VALUES (?,?,?,?,?,?,?,?,'queued','private',NULL,'',?,NULL,?,?)""",
            (
                new_id,
                user_id,
                channel_id,
                project_id,
                f"Auto-upload for project {project_id[:8]}",
                "Auto-created by calendar scheduler",
                "",
                "youtube_private",
                now,
                now,
                now,
            ),
        )
        db.execute(
            """INSERT INTO upload_jobs
               (id,user_id,upload_id,action,status,detail,created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (
                "upj_" + uuid.uuid4().hex,
                user_id,
                new_id,
                "created",
                "queued",
                "Auto-created by calendar scheduler",
                now,
            ),
        )
        db.audit(user_id, "upload.auto_created", f"Auto-created upload {new_id[:12]} from schedule", "")

    # ------------------------------------------------------------------ upload worker

    def _upload_worker_loop(self) -> None:
        while not self._stop.is_set():
            try:
                with self.app.app_context():
                    self._process_queued_uploads()
                    self._retry_failed_uploads()
            except Exception:  # pragma: no cover - defensive, logged
                current_app.logger.exception("upload worker loop error")
            self._stop.wait(POLL_INTERVAL_SECONDS)

    def _process_queued_uploads(self) -> None:
        now = db.utc_now()
        queued = db.query_all(
            """SELECT * FROM uploads
               WHERE status = 'queued'
                 AND (scheduled_for IS NULL OR scheduled_for <= ?)
               ORDER BY created_at ASC LIMIT 50""",
            (now,),
        )
        for row in queued:
            cur = db.execute(
                """UPDATE uploads SET status='uploading', updated_at=?
                   WHERE id=? AND user_id=? AND status='queued'""",
                (now, row["id"], row["user_id"]),
            )
            if cur.rowcount > 0:
                db.execute(
                    """INSERT INTO upload_jobs
                       (id,user_id,upload_id,action,status,detail,created_at)
                       VALUES (?,?,?,?,?,?,?)""",
                    (
                        "upj_" + uuid.uuid4().hex,
                        row["user_id"],
                        row["id"],
                        "processing",
                        "uploading",
                        "Worker started processing",
                        now,
                    ),
                )
                # Simulate local processing (no real YouTube call).
                time.sleep(UPLOAD_SIMULATE_DELAY_SECONDS)
                uploaded_now = db.utc_now()
                db.execute(
                    """UPDATE uploads SET status='uploaded', uploaded_at=?, updated_at=?, error_message=''
                       WHERE id=? AND user_id=? AND status='uploading'""",
                    (uploaded_now, uploaded_now, row["id"], row["user_id"]),
                )
                db.execute(
                    """INSERT INTO upload_jobs
                       (id,user_id,upload_id,action,status,detail,created_at)
                       VALUES (?,?,?,?,?,?,?)""",
                    (
                        "upj_" + uuid.uuid4().hex,
                        row["user_id"],
                        row["id"],
                        "completed",
                        "uploaded",
                        "Upload completed (local simulation; no real YouTube publish)",
                        uploaded_now,
                    ),
                )
                db.audit(row["user_id"], "upload.worker_completed", f"Upload {row['id'][:12]} processed by worker", "")

    def _retry_failed_uploads(self) -> None:
        """Retry failed uploads up to MAX_UPLOAD_RETRIES times."""
        now = db.utc_now()
        failed = db.query_all(
            """SELECT u.*,
                   (SELECT COUNT(*) FROM upload_jobs j
                    WHERE j.upload_id = u.id AND j.action = 'processing') AS retry_count
               FROM uploads u
               WHERE u.status = 'failed'
               ORDER BY u.updated_at ASC LIMIT 50""",
        )
        for row in failed:
            retry_count = int(row["retry_count"] or 0)
            if retry_count >= MAX_UPLOAD_RETRIES:
                continue
            cur = db.execute(
                """UPDATE uploads SET status='queued', updated_at=?, error_message=''
                   WHERE id=? AND user_id=? AND status='failed'""",
                (now, row["id"], row["user_id"]),
            )
            if cur.rowcount > 0:
                db.execute(
                    """INSERT INTO upload_jobs
                       (id,user_id,upload_id,action,status,detail,created_at)
                       VALUES (?,?,?,?,?,?,?)""",
                    (
                        "upj_" + uuid.uuid4().hex,
                        row["user_id"],
                        row["id"],
                        "retry",
                        "queued",
                        f"Auto-retry attempt {retry_count + 1}/{MAX_UPLOAD_RETRIES}",
                        now,
                    ),
                )
                db.audit(
                    row["user_id"],
                    "upload.worker_retry",
                    f"Retrying failed upload {row['id'][:12]} (attempt {retry_count + 1})",
                    "",
                )
