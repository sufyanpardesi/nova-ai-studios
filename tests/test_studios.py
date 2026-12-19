from __future__ import annotations

from tests.common import NovaTestCase


class StudiosPhase4Tests(NovaTestCase):
    def test_studios_page_lists_catalog(self):
        self.register()
        response = self.client.get("/app/studios")
        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertIn("Islamic Studio", body)
        self.assertIn("Cartoon &amp; Animation Studio", body)
        self.assertIn("Content studios", body)
        self.assertNotIn("Phase 4 has not started", body)

    def test_create_project_and_view_detail(self):
        self.register()
        token = self.csrf("/app/studios/islamic")
        response = self.client.post(
            "/app/studios/islamic/projects",
            data={
                "csrf_token": token,
                "title": "Gratitude reminder",
                "format": "short_9x16",
                "language": "en",
                "template_key": "reminder",
                "description": "A short reminder about gratitude.",
                "source_notes": "Source: Quran 14:7 (verify exact text before use).",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/app/studios/islamic/projects/", response.headers["Location"])

        detail_page = self.client.get(response.headers["Location"])
        self.assertEqual(detail_page.status_code, 200)
        detail_body = detail_page.get_data(as_text=True)
        self.assertIn("Gratitude reminder", detail_body)
        self.assertIn("A short reminder about gratitude.", detail_body)
        self.assertIn("Quran 14:7", detail_body)

        studio_page = self.client.get("/app/studios/islamic")
        self.assertEqual(studio_page.status_code, 200)
        self.assertIn("Gratitude reminder", studio_page.get_data(as_text=True))

        row = self.row(
            "SELECT title, studio_id, user_id, format, language, source_notes, status FROM video_projects WHERE title = ?",
            ("Gratitude reminder",),
        )
        self.assertIsNotNone(row)
        self.assertEqual(row["studio_id"], "studio-islamic")
        self.assertEqual(row["user_id"], self.user_id())
        self.assertEqual(row["format"], "short_9x16")
        self.assertEqual(row["language"], "en")
        self.assertEqual(row["status"], "draft")
        self.assertIn("Quran 14:7", row["source_notes"])

    def test_update_project(self):
        self.register()
        token = self.csrf("/app/studios/story")
        create = self.client.post(
            "/app/studios/story/projects",
            data={
                "csrf_token": token,
                "title": "Original tale",
                "format": "long_16x9",
                "language": "en",
                "template_key": "short_story",
                "description": "Draft",
                "source_notes": "",
            },
        )
        self.assertEqual(create.status_code, 302)
        project_url = create.headers["Location"]
        project_id = project_url.rstrip("/").split("/")[-1]

        update_token = self.csrf(project_url)
        update = self.client.post(
            f"/app/studios/story/projects/{project_id}/update",
            data={
                "csrf_token": update_token,
                "title": "Original tale (revised)",
                "format": "short_9x16",
                "language": "ur",
                "template_key": "moral",
                "status": "in_production",
                "description": "Updated description",
                "source_notes": "Original work; no copied script.",
            },
        )
        self.assertEqual(update.status_code, 302)

        row = self.row(
            "SELECT title, format, language, template_key, status, description, source_notes FROM video_projects WHERE id = ?",
            (project_id,),
        )
        self.assertEqual(row["title"], "Original tale (revised)")
        self.assertEqual(row["format"], "short_9x16")
        self.assertEqual(row["language"], "ur")
        self.assertEqual(row["template_key"], "moral")
        self.assertEqual(row["status"], "in_production")
        self.assertEqual(row["description"], "Updated description")
        self.assertIn("Original work", row["source_notes"])

    def test_project_is_user_scoped(self):
        self.register("owner@example.com")
        token = self.csrf("/app/studios/custom")
        create = self.client.post(
            "/app/studios/custom/projects",
            data={
                "csrf_token": token,
                "title": "Owner project",
                "format": "short_9x16",
                "language": "en",
                "template_key": "general",
                "description": "",
                "source_notes": "",
            },
        )
        project_id = create.headers["Location"].rstrip("/").split("/")[-1]

        # second user
        other = self.app.test_client()
        self.register("other@example.com", client=other)
        resp = other.get(f"/app/studios/custom/projects/{project_id}")
        self.assertEqual(resp.status_code, 404)

        # cannot update either
        other_token = self.csrf("/app/studios/custom", client=other)
        upd = other.post(
            f"/app/studios/custom/projects/{project_id}/update",
            data={
                "csrf_token": other_token,
                "title": "Hacked",
                "format": "short_9x16",
                "language": "en",
                "template_key": "general",
                "status": "draft",
                "description": "",
                "source_notes": "",
            },
        )
        self.assertEqual(upd.status_code, 404)
        row = self.row("SELECT title FROM video_projects WHERE id = ?", (project_id,))
        self.assertEqual(row["title"], "Owner project")

    def test_invalid_input_rejected(self):
        self.register()
        token = self.csrf("/app/studios/facts")
        response = self.client.post(
            "/app/studios/facts/projects",
            data={
                "csrf_token": token,
                "title": "ab",  # too short
                "format": "badformat",
                "language": "xx",
                "template_key": "explainer",
            },
        )
        self.assertEqual(response.status_code, 302)
        count = self.row("SELECT COUNT(*) AS c FROM video_projects")["c"]
        self.assertEqual(count, 0)

    def test_studio_pages_require_login(self):
        response = self.client.get("/app/studios")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/auth/login", response.headers["Location"])

        response2 = self.client.get("/app/studios/islamic")
        self.assertEqual(response2.status_code, 302)
        self.assertIn("/auth/login", response2.headers["Location"])
