from __future__ import annotations

import json

from tests.common import NovaTestCase


class IntelligencePhase5Tests(NovaTestCase):
    def _seed_channel(self, user_id: str, *, with_tokens: bool = True, status: str = "connected"):
        from nova import db, token_crypto
        from nova.youtube import _aad

        now = "2026-01-01T00:00:00+00:00"
        conn_id = "yoc_test_1"
        key = token_crypto.load_key("MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=")
        self.app.config["TOKEN_ENCRYPTION_KEY"] = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="
        enc_access = enc_refresh = None
        if with_tokens:
            enc_access = token_crypto.encrypt("access-token", key, aad=_aad(conn_id, user_id))
            enc_refresh = token_crypto.encrypt("refresh-token", key, aad=_aad(conn_id, user_id))
        con = self.db()
        try:
            con.execute(
                """INSERT INTO oauth_connections
                   (id, user_id, provider, provider_account_id, email, display_name, avatar_url,
                    access_token_encrypted, refresh_token_encrypted, scopes, expires_at, created_at, updated_at)
                   VALUES (?, ?, 'youtube', ?, '', '', '', ?, ?, ?, ?, ?, ?)""",
                (conn_id, user_id, "prov-chan-1", enc_access, enc_refresh,
                 "https://www.googleapis.com/auth/youtube.readonly",
                 "2099-01-01T00:00:00+00:00", now, now),
            )
            con.execute(
                """INSERT INTO channels
                   (id, user_id, oauth_connection_id, platform, external_id, title, handle, description,
                    thumbnail_url, status, connected_at, last_synced_at)
                   VALUES (?, ?, ?, 'youtube', ?, ?, ?, ?, ?, ?, ?, ?)""",
                ("ch_test_1", user_id, conn_id, "UC123", "My Channel", "@my", "desc", "https://img/t.jpg", status, now, None),
            )
            con.commit()
        finally:
            con.close()
        return "ch_test_1"

    def test_intelligence_requires_login(self):
        response = self.client.get("/app/intelligence")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/auth/login", response.headers["Location"])

    def test_empty_state_without_channel(self):
        self.register()
        response = self.client.get("/app/intelligence")
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertIn("No YouTube channel connected", html)
        self.assertNotIn("12345", html)

    def test_page_shows_saved_metadata_and_unavailable_labels(self):
        self.register()
        uid = self.user_id()
        self._seed_channel(uid)
        # save a snapshot with partial metrics (real values only)
        con = self.db()
        try:
            con.execute(
                """INSERT INTO channel_snapshots
                   (id, user_id, channel_id, captured_at, title, description, thumbnail_url, metrics_json, source)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                ("snap1", uid, "ch_test_1", "2026-01-02T00:00:00+00:00", "My Channel", "desc", "", json.dumps({"viewCount": "10", "videoCount": "2"}), "youtube_data_api"),
            )
            con.commit()
        finally:
            con.close()

        response = self.client.get("/app/intelligence?channel=ch_test_1")
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertIn("My Channel", html)
        self.assertIn("UC123", html)
        self.assertIn("10", html)
        self.assertIn("2", html)
        # unavailable labels shown (no fake numbers)
        self.assertIn("Unavailable", html)
        self.assertNotIn("Subscribers</span><strong>0", html)

    def test_refresh_blocked_when_youtube_not_enabled(self):
        self.register()
        uid = self.user_id()
        self._seed_channel(uid)
        token = self.csrf("/app/intelligence?channel=ch_test_1")
        response = self.client.post(
            "/app/intelligence/refresh",
            data={"csrf_token": token, "channel_id": "ch_test_1"},
        )
        self.assertEqual(response.status_code, 302)
        # no snapshot created
        row = self.row("SELECT COUNT(*) AS c FROM channel_snapshots")
        self.assertEqual(row["c"], 0)

    def test_refresh_with_mocked_youtube_saves_real_snapshot_and_videos(self):
        self.register()
        uid = self.user_id()
        self._seed_channel(uid)
        self.app.config["YOUTUBE_OAUTH_ENABLED"] = True
        self.app.config["YOUTUBE_CLIENT_ID"] = "cid"
        self.app.config["YOUTUBE_CLIENT_SECRET"] = "secret"
        self.app.config["YOUTUBE_REDIRECT_URI"] = "http://localhost/cb"

        def fake_get(url, headers):
            if url.startswith("https://www.googleapis.com/youtube/v3/channels?"):
                return {
                    "_http_status": 200,
                    "items": [{
                        "id": "UC123",
                        "snippet": {"title": "My Channel", "description": "real desc", "customUrl": "@my", "thumbnails": {"default": {"url": "https://img/t.jpg"}}},
                        "statistics": {"viewCount": "100", "subscriberCount": "5", "videoCount": "2", "hiddenSubscriberCount": False},
                    }],
                }
            if url.startswith("https://www.googleapis.com/youtube/v3/search?"):
                return {
                    "_http_status": 200,
                    "items": [
                        {"id": {"videoId": "vidA"}, "snippet": {"title": "Video A", "description": "da", "publishedAt": "2026-01-03T00:00:00Z", "thumbnails": {"default": {"url": "https://img/a.jpg"}}}},
                        {"id": {"videoId": "vidB"}, "snippet": {"title": "Video B", "description": "db", "publishedAt": "2026-01-02T00:00:00Z", "thumbnails": {}}},
                    ],
                }
            if url.startswith("https://www.googleapis.com/youtube/v3/videos?"):
                return {
                    "_http_status": 200,
                    "items": [
                        {"id": "vidA", "statistics": {"viewCount": "50", "likeCount": "3", "commentCount": "1"}},
                        {"id": "vidB", "statistics": {"viewCount": "20"}},
                    ],
                }
            raise AssertionError(f"unexpected url {url}")

        self.app.config["YOUTUBE_HTTP_GET"] = fake_get
        token = self.csrf("/app/intelligence?channel=ch_test_1")
        response = self.client.post(
            "/app/intelligence/refresh",
            data={"csrf_token": token, "channel_id": "ch_test_1"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("channel=ch_test_1", response.headers["Location"])

        snap = self.row("SELECT metrics_json, source FROM channel_snapshots WHERE channel_id = ? ORDER BY captured_at DESC LIMIT 1", ("ch_test_1",))
        self.assertIsNotNone(snap)
        metrics = json.loads(snap["metrics_json"])
        self.assertEqual(metrics["viewCount"], "100")
        self.assertEqual(metrics["subscriberCount"], "5")
        self.assertEqual(snap["source"], "youtube_data_api")

        videos = self.rows("SELECT video_id, title, view_count, like_count, comment_count FROM channel_videos WHERE channel_id = ? ORDER BY video_id", ("ch_test_1",))
        self.assertEqual(len(videos), 2)
        self.assertEqual(videos[0]["video_id"], "vidA")
        self.assertEqual(videos[0]["view_count"], "50")
        self.assertEqual(videos[1]["video_id"], "vidB")
        self.assertEqual(videos[1]["like_count"], "")  # not returned by API -> unavailable, not faked

        page = self.client.get("/app/intelligence?channel=ch_test_1")
        html = page.get_data(as_text=True)
        self.assertIn("Video A", html)
        self.assertIn("100", html)
        self.assertIn("Unavailable", html)  # vidB like/comment unavailable

    def test_user_cannot_refresh_other_users_channel(self):
        self.register("owner@example.com")
        uid = self.user_id("owner@example.com")
        self._seed_channel(uid)
        self.app.config["YOUTUBE_OAUTH_ENABLED"] = True
        self.app.config["YOUTUBE_CLIENT_ID"] = "cid"
        self.app.config["YOUTUBE_CLIENT_SECRET"] = "secret"
        self.app.config["YOUTUBE_REDIRECT_URI"] = "http://localhost/cb"
        self.app.config["YOUTUBE_HTTP_GET"] = lambda url, headers: (_ for _ in ()).throw(AssertionError("should not call API"))

        other = self.app.test_client()
        self.register("other@example.com", client=other)
        token = self.csrf("/app/intelligence", client=other)
        resp = other.post("/app/intelligence/refresh", data={"csrf_token": token, "channel_id": "ch_test_1"})
        self.assertEqual(resp.status_code, 302)
        # no snapshot created
        row = self.row("SELECT COUNT(*) AS c FROM channel_snapshots")
        self.assertEqual(row["c"], 0)

    def test_quota_error_is_honest_and_saves_nothing(self):
        self.register()
        uid = self.user_id()
        self._seed_channel(uid)
        self.app.config["YOUTUBE_OAUTH_ENABLED"] = True
        self.app.config["YOUTUBE_CLIENT_ID"] = "cid"
        self.app.config["YOUTUBE_CLIENT_SECRET"] = "secret"
        self.app.config["YOUTUBE_REDIRECT_URI"] = "http://localhost/cb"

        def fake_get(url, headers):
            return {"_http_status": 403, "error": {"errors": [{"reason": "quotaExceeded"}]}}

        self.app.config["YOUTUBE_HTTP_GET"] = fake_get
        token = self.csrf("/app/intelligence?channel=ch_test_1")
        response = self.client.post("/app/intelligence/refresh", data={"csrf_token": token, "channel_id": "ch_test_1"}, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertIn("quota", html.lower())
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM channel_snapshots")["c"], 0)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM channel_videos")["c"], 0)
