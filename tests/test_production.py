from __future__ import annotations

import os
import shutil

from tests.common import NovaTestCase


class ProductionPhase6Tests(NovaTestCase):
    def test_production_requires_login(self):
        r = self.client.get("/app/generator")
        self.assertEqual(r.status_code, 302)

    def test_create_save_delete_project(self):
        self.register()
        token = self.csrf("/app/generator")
        r = self.client.post("/app/generator/projects", data={"csrf_token": token, "title": "My Video", "format": "short_9x16"})
        self.assertEqual(r.status_code, 302)
        loc = r.headers["Location"]
        self.assertIn("/app/generator/", loc)
        project_id = loc.rstrip("/").split("/")[-1]
        page = self.client.get(loc)
        self.assertEqual(page.status_code, 200)
        self.assertIn("My Video", page.get_data(as_text=True))

        token2 = self.csrf(loc)
        rs = self.client.post(f"/app/generator/{project_id}/save", data={
            "csrf_token": token2,
            "title": "My Video 2",
            "description": "desc",
            "language": "en",
            "format": "long_16x9",
            "status": "in_production",
            "script_body": "hello script",
            "scenes": '[{"title":"Intro","duration":2}]',
            "narration": "calm voice",
            "subtitles": "1\n00:00:00,000 --> 00:00:02,000\nHello",
        })
        self.assertEqual(rs.status_code, 302)
        row = self.row("SELECT title, format, status FROM video_projects WHERE id=?", (project_id,))
        self.assertEqual(row["title"], "My Video 2")
        self.assertEqual(row["format"], "long_16x9")
        script = self.row("SELECT body, narration, subtitle_text FROM scripts WHERE user_id=?", (self.user_id(),))
        self.assertIsNotNone(script)
        self.assertIn("hello script", script["body"])
        self.assertIn("calm voice", script["narration"])

        token3 = self.csrf(loc)
        rd = self.client.post(f"/app/generator/{project_id}/delete", data={"csrf_token": token3})
        self.assertEqual(rd.status_code, 302)
        self.assertIsNone(self.row("SELECT id FROM video_projects WHERE id=?", (project_id,)))

    def test_render_job_fails_honestly_without_ffmpeg(self):
        self.register()
        token = self.csrf("/app/generator")
        r = self.client.post("/app/generator/projects", data={"csrf_token": token, "title": "Render Test", "format": "short_9x16"})
        project_id = r.headers["Location"].rstrip("/").split("/")[-1]
        # Force ffmpeg missing by PATH override
        old = os.environ.get("PATH")
        os.environ["PATH"] = "/nonexistent"
        try:
            token2 = self.csrf(f"/app/generator/{project_id}")
            rr = self.client.post(f"/app/generator/{project_id}/render", data={"csrf_token": token2, "duration": "2", "bg_color": "black"})
            self.assertEqual(rr.status_code, 302)
        finally:
            if old is None:
                del os.environ["PATH"]
            else:
                os.environ["PATH"] = old
        job = self.row("SELECT status, error_message FROM render_jobs WHERE video_project_id=?", (project_id,))
        self.assertIsNotNone(job)
        self.assertEqual(job["status"], "failed")
        self.assertIn("FFmpeg", job["error_message"])

    def test_actual_local_render_when_ffmpeg_available(self):
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not available in test environment")
        self.register()
        token = self.csrf("/app/generator")
        r = self.client.post("/app/generator/projects", data={"csrf_token": token, "title": "Real Render", "format": "short_9x16"})
        project_id = r.headers["Location"].rstrip("/").split("/")[-1]
        token2 = self.csrf(f"/app/generator/{project_id}")
        rr = self.client.post(f"/app/generator/{project_id}/render", data={"csrf_token": token2, "duration": "2", "bg_color": "blue"})
        self.assertEqual(rr.status_code, 302)
        job = self.row("SELECT status, output_path, output_asset_id, progress FROM render_jobs WHERE video_project_id=?", (project_id,))
        self.assertIsNotNone(job)
        self.assertEqual(job["status"], "succeeded")
        self.assertEqual(job["progress"], 100)
        self.assertTrue(job["output_path"])
        out = os.path.join(self.app.config["DATA_DIR"], job["output_path"])
        self.assertTrue(os.path.exists(out))
        self.assertGreater(os.path.getsize(out), 1000)
        asset = self.row("SELECT id, kind, mime_type, size_bytes FROM media_assets WHERE id=?", (job["output_asset_id"],))
        self.assertIsNotNone(asset)
        self.assertEqual(asset["kind"], "video")
        self.assertEqual(asset["mime_type"], "video/mp4")
        self.assertGreater(asset["size_bytes"], 1000)

    def test_user_cannot_access_other_users_project(self):
        self.register("a@example.com")
        token = self.csrf("/app/generator")
        r = self.client.post("/app/generator/projects", data={"csrf_token": token, "title": "A Project", "format": "short_9x16"})
        project_id = r.headers["Location"].rstrip("/").split("/")[-1]
        other = self.app.test_client()
        self.register("b@example.com", client=other)
        resp = other.get(f"/app/generator/{project_id}")
        self.assertEqual(resp.status_code, 404)
