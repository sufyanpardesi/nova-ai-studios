from __future__ import annotations

from tests.common import NovaTestCase


class AssistantPhase9Tests(NovaTestCase):
    def test_assistant_requires_login(self):
        r = self.client.get("/app/assistant")
        self.assertEqual(r.status_code, 302)

    def test_new_conversation_send_and_history(self):
        self.register()
        token = self.csrf("/app/assistant")
        r = self.client.post("/app/assistant/new", data={"csrf_token": token})
        self.assertEqual(r.status_code, 302)
        loc = r.headers["Location"]
        self.assertIn("c=", loc)
        cid = loc.split("c=")[-1]
        page = self.client.get(loc)
        self.assertEqual(page.status_code, 200)
        self.assertIn("Local rule-based", page.get_data(as_text=True))

        token2 = self.csrf(loc)
        rs = self.client.post(f"/app/assistant/{cid}/send", data={"csrf_token": token2, "prompt": "Give me a script idea"})
        self.assertEqual(rs.status_code, 302)
        page2 = self.client.get(f"/app/assistant?c={cid}")
        html = page2.get_data(as_text=True)
        self.assertIn("Give me a script idea", html)
        self.assertIn("Local Studio Assistant", html)
        msgs = self.rows("SELECT role, provider FROM assistant_messages WHERE conversation_id=? ORDER BY created_at ASC", (cid,))
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0]["role"], "user")
        self.assertEqual(msgs[1]["role"], "assistant")
        self.assertEqual(msgs[1]["provider"], "local-rule")

    def test_user_cannot_access_other_users_conversation(self):
        self.register("a@example.com")
        token = self.csrf("/app/assistant")
        r = self.client.post("/app/assistant/new", data={"csrf_token": token})
        cid = r.headers["Location"].split("c=")[-1]
        other = self.app.test_client()
        self.register("b@example.com", client=other)
        # other cannot send into A's conversation
        token2 = self.csrf("/app/assistant", client=other)
        resp = other.post(f"/app/assistant/{cid}/send", data={"csrf_token": token2, "prompt": "hi"})
        self.assertEqual(resp.status_code, 404)
        # and cannot see messages
        page = other.get(f"/app/assistant?c={cid}")
        self.assertNotIn("Local Studio Assistant", page.get_data(as_text=True))

    def test_local_reply_uses_only_user_data(self):
        self.register("a@example.com")
        # create a project for A
        token = self.csrf("/app/generator")
        self.client.post("/app/generator/projects", data={"csrf_token": token, "title": "A Secret Project", "format": "short_9x16"})
        token2 = self.csrf("/app/assistant")
        r = self.client.post("/app/assistant/new", data={"csrf_token": token2})
        cid = r.headers["Location"].split("c=")[-1]
        token3 = self.csrf(f"/app/assistant?c={cid}")
        self.client.post(f"/app/assistant/{cid}/send", data={"csrf_token": token3, "prompt": "what are my projects"})

        # user B gets their own snapshot, not A's project title
        other = self.app.test_client()
        self.register("b@example.com", client=other)
        t = other.get("/app/assistant")
        # B creates own conversation
        tokenb = self.csrf("/app/assistant", client=other)
        rb = other.post("/app/assistant/new", data={"csrf_token": tokenb})
        cidb = rb.headers["Location"].split("c=")[-1]
        tokenb2 = self.csrf(f"/app/assistant?c={cidb}", client=other)
        other.post(f"/app/assistant/{cidb}/send", data={"csrf_token": tokenb2, "prompt": "what are my projects"})
        page = other.get(f"/app/assistant?c={cidb}")
        html = page.get_data(as_text=True)
        self.assertNotIn("A Secret Project", html)
        self.assertIn("0 project(s)", html)
