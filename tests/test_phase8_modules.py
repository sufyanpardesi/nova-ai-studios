from __future__ import annotations

from tests.common import NovaTestCase


class Phase8CalendarTests(NovaTestCase):
    def _make_project(self, title="Proj A"):
        self.register()
        r = self.client.post("/app/studios/islamic/projects", data={
            "csrf_token": self.csrf("/app/studios/islamic"),
            "title": title, "description":"d","source_notes":"s","template_key":"reminder","format":"short_9x16","language":"en"
        })
        self.assertEqual(r.status_code, 302)
        row = self.row("SELECT id FROM video_projects WHERE user_id=? ORDER BY created_at DESC LIMIT 1", (self.user_id(),))
        return row["id"]

    def test_calendar_create_edit_delete_and_project_association(self):
        pid = self._make_project()
        r = self.client.post("/app/calendar/save", data={
            "csrf_token": self.csrf("/app/calendar"),
            "title":"My Schedule","scheduled_for":"2026-12-25T10:30","timezone":"UTC","status":"planned","project_id":pid,"notes":"note"
        })
        self.assertEqual(r.status_code, 302)
        item = self.row("SELECT * FROM schedules WHERE user_id=?", (self.user_id(),))
        self.assertIsNotNone(item)
        self.assertEqual(item["title"], "My Schedule")
        self.assertEqual(item["video_project_id"], pid)
        self.assertEqual(item["status"], "planned")

        # edit
        r = self.client.post("/app/calendar/save", data={
            "csrf_token": self.csrf("/app/calendar"),
            "item_id": item["id"],
            "title":"Updated","scheduled_for":"2026-12-26T11:00","timezone":"Asia/Karachi","status":"done","project_id":pid,"notes":"n2"
        })
        self.assertEqual(r.status_code, 302)
        item2 = self.row("SELECT * FROM schedules WHERE id=?", (item["id"],))
        self.assertEqual(item2["title"], "Updated")
        self.assertEqual(item2["status"], "done")
        self.assertEqual(item2["timezone"], "Asia/Karachi")

        # delete
        r = self.client.post(f"/app/calendar/{item['id']}/delete", data={"csrf_token": self.csrf("/app/calendar")})
        self.assertEqual(r.status_code, 302)
        self.assertIsNone(self.row("SELECT id FROM schedules WHERE id=?", (item["id"],)))

    def test_calendar_invalid_datetime_rejected(self):
        self.register()
        r = self.client.post("/app/calendar/save", data={
            "csrf_token": self.csrf("/app/calendar"),
            "title":"Bad","scheduled_for":"not-a-date","timezone":"UTC","status":"planned"
        })
        self.assertEqual(r.status_code, 302)
        self.assertIsNone(self.row("SELECT id FROM schedules WHERE user_id=?", (self.user_id(),)))

    def test_calendar_user_isolation(self):
        pid = self._make_project()
        self.client.post("/app/calendar/save", data={"csrf_token": self.csrf("/app/calendar"),"title":"Mine","scheduled_for":"2026-12-25T10:30","timezone":"UTC","status":"planned","project_id":pid})
        item = self.row("SELECT id FROM schedules WHERE user_id=?", (self.user_id(),))
        other = self.app.test_client()
        self.register(email="other@example.com", password="StrongPass123!", client=other)
        csrf = self.csrf("/app/calendar", client=other)
        r = other.post(f"/app/calendar/{item['id']}/delete", data={"csrf_token": csrf})
        self.assertEqual(r.status_code, 404)
        self.assertIsNotNone(self.row("SELECT id FROM schedules WHERE id=?", (item["id"],)))


