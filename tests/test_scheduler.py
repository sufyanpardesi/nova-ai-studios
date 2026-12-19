from __future__ import annotations

from tests.common import NovaTestCase

from nova.scheduler import BackgroundLoops


class SchedulerCalendarTests(NovaTestCase):
    """Test the calendar background scheduler (local automation, no external calls)."""

    def _make_user_and_project(self):
        self.register()
        uid = self.user_id()
        self.client.post("/app/studios/islamic/projects", data={
            "csrf_token": self.csrf("/app/studios/islamic"),
            "title":"Scheduler Proj","description":"d","source_notes":"s","template_key":"reminder","format":"short_9x16","language":"en"
        })
        pid = self.row("SELECT id FROM video_projects WHERE user_id=? ORDER BY created_at DESC LIMIT 1", (uid,))["id"]
        return uid, pid

    def test_scheduler_marks_due_schedule_done(self):
        uid, pid = self._make_user_and_project()
        past = "2020-01-01T10:00:00"
        self.client.post("/app/calendar/save", data={
            "csrf_token": self.csrf("/app/calendar"),
            "title":"Due Schedule","scheduled_for":past,"timezone":"UTC","status":"planned","project_id":pid,"notes":"should be done"
        })
        item = self.row("SELECT id,status FROM schedules WHERE user_id=?", (uid,))
        self.assertEqual(item["status"], "planned")

        loops = BackgroundLoops(self.app)
        with self.app.app_context():
            loops._process_due_schedules()

        item2 = self.row("SELECT id,status FROM schedules WHERE id=?", (item["id"],))
        self.assertEqual(item2["status"], "done")
        audits = self.rows("SELECT * FROM audit_log WHERE event='calendar.schedule_executed' AND user_id=?", (uid,))
        self.assertGreaterEqual(len(audits), 1)

    def test_scheduler_does_not_process_future_schedule(self):
        uid, pid = self._make_user_and_project()
        future = "2099-01-01T10:00:00"
        self.client.post("/app/calendar/save", data={
            "csrf_token": self.csrf("/app/calendar"),
            "title":"Future Schedule","scheduled_for":future,"timezone":"UTC","status":"planned","project_id":pid
        })
        item = self.row("SELECT id,status FROM schedules WHERE user_id=?", (uid,))
        self.assertEqual(item["status"], "planned")

        loops = BackgroundLoops(self.app)
        with self.app.app_context():
            loops._process_due_schedules()

        item2 = self.row("SELECT id,status FROM schedules WHERE id=?", (item["id"],))
        self.assertEqual(item2["status"], "planned")

    def test_scheduler_auto_creates_upload_for_project(self):
        uid, pid = self._make_user_and_project()
        past = "2020-01-01T10:00:00"
        self.client.post("/app/calendar/save", data={
            "csrf_token": self.csrf("/app/calendar"),
            "title":"Auto Upload Schedule","scheduled_for":past,"timezone":"UTC","status":"planned","project_id":pid,"notes":"auto"
        })
        loops = BackgroundLoops(self.app)
        with self.app.app_context():
            loops._process_due_schedules()
        upload = self.row("SELECT id,status,privacy_status FROM uploads WHERE user_id=? AND video_project_id=?", (uid, pid))
        self.assertIsNotNone(upload)
        self.assertEqual(upload["status"], "queued")
        self.assertEqual(upload["privacy_status"], "private")


