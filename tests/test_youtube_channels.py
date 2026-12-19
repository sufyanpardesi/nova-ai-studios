"""Phase 3 YouTube channel connection tests (mocked OAuth/API)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from nova import db, token_crypto, youtube
from tests.common import NovaTestCase


def _future_iso(seconds=3600):
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat(timespec="seconds")


class YouTubeBase(NovaTestCase):
    extra_config = {
        "YOUTUBE_CLIENT_ID": "yt-client-id.apps.googleusercontent.com",
        "YOUTUBE_CLIENT_SECRET": "yt-secret-never-real",
        "YOUTUBE_REDIRECT_URI": "http://localhost:4000/app/channels/youtube/callback",
        "YOUTUBE_OAUTH_ENABLED": True,
        "TOKEN_ENCRYPTION_KEY": token_crypto.generate_key(),
    }

    def setUp(self):
        super().setUp()
        self.post_calls = []
        self.get_calls = []
        self.token_payload = {
            "access_token": "access-token-1",
            "refresh_token": "refresh-token-1",
            "expires_in": 3600,
            "scope": "https://www.googleapis.com/auth/youtube.readonly",
            "token_type": "Bearer",
        }
        self.channels_payload = {
            "items": [
                {
                    "id": "UC123MAIN",
                    "snippet": {
                        "title": "My Main Channel",
                        "description": "Test description",
                        "customUrl": "@mymain",
                        "thumbnails": {"medium": {"url": "https://example.com/thumb.jpg"}},
                    },
                }
            ]
        }

        def fake_post(url, data):
            self.post_calls.append((url, dict(data)))
            if url.endswith("/token"):
                return dict(self.token_payload)
            if url.endswith("/revoke"):
                return {"_http_status": 200}
            return {"_http_status": 404, "error": "not_found"}

        def fake_get(url, headers):
            self.get_calls.append((url, dict(headers)))
            if "channels?" in url:
                return dict(self.channels_payload)
            return {"_http_status": 404, "error": "not_found"}

        self.app.config["YOUTUBE_HTTP_POST"] = fake_post
        self.app.config["YOUTUBE_HTTP_GET"] = fake_get

    def start_connect(self, client=None):
        client = client or self.client
        token = self.csrf("/app/channels", client=client)
        return client.post("/app/channels/youtube/connect", data={"csrf_token": token})

    def callback(self, state, code="auth-code-1", client=None):
        client = client or self.client
        return client.get(f"/app/channels/youtube/callback?state={state}&code={code}")

    def connect_channel(self, client=None, select_ids=None, submit_select=True):
        """Run OAuth callback and (by default) confirm channel selection.

        The flow is: connect -> callback -> pending selection -> confirm.
        `select_ids=None` means select all candidates shown.
        `submit_select=False` stops after callback (pending selection created).
        """
        client = client or self.client
        resp = self.start_connect(client=client)
        self.assertEqual(resp.status_code, 302)
        location = resp.headers["Location"]
        self.assertIn("state=", location)
        state = location.split("state=")[1].split("&")[0]
        from urllib.parse import unquote
        state = unquote(state)
        cb = self.callback(state, client=client)
        self.assertEqual(cb.status_code, 302)
        self.assertIn("/app/channels/select?selection_id=", cb.headers["Location"])
        if not submit_select:
            return cb
        selection_id = cb.headers["Location"].split("selection_id=")[1].split("&")[0]
        selection_id = unquote(selection_id)
        return self.confirm_selection(selection_id, select_ids=select_ids, client=client)

    def confirm_selection(self, selection_id, select_ids=None, client=None):
        client = client or self.client
        page = client.get(f"/app/channels/select?selection_id={selection_id}")
        self.assertEqual(page.status_code, 200)
        if select_ids is None:
            # select all candidates rendered
            import re
            select_ids = re.findall(r'name="channel_ids" value="([^"]+)"', page.get_data(as_text=True))
        token = self.csrf(f"/app/channels/select?selection_id={selection_id}", client=client)
        from werkzeug.datastructures import MultiDict
        payload = MultiDict([("csrf_token", token), ("selection_id", selection_id)])
        for cid in select_ids:
            payload.add("channel_ids", cid)
        return client.post("/app/channels/select/confirm", data=payload)

    def cancel_selection(self, selection_id, client=None):
        client = client or self.client
        token = self.csrf(f"/app/channels/select?selection_id={selection_id}", client=client)
        return client.post("/app/channels/select/cancel", data={"csrf_token": token, "selection_id": selection_id})

    def channel_row(self, user_email="creator@example.com", external_id="UC123MAIN"):
        uid = self.user_id(user_email)
        return self.row("SELECT * FROM channels WHERE user_id=? AND platform='youtube' AND external_id=?", (uid, external_id))


class YouTubeConfigTests(YouTubeBase):
    def test_connect_disabled_when_flag_off(self):
        self.app.config["YOUTUBE_OAUTH_ENABLED"] = False
        self.register()
        resp = self.start_connect()
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/app/channels", resp.headers["Location"])
        page = self.client.get("/app/channels")
        self.assertIn("disabled", page.get_data(as_text=True).lower())

    def test_missing_encryption_key_disables_connect(self):
        self.app.config["TOKEN_ENCRYPTION_KEY"] = ""
        self.register()
        st = youtube.status(self.app.config)
        self.assertFalse(st.enabled)
        self.assertFalse(st.key_ready)
        resp = self.start_connect()
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM youtube_connect_states")["c"], 0)

    def test_invalid_encryption_key_disables_connect(self):
        self.app.config["TOKEN_ENCRYPTION_KEY"] = "too-short"
        self.register()
        st = youtube.status(self.app.config)
        self.assertFalse(st.enabled)
        self.assertFalse(st.key_ready)


class YouTubeCryptoTests(YouTubeBase):
    def test_encrypt_decrypt_round_trip(self):
        key = token_crypto.load_key(self.app.config["TOKEN_ENCRYPTION_KEY"])
        enc = token_crypto.encrypt("my-refresh-token", key, aad="youtube:u1:c1")
        self.assertNotIn("my-refresh-token", enc)
        dec = token_crypto.decrypt(enc, key, aad="youtube:u1:c1")
        self.assertEqual(dec, "my-refresh-token")

    def test_wrong_aad_fails(self):
        key = token_crypto.load_key(self.app.config["TOKEN_ENCRYPTION_KEY"])
        enc = token_crypto.encrypt("secret", key, aad="a")
        with self.assertRaises(token_crypto.TokenCryptoError):
            token_crypto.decrypt(enc, key, aad="b")

    def test_tampered_ciphertext_fails(self):
        key = token_crypto.load_key(self.app.config["TOKEN_ENCRYPTION_KEY"])
        enc = token_crypto.encrypt("secret", key, aad="a")
        raw = bytearray(enc.encode())
        raw[-2] = ord("A") if raw[-2] != ord("A") else ord("B")
        with self.assertRaises(token_crypto.TokenCryptoError):
            token_crypto.decrypt(raw.decode(), key, aad="a")


class YouTubeOAuthFlowTests(YouTubeBase):
    def test_connect_redirect_contains_pkce_and_readonly_scope(self):
        self.register()
        resp = self.start_connect()
        self.assertEqual(resp.status_code, 302)
        loc = resp.headers["Location"]
        self.assertIn("accounts.google.com", loc)
        self.assertIn("code_challenge=", loc)
        self.assertIn("code_challenge_method=S256", loc)
        self.assertIn("youtube.readonly", loc)
        self.assertNotIn("youtube.upload", loc)
        self.assertNotIn("youtube.force-ssl", loc)
        self.assertIn("access_type=offline", loc)
        # state stored hashed
        row = self.row("SELECT * FROM youtube_connect_states")
        self.assertIsNotNone(row)
        self.assertEqual(row["user_id"], self.user_id())
        self.assertNotIn("state=", row["state_hash"])  # it's a hash

    def test_callback_stores_channel_and_encrypted_tokens(self):
        self.register()
        self.connect_channel()
        ch = self.channel_row()
        self.assertIsNotNone(ch)
        self.assertEqual(ch["title"], "My Main Channel")
        self.assertEqual(ch["external_id"], "UC123MAIN")
        self.assertEqual(ch["status"], "connected")
        conn = self.row("SELECT * FROM oauth_connections WHERE provider='youtube'")
        self.assertIsNotNone(conn)
        self.assertIsNotNone(conn["access_token_encrypted"])
        self.assertIsNotNone(conn["refresh_token_encrypted"])
        self.assertNotIn("access-token-1", conn["access_token_encrypted"])
        self.assertNotIn("refresh-token-1", conn["refresh_token_encrypted"])
        # tokens never in page
        page = self.client.get("/app/channels")
        body = page.get_data(as_text=True)
        self.assertNotIn("access-token-1", body)
        self.assertNotIn("refresh-token-1", body)
        self.assertNotIn(conn["access_token_encrypted"] or "", body)

    def test_callback_rejects_invalid_state(self):
        self.register()
        resp = self.callback("not-a-real-state")
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM channels")["c"], 0)

    def test_state_is_single_use(self):
        self.register()
        resp = self.start_connect()
        from urllib.parse import unquote
        state = unquote(resp.headers["Location"].split("state=")[1].split("&")[0])
        first = self.callback(state)
        self.assertEqual(first.status_code, 302)
        self.assertIn("selection_id=", first.headers["Location"])
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM youtube_pending_selections")["c"], 1)
        # replay
        second = self.callback(state)
        self.assertEqual(second.status_code, 302)
        self.assertNotIn("selection_id=", second.headers["Location"])
        # no duplicate pending selection / no channels saved
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM youtube_pending_selections")["c"], 1)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM channels")["c"], 0)

    def test_expired_state_rejected(self):
        self.register()
        resp = self.start_connect()
        from urllib.parse import unquote
        state = unquote(resp.headers["Location"].split("state=")[1].split("&")[0])
        con = self.db()
        try:
            con.execute("UPDATE youtube_connect_states SET expires_at=?", ("2000-01-01T00:00:00+00:00",))
            con.commit()
        finally:
            con.close()
        cb = self.callback(state)
        self.assertEqual(cb.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM channels")["c"], 0)

    def test_oauth_error_callback_handled(self):
        self.register()
        resp = self.client.get("/app/channels/youtube/callback?error=access_denied")
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM channels")["c"], 0)

    def test_invalid_auth_code_handled(self):
        self.register()
        def fake_post(url, data):
            if url.endswith("/token"):
                return {"_http_status": 400, "error": "invalid_grant"}
            return {"_http_status": 200}
        self.app.config["YOUTUBE_HTTP_POST"] = fake_post
        resp = self.start_connect()
        from urllib.parse import unquote
        state = unquote(resp.headers["Location"].split("state=")[1].split("&")[0])
        cb = self.callback(state)
        self.assertEqual(cb.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM channels")["c"], 0)
        page = self.client.get("/app/channels")
        self.assertNotIn("refresh-token", page.get_data(as_text=True))

    def test_no_channel_account_shows_honest_message(self):
        self.register()
        self.channels_payload = {"items": []}
        resp = self.start_connect()
        from urllib.parse import unquote
        state = unquote(resp.headers["Location"].split("state=")[1].split("&")[0])
        cb = self.callback(state)
        self.assertEqual(cb.status_code, 302)
        self.assertIn("/app/channels", cb.headers["Location"])
        self.assertNotIn("selection_id=", cb.headers["Location"])
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM channels")["c"], 0)
        # token connection should be cleaned up
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM oauth_connections WHERE provider='youtube'")["c"], 0)
        page = self.client.get("/app/channels")
        body = page.get_data(as_text=True).lower()
        self.assertIn("no youtube channel", body)

    def test_multiple_channels_per_user(self):
        self.register()
        self.channels_payload = {
            "items": [
                {"id": "UC1", "snippet": {"title": "Channel One", "description": "d1", "thumbnails": {}}},
                {"id": "UC2", "snippet": {"title": "Channel Two", "description": "d2", "thumbnails": {}}},
            ]
        }
        self.connect_channel()
        rows = self.rows("SELECT * FROM channels WHERE user_id=? ORDER BY external_id", (self.user_id(),))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["external_id"], "UC1")
        self.assertEqual(rows[1]["external_id"], "UC2")
        page = self.client.get("/app/channels")
        body = page.get_data(as_text=True)
        self.assertIn("Channel One", body)
        self.assertIn("Channel Two", body)


class YouTubeIsolationTests(YouTubeBase):
    def test_cross_user_cannot_see_or_disconnect_channel(self):
        # user A connects
        self.register(email="a@example.com", display_name="User A")
        self.connect_channel()
        ch = self.channel_row(user_email="a@example.com")
        self.assertIsNotNone(ch)

        # user B
        other = self.app.test_client()
        self.register(email="b@example.com", display_name="User B", client=other)
        page = other.get("/app/channels")
        body = page.get_data(as_text=True)
        self.assertNotIn("My Main Channel", body)
        self.assertNotIn("UC123MAIN", body)

        # user B tries to disconnect A's channel
        token = self.csrf("/app/channels", client=other)
        resp = other.post(f"/app/channels/{ch['id']}/disconnect", data={"csrf_token": token})
        self.assertEqual(resp.status_code, 302)
        # channel still exists
        still = self.row("SELECT * FROM channels WHERE id=?", (ch["id"],))
        self.assertIsNotNone(still)

    def test_cross_user_cannot_sync_channel(self):
        self.register(email="a@example.com", display_name="User A")
        self.connect_channel()
        ch = self.channel_row(user_email="a@example.com")
        other = self.app.test_client()
        self.register(email="b@example.com", display_name="User B", client=other)
        token = self.csrf("/app/channels", client=other)
        resp = other.post(f"/app/channels/{ch['id']}/sync", data={"csrf_token": token})
        self.assertEqual(resp.status_code, 302)
        # no sync happened (get_calls only had initial connect)
        sync_calls = [u for u,_ in self.get_calls if "channels?" in u]
        self.assertEqual(len(sync_calls), 1)

    def test_state_cannot_be_consumed_by_other_user(self):
        self.register(email="a@example.com", display_name="User A")
        resp = self.start_connect()
        from urllib.parse import unquote
        state = unquote(resp.headers["Location"].split("state=")[1].split("&")[0])
        other = self.app.test_client()
        self.register(email="b@example.com", display_name="User B", client=other)
        cb = self.callback(state, client=other)
        self.assertEqual(cb.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM channels")["c"], 0)


class YouTubeDisconnectTests(YouTubeBase):
    def test_disconnect_removes_channel_and_tokens(self):
        self.register()
        self.connect_channel()
        ch = self.channel_row()
        conn_row = self.row("SELECT * FROM oauth_connections WHERE provider='youtube'")
        self.assertIsNotNone(conn_row)
        token = self.csrf("/app/channels")
        resp = self.client.post(f"/app/channels/{ch['id']}/disconnect", data={"csrf_token": token})
        self.assertEqual(resp.status_code, 302)
        self.assertIsNone(self.row("SELECT * FROM channels WHERE id=?", (ch["id"],)))
        self.assertIsNone(self.row("SELECT * FROM oauth_connections WHERE id=?", (conn_row["id"],)))
        # revoke was attempted
        revoke_calls = [u for u,_ in self.post_calls if u.endswith('/revoke')]
        self.assertTrue(len(revoke_calls) >= 1)

    def test_disconnect_requires_csrf(self):
        self.register()
        self.connect_channel()
        ch = self.channel_row()
        resp = self.client.post(f"/app/channels/{ch['id']}/disconnect", data={})
        self.assertEqual(resp.status_code, 403)
        self.assertIsNotNone(self.row("SELECT * FROM channels WHERE id=?", (ch["id"],)))

    def test_disconnect_nonexistent_channel_safe(self):
        self.register()
        token = self.csrf("/app/channels")
        resp = self.client.post("/app/channels/ch_missing/disconnect", data={"csrf_token": token})
        self.assertEqual(resp.status_code, 302)


class YouTubeRefreshTests(YouTubeBase):
    def test_sync_refreshes_expired_access_token(self):
        self.register()
        self.connect_channel()
        ch = self.channel_row()
        # expire the token
        con = self.db()
        try:
            con.execute("UPDATE oauth_connections SET expires_at=? WHERE provider='youtube'", ("2000-01-01T00:00:00+00:00",))
            # also clear access token to force refresh
            con.commit()
        finally:
            con.close()

        refreshed = {"access_token": "access-token-2", "expires_in": 3600, "token_type": "Bearer"}
        calls = []
        def fake_post(url, data):
            calls.append((url, dict(data)))
            if url.endswith('/token'):
                # if refresh_token grant
                if data.get('grant_type') == 'refresh_token':
                    return dict(refreshed)
                return dict(self.token_payload)
            if url.endswith('/revoke'):
                return {"_http_status": 200}
            return {}
        self.app.config["YOUTUBE_HTTP_POST"] = fake_post

        token = self.csrf("/app/channels")
        resp = self.client.post(f"/app/channels/{ch['id']}/sync", data={"csrf_token": token})
        self.assertEqual(resp.status_code, 302)
        refresh_calls = [d for u,d in calls if d.get('grant_type') == 'refresh_token']
        self.assertEqual(len(refresh_calls), 1)
        self.assertEqual(refresh_calls[0]['refresh_token'], 'refresh-token-1')
        # new token stored encrypted
        conn = self.row("SELECT * FROM oauth_connections WHERE provider='youtube'")
        key = token_crypto.load_key(self.app.config['TOKEN_ENCRYPTION_KEY'])
        from nova.youtube import _aad
        decrypted = token_crypto.decrypt(conn['access_token_encrypted'], key, aad=_aad(conn['id'], self.user_id()))
        self.assertEqual(decrypted, 'access-token-2')

    def test_invalid_grant_marks_reconnect_needed(self):
        self.register()
        self.connect_channel()
        ch = self.channel_row()
        con = self.db()
        try:
            con.execute("UPDATE oauth_connections SET expires_at=? WHERE provider='youtube'", ("2000-01-01T00:00:00+00:00",))
            con.commit()
        finally:
            con.close()
        def fake_post(url, data):
            if url.endswith('/token') and data.get('grant_type') == 'refresh_token':
                return {"_http_status": 400, "error": "invalid_grant"}
            if url.endswith('/token'):
                return dict(self.token_payload)
            return {"_http_status": 200}
        self.app.config["YOUTUBE_HTTP_POST"] = fake_post
        token = self.csrf("/app/channels")
        resp = self.client.post(f"/app/channels/{ch['id']}/sync", data={"csrf_token": token})
        self.assertEqual(resp.status_code, 302)
        updated = self.row("SELECT status FROM channels WHERE id=?", (ch['id'],))
        self.assertEqual(updated['status'], 'error')
        page = self.client.get('/app/channels')
        self.assertIn('Reconnect', page.get_data(as_text=True))

    def test_missing_encryption_key_blocks_sync(self):
        self.register()
        self.connect_channel()
        ch = self.channel_row()
        # break key
        self.app.config['TOKEN_ENCRYPTION_KEY'] = ''
        token = self.csrf('/app/channels')
        resp = self.client.post(f"/app/channels/{ch['id']}/sync", data={"csrf_token": token})
        self.assertEqual(resp.status_code, 302)
        page = self.client.get('/app/channels')
        body = page.get_data(as_text=True)
        self.assertNotIn('access-token-1', body)
        self.assertNotIn('refresh-token-1', body)


class YouTubeSecurityTests(YouTubeBase):
    def test_no_tokens_in_audit_details(self):
        self.register()
        self.connect_channel()
        rows = self.rows("SELECT detail FROM audit_log WHERE event LIKE 'youtube.%'")
        blob = "\n".join((r['detail'] or '') for r in rows)
        self.assertNotIn('access-token-1', blob)
        self.assertNotIn('refresh-token-1', blob)
        self.assertNotIn('yt-secret', blob)

    def test_connect_requires_csrf(self):
        self.register()
        resp = self.client.post('/app/channels/youtube/connect', data={})
        self.assertEqual(resp.status_code, 403)

    def test_disconnect_requires_login(self):
        resp = self.app.test_client().post('/app/channels/someid/disconnect', data={'csrf_token': 'x'})
        # Should be 403 CSRF or redirect to login depending; but no action.
        self.assertIn(resp.status_code, (302, 401, 403))

    def test_channels_page_requires_login(self):
        resp = self.app.test_client().get('/app/channels')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/auth/login', resp.headers['Location'])


class YouTubeSelectionFlowTests(YouTubeBase):
    def test_callback_redirects_to_selection_and_does_not_save_channels(self):
        self.register()
        cb = self.connect_channel(submit_select=False)
        self.assertIn('/app/channels/select?selection_id=', cb.headers['Location'])
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM channels")['c'], 0)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM youtube_pending_selections WHERE used_at IS NULL")['c'], 1)
        # connection exists but no channels saved yet
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM oauth_connections WHERE provider='youtube'")['c'], 1)

    def test_selection_page_lists_candidates_and_hides_tokens(self):
        self.register()
        cb = self.connect_channel(submit_select=False)
        from urllib.parse import unquote
        selection_id = unquote(cb.headers['Location'].split('selection_id=')[1].split('&')[0])
        page = self.client.get(f'/app/channels/select?selection_id={selection_id}')
        body = page.get_data(as_text=True)
        self.assertEqual(page.status_code, 200)
        self.assertIn('My Main Channel', body)
        self.assertIn('UC123MAIN', body)
        self.assertNotIn('access-token-1', body)
        self.assertNotIn('refresh-token-1', body)
        self.assertIn('name="channel_ids"', body)

    def test_confirm_saves_only_selected_channels(self):
        self.register()
        self.channels_payload = {
            "items": [
                {"id": "UC1", "snippet": {"title": "Channel One", "description": "d1", "thumbnails": {}}},
                {"id": "UC2", "snippet": {"title": "Channel Two", "description": "d2", "thumbnails": {}}},
            ]
        }
        cb = self.connect_channel(submit_select=False)
        from urllib.parse import unquote
        selection_id = unquote(cb.headers['Location'].split('selection_id=')[1].split('&')[0])
        resp = self.confirm_selection(selection_id, select_ids=["UC2"])
        self.assertEqual(resp.status_code, 302)
        rows = self.rows("SELECT external_id, title FROM channels WHERE user_id=? ORDER BY external_id", (self.user_id(),))
        self.assertEqual([r['external_id'] for r in rows], ['UC2'])
        self.assertEqual(rows[0]['title'], 'Channel Two')
        # selection consumed/cleaned up
        sel = self.row("SELECT * FROM youtube_pending_selections WHERE id=?", (selection_id,))
        self.assertIsNone(sel)

    def test_empty_selection_discards_connection_and_tokens(self):
        self.register()
        cb = self.connect_channel(submit_select=False)
        from urllib.parse import unquote
        selection_id = unquote(cb.headers['Location'].split('selection_id=')[1].split('&')[0])
        resp = self.confirm_selection(selection_id, select_ids=[])
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM channels")['c'], 0)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM oauth_connections WHERE provider='youtube'")['c'], 0)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM youtube_pending_selections WHERE used_at IS NULL")['c'], 0)
        revoke_calls = [u for u,_ in self.post_calls if u.endswith('/revoke')]
        self.assertTrue(len(revoke_calls) >= 1)
        page = self.client.get('/app/channels')
        self.assertIn('No channels were saved', page.get_data(as_text=True))

    def test_cancel_discards_connection_and_tokens(self):
        self.register()
        cb = self.connect_channel(submit_select=False)
        from urllib.parse import unquote
        selection_id = unquote(cb.headers['Location'].split('selection_id=')[1].split('&')[0])
        resp = self.cancel_selection(selection_id)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM channels")['c'], 0)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM oauth_connections WHERE provider='youtube'")['c'], 0)
        revoke_calls = [u for u,_ in self.post_calls if u.endswith('/revoke')]
        self.assertTrue(len(revoke_calls) >= 1)

    def test_confirm_requires_csrf(self):
        self.register()
        cb = self.connect_channel(submit_select=False)
        from urllib.parse import unquote
        selection_id = unquote(cb.headers['Location'].split('selection_id=')[1].split('&')[0])
        resp = self.client.post('/app/channels/select/confirm', data={'selection_id': selection_id, 'channel_ids': 'UC123MAIN'})
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM channels")['c'], 0)

    def test_cancel_requires_csrf(self):
        self.register()
        cb = self.connect_channel(submit_select=False)
        from urllib.parse import unquote
        selection_id = unquote(cb.headers['Location'].split('selection_id=')[1].split('&')[0])
        resp = self.client.post('/app/channels/select/cancel', data={'selection_id': selection_id})
        self.assertEqual(resp.status_code, 403)
        # selection still pending
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM youtube_pending_selections WHERE used_at IS NULL")['c'], 1)

    def test_invalid_selection_rejected(self):
        self.register()
        token = self.csrf('/app/channels')
        resp = self.client.post('/app/channels/select/confirm', data={'csrf_token': token, 'selection_id': 'nope', 'channel_ids': 'UC123MAIN'})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM channels")['c'], 0)

    def test_selection_cannot_be_replayed(self):
        self.register()
        cb = self.connect_channel(submit_select=False)
        from urllib.parse import unquote
        selection_id = unquote(cb.headers['Location'].split('selection_id=')[1].split('&')[0])
        first = self.confirm_selection(selection_id, select_ids=['UC123MAIN'])
        self.assertEqual(first.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM channels")['c'], 1)
        # replay
        token = self.csrf('/app/channels')
        from werkzeug.datastructures import MultiDict
        replay = self.client.post('/app/channels/select/confirm', data=MultiDict([('csrf_token', token), ('selection_id', selection_id), ('channel_ids', 'UC123MAIN')]))
        self.assertEqual(replay.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM channels")['c'], 1)

    def test_expired_selection_rejected(self):
        self.register()
        cb = self.connect_channel(submit_select=False)
        from urllib.parse import unquote
        selection_id = unquote(cb.headers['Location'].split('selection_id=')[1].split('&')[0])
        con = self.db()
        try:
            con.execute("UPDATE youtube_pending_selections SET expires_at=?", ("2000-01-01T00:00:00+00:00",))
            con.commit()
        finally:
            con.close()
        token = self.csrf('/app/channels')
        from werkzeug.datastructures import MultiDict
        resp = self.client.post('/app/channels/select/confirm', data=MultiDict([('csrf_token', token), ('selection_id', selection_id), ('channel_ids', 'UC123MAIN')]))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM channels")['c'], 0)

    def test_cross_user_cannot_confirm_selection(self):
        self.register(email='a@example.com', display_name='User A')
        cb = self.connect_channel(submit_select=False)
        from urllib.parse import unquote
        selection_id = unquote(cb.headers['Location'].split('selection_id=')[1].split('&')[0])
        other = self.app.test_client()
        self.register(email='b@example.com', display_name='User B', client=other)
        token = self.csrf('/app/channels', client=other)
        from werkzeug.datastructures import MultiDict
        resp = other.post('/app/channels/select/confirm', data=MultiDict([('csrf_token', token), ('selection_id', selection_id), ('channel_ids', 'UC123MAIN')]))
        self.assertEqual(resp.status_code, 302)
        # no channel saved for either due to cross-user attempt; original still pending
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM channels WHERE user_id=?", (self.user_id('b@example.com'),))['c'], 0)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM channels WHERE user_id=?", (self.user_id('a@example.com'),))['c'], 0)
        pending = self.row("SELECT used_at FROM youtube_pending_selections WHERE id=?", (selection_id,))
        self.assertIsNone(pending['used_at'])

    def test_cross_user_cannot_view_selection_page(self):
        self.register(email='a@example.com', display_name='User A')
        cb = self.connect_channel(submit_select=False)
        from urllib.parse import unquote
        selection_id = unquote(cb.headers['Location'].split('selection_id=')[1].split('&')[0])
        other = self.app.test_client()
        self.register(email='b@example.com', display_name='User B', client=other)
        resp = other.get(f'/app/channels/select?selection_id={selection_id}')
        self.assertEqual(resp.status_code, 302)
        # redirected away (invalid/expired for that user)
        self.assertIn('/app/channels', resp.headers['Location'])

    def test_tampered_channel_id_not_saved(self):
        self.register()
        cb = self.connect_channel(submit_select=False)
        from urllib.parse import unquote
        selection_id = unquote(cb.headers['Location'].split('selection_id=')[1].split('&')[0])
        resp = self.confirm_selection(selection_id, select_ids=['UC_NOT_IN_CANDIDATES'])
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM channels")['c'], 0)
        # connection cleaned up (treated as empty selection)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM oauth_connections WHERE provider='youtube'")['c'], 0)


class YouTubeUnconfiguredUITests(NovaTestCase):
    """Connect button must remain visible even when OAuth is not configured."""

    extra_config = {
        "YOUTUBE_CLIENT_ID": "",
        "YOUTUBE_CLIENT_SECRET": "",
        "YOUTUBE_REDIRECT_URI": "",
        "YOUTUBE_OAUTH_ENABLED": False,
        "TOKEN_ENCRYPTION_KEY": "",
    }

    def test_status_reports_unconfigured_honestly(self):
        st = youtube.status(self.app.config)
        self.assertFalse(st.configured)
        self.assertFalse(st.enabled)
        self.assertFalse(st.key_ready)
        self.assertIn("not configured", st.reason.lower())

    def test_connect_button_visible_when_unconfigured(self):
        self.register()
        page = self.client.get("/app/channels")
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        # The Connect button (form posting to the connect route) must be present.
        self.assertIn("/app/channels/youtube/connect", html)
        self.assertIn("Connect YouTube Channel", html)

    def test_connect_click_shows_configuration_explanation(self):
        self.register()
        token = self.csrf("/app/channels")
        resp = self.client.post("/app/channels/youtube/connect", data={"csrf_token": token})
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/app/channels", resp.headers["Location"])
        page = self.client.get("/app/channels")
        html = page.get_data(as_text=True)
        self.assertIn("not configured", html.lower())
        # No OAuth state should be created when unconfigured.
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM youtube_connect_states")["c"], 0)

    def test_no_fake_connected_channel_shown(self):
        self.register()
        page = self.client.get("/app/channels")
        html = page.get_data(as_text=True)
        self.assertIn("No YouTube channel connected", html)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM channels")["c"], 0)