class Phase8ReviewTests(NovaTestCase):
    def _make_project(self):
        self.register()
        self.client.post("/app/studios/islamic/projects", data={
            "csrf_token": self.csrf("/app/studios/islamic"),
            "title":"Review Proj","description":"d","source_notes":"s","template_key":"reminder","format":"short_9x16","language":"en"
        })
        return self.row("SELECT id,status FROM video_projects WHERE user_id=? ORDER BY created_at DESC LIMIT 1", (self.user_id(),))

    def test_review_state_changes_and_history(self):
        proj = self._make_project()
        pid = proj["id"]
        # draft -> awaiting_review
        r = self.client.post(f"/app/review/{pid}/decision", data={"csrf_token": self.csrf(f"/app/review?project={pid}"), "status":"awaiting_review", "comment":"ready"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.row("SELECT status FROM video_projects WHERE id=?", (pid,))["status"], "awaiting_review")
        # awaiting_review -> approved (requires comment)
        r = self.client.post(f"/app/review/{pid}/decision", data={"csrf_token": self.csrf(f"/app/review?project={pid}"), "status":"approved", "comment":"looks good"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.row("SELECT status FROM video_projects WHERE id=?", (pid,))["status"], "approved")
        history = self.rows("SELECT * FROM project_reviews WHERE video_project_id=? ORDER BY created_at ASC", (pid,))
        self.assertEqual(len(history), 2)
        self.assertEqual(history[-1]["new_status"], "approved")
        self.assertEqual(history[-1]["comment"], "looks good")

    def test_review_rejects_invalid_transition(self):
        proj = self._make_project()
        pid = proj["id"]
        # draft -> approved not allowed by our transition map
        r = self.client.post(f"/app/review/{pid}/decision", data={"csrf_token": self.csrf(f"/app/review?project={pid}"), "status":"approved", "comment":"no"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.row("SELECT status FROM video_projects WHERE id=?", (pid,))["status"], "draft")

    def test_review_user_isolation(self):
        proj = self._make_project()
        pid = proj["id"]
        other = self.app.test_client()
        self.register(email="other2@example.com", password="StrongPass123!", client=other)
        csrf = self.csrf("/app/review", client=other)
        r = other.post(f"/app/review/{pid}/decision", data={"csrf_token":csrf,"status":"awaiting_review","comment":"x"})
        self.assertEqual(r.status_code, 404)
        self.assertEqual(self.row("SELECT status FROM video_projects WHERE id=?", (pid,))["status"], "draft")


class Phase8UploadManagerTests(NovaTestCase):
    def _make_project(self):
        self.register()
        self.client.post("/app/studios/islamic/projects", data={
            "csrf_token": self.csrf("/app/studios/islamic"),
            "title":"Upload Proj","description":"d","source_notes":"s","template_key":"reminder","format":"short_9x16","language":"en"
        })
        return self.row("SELECT id FROM video_projects WHERE user_id=? ORDER BY created_at DESC LIMIT 1", (self.user_id(),))["id"]

    def test_upload_manager_create_update_status_tracking_no_publish(self):
        pid = self._make_project()
        r = self.client.post("/app/uploads/save", data={
            "csrf_token": self.csrf("/app/uploads"),
            "title":"My Upload","description":"desc","tags":"a,b","destination":"youtube_private","status":"queued","project_id":pid
        })
        self.assertEqual(r.status_code, 302)
        up = self.row("SELECT * FROM uploads WHERE user_id=?", (self.user_id(),))
        self.assertIsNotNone(up)
        self.assertEqual(up["title"], "My Upload")
        self.assertEqual(up["status"], "queued")
        self.assertEqual(up["privacy_status"], "private")
        self.assertIsNone(up["youtube_video_id"])  # no real publish

        # update to failed
        r = self.client.post("/app/uploads/save", data={
            "csrf_token": self.csrf("/app/uploads"), "upload_id": up["id"],
            "title":"My Upload","description":"desc","tags":"a,b","destination":"youtube_private","status":"failed","project_id":pid,"error_message":"network"
        })
        self.assertEqual(r.status_code, 302)
        up2 = self.row("SELECT * FROM uploads WHERE id=?", (up["id"],))
        self.assertEqual(up2["status"], "failed")
        self.assertEqual(up2["error_message"], "network")
        jobs = self.rows("SELECT * FROM upload_jobs WHERE upload_id=?", (up["id"],))
        self.assertGreaterEqual(len(jobs), 2)

    def test_upload_invalid_transition_rejected(self):
        self.register()
        self.client.post("/app/uploads/save", data={"csrf_token": self.csrf("/app/uploads"),"title":"U1","description":"","tags":"","destination":"manual","status":"queued"})
        up = self.row("SELECT * FROM uploads WHERE user_id=?", (self.user_id(),))
        # queued -> uploaded not allowed directly
        self.client.post("/app/uploads/save", data={"csrf_token": self.csrf("/app/uploads"),"upload_id":up["id"],"title":"U1","description":"","tags":"","destination":"manual","status":"uploaded"})
        up2 = self.row("SELECT * FROM uploads WHERE id=?", (up["id"],))
        self.assertEqual(up2["status"], "queued")


class Phase8HistoryAnalyticsTests(NovaTestCase):
    def test_history_and_analytics_show_real_data_only(self):
        self.register()
        # create project + upload record
        self.client.post("/app/studios/islamic/projects", data={"csrf_token": self.csrf("/app/studios/islamic"),"title":"Hist Proj","description":"d","source_notes":"s","template_key":"reminder","format":"short_9x16","language":"en"})
        pid = self.row("SELECT id FROM video_projects WHERE user_id=? ORDER BY created_at DESC LIMIT 1", (self.user_id(),))["id"]
        self.client.post("/app/uploads/save", data={"csrf_token": self.csrf("/app/uploads"),"title":"Hist Upload","description":"","tags":"","destination":"manual","status":"queued","project_id":pid})
        r = self.client.get("/app/history")
        html = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn("Hist Upload", html)
        self.assertIn("queued", html)

        r = self.client.get("/app/analytics")
        html = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn("Real data only", html)
        self.assertIn("No fabricated", html)
        self.assertIn("Hist Proj", html)
        # no fake metric labels
        self.assertNotIn("Revenue", html)
        self.assertNotIn("Subscribers gained", html)

    def test_analytics_unavailable_metrics_indicator(self):
        self.register()
        r = self.client.get("/app/analytics")
        html = r.get_data(as_text=True)
        self.assertIn("No channel snapshots yet", html)
        self.assertIn("not guessed", html.lower())
