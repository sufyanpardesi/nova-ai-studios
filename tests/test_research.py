from __future__ import annotations

from tests.common import NovaTestCase


class ResearchPhase7Tests(NovaTestCase):
    def test_research_requires_login(self):
        r = self.client.get("/app/trends")
        self.assertEqual(r.status_code, 302)

    def test_save_filter_delete_export(self):
        self.register()
        token = self.csrf("/app/trends")
        r = self.client.post("/app/trends/save", data={
            "csrf_token": token,
            "topic": "AI video tips",
            "category": "education",
            "source_name": "manual note",
            "source_url": "https://example.com/source",
            "summary": "Useful topic",
            "relevance": "High for tutorials",
            "notes": "verify later",
            "source_verified": "yes",
        })
        self.assertEqual(r.status_code, 302)
        row = self.row("SELECT topic, source_name, source_verified, user_id FROM research_records")
        self.assertEqual(row["topic"], "AI video tips")
        self.assertEqual(row["source_name"], "manual note")
        self.assertEqual(row["source_verified"], 1)
        self.assertEqual(row["user_id"], self.user_id())

        page = self.client.get("/app/trends?q=video")
        self.assertIn("AI video tips", page.get_data(as_text=True))
        page2 = self.client.get("/app/trends?category=education")
        self.assertIn("AI video tips", page2.get_data(as_text=True))

        export = self.client.get("/app/trends/export.csv")
        self.assertEqual(export.status_code, 200)
        self.assertIn("AI video tips", export.get_data(as_text=True))

        token2 = self.csrf("/app/trends")
        rid = self.row("SELECT id FROM research_records")["id"]
        rd = self.client.post(f"/app/trends/{rid}/delete", data={"csrf_token": token2})
        self.assertEqual(rd.status_code, 302)
        self.assertIsNone(self.row("SELECT id FROM research_records WHERE id=?", (rid,)))

    def test_user_isolation(self):
        self.register("a@example.com")
        token = self.csrf("/app/trends")
        self.client.post("/app/trends/save", data={"csrf_token": token, "topic": "Secret topic", "source_name": "manual"})
        other = self.app.test_client()
        self.register("b@example.com", client=other)
        page = other.get("/app/trends")
        self.assertNotIn("Secret topic", page.get_data(as_text=True))