class SchedulerUploadWorkerTests(NovaTestCase):
    """Test the upload queue background worker (local simulation, no real YouTube)."""

    def _make_user_and_upload(self, status="queued"):
        self.register()
        uid = self.user_id()
        self.client.post("/app/studios/islamic/projects", data={
            "csrf_token": self.csrf("/app/studios/islamic"),
            "title":"Worker Proj","description":"d","source_notes":"s","template_key":"reminder","format":"short_9x16","language":"en"
        })
        pid = self.row("SELECT id FROM video_projects WHERE user_id=? ORDER BY created_at DESC LIMIT 1", (uid,))["id"]
        self.client.post("/app/uploads/save", data={
            "csrf_token": self.csrf("/app/uploads"),
            "title":"Worker Upload","description":"","tags":"","destination":"youtube_private","status":status,"project_id":pid
        })
        up = self.row("SELECT id,status FROM uploads WHERE user_id=?", (uid,))
        return uid, up["id"]

    def test_worker_processes_queued_upload(self):
        uid, up_id = self._make_user_and_upload("queued")
        loops = BackgroundLoops(self.app)
        with self.app.app_context():
            loops._process_queued_uploads()
        up = self.row("SELECT status,uploaded_at FROM uploads WHERE id=?", (up_id,))
        self.assertEqual(up["status"], "uploaded")
        self.assertIsNotNone(up["uploaded_at"])
        jobs = self.rows("SELECT * FROM upload_jobs WHERE upload_id=? ORDER BY created_at ASC", (up_id,))
        self.assertGreaterEqual(len(jobs), 2)

    def test_worker_skips_future_scheduled_upload(self):
        uid, up_id = self._make_user_and_upload("queued")
        conn = self.db()
        conn.execute("UPDATE uploads SET scheduled_for='2099-01-01T10:00:00' WHERE id=?", (up_id,))
        conn.commit()
        conn.close()
        loops = BackgroundLoops(self.app)
        with self.app.app_context():
            loops._process_queued_uploads()
        up = self.row("SELECT status FROM uploads WHERE id=?", (up_id,))
        self.assertEqual(up["status"], "queued")

    def test_worker_retries_failed_upload(self):
        uid, up_id = self._make_user_and_upload("failed")
        loops = BackgroundLoops(self.app)
        with self.app.app_context():
            loops._retry_failed_uploads()
        up = self.row("SELECT status FROM uploads WHERE id=?", (up_id,))
        self.assertEqual(up["status"], "queued")
        jobs = self.rows("SELECT * FROM upload_jobs WHERE upload_id=? AND action='retry' ORDER BY created_at DESC LIMIT 1", (up_id,))
        self.assertEqual(len(jobs), 1)

    def test_worker_does_not_retry_exhausted_upload(self):
        uid, up_id = self._make_user_and_upload("failed")
        now = self.db().execute("SELECT datetime('now') as now").fetchone()["now"]
        import uuid
        conn = self.db()
        for _ in range(3):
            conn.execute(
                "INSERT INTO upload_jobs (id,user_id,upload_id,action,status,detail,created_at) VALUES (?,?,?,?,?,?,?)",
                ("retry_" + uuid.uuid4().hex, uid, up_id, "processing", "uploading", "retry", now),
            )
        conn.commit()
        conn.close()
        loops = BackgroundLoops(self.app)
        with self.app.app_context():
            loops._retry_failed_uploads()
        up = self.row("SELECT status FROM uploads WHERE id=?", (up_id,))
        self.assertEqual(up["status"], "failed")

    def test_worker_no_duplicate_processing(self):
        uid, up_id = self._make_user_and_upload("queued")
        loops = BackgroundLoops(self.app)
        with self.app.app_context():
            loops._process_queued_uploads()
            loops._process_queued_uploads()
        up = self.row("SELECT status FROM uploads WHERE id=?", (up_id,))
        self.assertEqual(up["status"], "uploaded")
        completed = self.rows("SELECT * FROM upload_jobs WHERE upload_id=? AND action='completed'", (up_id,))
        self.assertEqual(len(completed), 1)


class SchedulerIntegrationTests(NovaTestCase):
    """Integration: calendar → upload worker cross-module flow."""

    def test_calendar_then_worker_flow(self):
        self.register()
        uid = self.user_id()
        self.client.post("/app/studios/islamic/projects", data={
            "csrf_token": self.csrf("/app/studios/islamic"),
            "title":"Flow Proj","description":"d","source_notes":"s","template_key":"reminder","format":"short_9x16","language":"en"
        })
        pid = self.row("SELECT id FROM video_projects WHERE user_id=? ORDER BY created_at DESC LIMIT 1", (uid,))["id"]
        past = "2020-01-01T10:00:00"
        self.client.post("/app/calendar/save", data={
            "csrf_token": self.csrf("/app/calendar"),
            "title":"Flow Schedule","scheduled_for":past,"timezone":"UTC","status":"planned","project_id":pid,"notes":"flow"
        })
        loops = BackgroundLoops(self.app)
        with self.app.app_context():
            loops._process_due_schedules()
            sched = self.row("SELECT status FROM schedules WHERE user_id=?", (uid,))
            self.assertEqual(sched["status"], "done")
            loops._process_queued_uploads()
            up = self.row("SELECT status FROM uploads WHERE user_id=? AND video_project_id=?", (uid, pid))
            self.assertIsNotNone(up)
            self.assertEqual(up["status"], "uploaded")
