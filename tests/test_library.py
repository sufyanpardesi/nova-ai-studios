from __future__ import annotations

import io

from tests.common import NovaTestCase


class LibraryPhase8Tests(NovaTestCase):
    def test_library_requires_login(self):
        r = self.client.get("/app/library")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/auth/login", r.headers["Location"])

    def test_upload_list_download_rename_delete(self):
        self.register()
        token = self.csrf("/app/library")
        data = {
            "csrf_token": token,
            "description": "my note",
            "file": (io.BytesIO(b"hello world"), "note.txt"),
        }
        r = self.client.post("/app/library/upload", data=data, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 302)
        row = self.row("SELECT id, original_name, kind, size_bytes, user_id FROM media_assets")
        self.assertIsNotNone(row)
        self.assertEqual(row["original_name"], "note.txt")
        self.assertEqual(row["kind"], "other")
        self.assertEqual(row["user_id"], self.user_id())

        page = self.client.get("/app/library")
        self.assertEqual(page.status_code, 200)
        self.assertIn("note.txt", page.get_data(as_text=True))

        dl = self.client.get(f"/app/library/{row['id']}/download")
        self.assertEqual(dl.status_code, 200)
        self.assertEqual(dl.data, b"hello world")

        # rename
        token2 = self.csrf("/app/library")
        rr = self.client.post(f"/app/library/{row['id']}/rename", data={"csrf_token": token2, "name": "renamed"})
        self.assertEqual(rr.status_code, 302)
        row2 = self.row("SELECT original_name FROM media_assets WHERE id=?", (row["id"],))
        self.assertIn("renamed", row2["original_name"])

        # delete
        token3 = self.csrf("/app/library")
        rd = self.client.post(f"/app/library/{row['id']}/delete", data={"csrf_token": token3})
        self.assertEqual(rd.status_code, 302)
        self.assertIsNone(self.row("SELECT id FROM media_assets WHERE id=?", (row["id"],)))

    def test_upload_rejects_bad_extension(self):
        self.register()
        token = self.csrf("/app/library")
        data = {"csrf_token": token, "file": (io.BytesIO(b"#!/bin/sh\necho hi"), "evil.sh")}
        r = self.client.post("/app/library/upload", data=data, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 302)
        self.assertIsNone(self.row("SELECT id FROM media_assets"))

    def test_user_cannot_download_other_users_file(self):
        self.register("a@example.com")
        token = self.csrf("/app/library")
        data = {"csrf_token": token, "file": (io.BytesIO(b"secret"), "a.txt")}
        self.client.post("/app/library/upload", data=data, content_type="multipart/form-data")
        asset_id = self.row("SELECT id FROM media_assets")["id"]

        other = self.app.test_client()
        self.register("b@example.com", client=other)
        r = other.get(f"/app/library/{asset_id}/download")
        self.assertEqual(r.status_code, 404)
