# Phase 3 Readiness Audit Report (Roman Urdu)

## Scope (audit only)
- Project: `~/projects/nova-ai-studios`
- Yeh sirf readiness audit hai. **Phase 3 implementation start nahi ki gayi.**
- Kisi real YouTube account ko connect nahi kiya gaya, koi external account action nahi liya gaya.

## 1) Existing YouTube-related architecture
- Navigation me `My Channels` Phase 3 module maujood hai (`nova/navigation.py`) — abhi "Coming soon" page render hota hai (`nova/routes/modules.py`).
- DB schema me future-ready tables maujood hain: `oauth_connections`, `channels`, `channel_preferences` (plus uploads/schedules etc.), lekin Phase 2 me active YouTube workflow nahi.
- Google sign-in (Phase 2) sirf identity ke liye hai: scopes `openid email profile` (`nova/google_oauth.py`), YouTube scope nahi.
- `config` me `YOUTUBE_ENABLED=False` hard-coded.
- Koi YouTube Data API client, channel sync, token refresh/encryption flow, ya upload/publish code implement nahi.

## 2) Google OAuth requirements (Phase 3 ke liye)
- Phase 2 Google sign-in se alag, least-privilege YouTube access flow design karna hoga.
- OAuth consent screen configured hona chahiye (testing mode me test users).
- Scopes minimal aur justified hon (YouTube read/manage jo Phase 3 spec allow kare; abhi koi YouTube scope add nahi).
- Incremental consent / clear user intent zaroori. Sign-in identity aur YouTube channel access ko confuse na kiya jaye.
- Redirect URI exact match, HTTPS production.
- State/nonce/PKCE same security bar maintain.

## 3) YouTube Data API requirements
- Owner ko Google Cloud project me YouTube Data API enable karna hoga (owner action).
- API calls sirf authorized user ke channels/data tak limited.
- Quota-aware design (read/list calls bhi quota use karti hain).
- Error handling: quota exceeded, revoked token, insufficient scope, channel not found.

## 4) OAuth consent / redirect URI requirements
- Consent screen: app name/support/dev contact, test users in testing.
- Redirect URI exact configured value (local dev aur production alag).
- Authorized JS origins/redirects Google Console me match.
- `NOVA_PUBLIC_BASE_URL` production HTTPS par set.

## 5) Required credentials and owner actions
- Google Cloud project ownership/access.
- OAuth client ID/secret (server-side env only).
- YouTube Data API enable.
- Consent screen setup + test users.
- Real browser OAuth test owner ke sath.
- (Agar SMTP notifications chahiye) SMTP/App Password config.

## 6) Database tables and migration needs
- Existing tables usable base: `oauth_connections`, `channels`, `channel_preferences`.
- Needed (likely): encrypted token storage fields/strategy (access/refresh tokens), token expiry/scope/audience metadata, channel sync timestamps, revoke/disconnect status, per-user ownership constraints/indexes.
- Migration additive honi chahiye, verified backup se pehle.
- Secrets/tokens plaintext DB me store na hon; encryption-at-rest strategy required.

## 7) Channel ownership and tenant isolation
- Har channel row user_id scoped; existing composite FK patterns follow karein.
- Channel connect/disconnect/sync endpoints par server-side auth + CSRF + ownership checks.
- Ek user ka channel/token data doosre user ko kabhi visible na ho (404/deny pattern).
- OAuth callback state me user binding verify ho.

## 8) Secure token storage and encryption requirements
- Access/refresh tokens encrypted at rest (app-level key management; key env/secret file se, logs me nahi).
- Minimum scopes; refresh token sirf zarurat par.
- Token rotation/revocation handling.
- Logs/audit/exports me tokens kabhi expose na hon.
- Disconnect par local tokens revoke/delete (aur jahan supported ho Google revocation).

## 9) Channel connection/disconnection/reconnection flows
- Connect: signed-in user -> consent -> callback -> validate state -> fetch channels list -> user confirms selected channel(s) -> store minimal metadata + encrypted tokens.
- Disconnect: ownership check + CSRF + remove/revoke tokens + mark disconnected.
- Reconnect: re-consent/re-link same user/channel safely; stale tokens cleanup.
- No automatic upload/publish action.

## 10) Quota limits and free-tier limitations
- YouTube Data API quota limited (daily quota units). Channel list/read/sync calls quota consume karte hain.
- Free tier sufficient for small manual tests, lekin bulk sync/polling risky.
- Quota exhaustion par graceful errors; no fake "connected/synced" state.
- Google OAuth consent/testing limits external.

## 11) Automated test coverage needed
- OAuth state/scope/redirect validation for YouTube flow.
- Mocked YouTube API responses (channels list, empty, forbidden, quota errors).
- Token encryption/decryption (no plaintext leak).
- Disconnect/reconnect/idempotency tests.
- Cross-user isolation/IDOR tests for channel routes.
- CSRF/rate-limit tests.
- Migration tests preserving existing data.

## 12) Security and privacy risks
- Token leakage (DB/logs/export/UI) — highest risk.
- Over-broad OAuth scopes.
- CSRF on connect/disconnect callbacks/actions.
- Cross-tenant channel access.
- Stale/revoked tokens causing confusing state.
- Quota/abuse causing denial.

## 13) Dependencies and blockers
- Owner Google Cloud/OAuth/YouTube API config (blocker for real test).
- Encryption key strategy decision.
- Final Phase 3 product scope confirmation from existing spec (My Channels manager first; no upload automation).
- No browser automation in this environment for real OAuth UX test.

## 14) Exact implementation sequence for Phase 3
1. Finalize Phase 3 scope (My Channels connect/list/disconnect only; no uploads/public publish).
2. Add config flags/env for YouTube OAuth (disabled by default) + scope constants (least privilege).
3. Design migration: token storage (encrypted), channel sync metadata; backup+tests.
4. Implement server-side YouTube OAuth connect flow (state/PKCE/nonce, user-bound).
5. Implement mocked YouTube API client for channel listing/verification.
6. Implement channel connect callback: verify ownership, store encrypted tokens, upsert channels.
7. Implement My Channels UI (real data only), disconnect/reconnect actions.
8. Add audit events (no secrets), rate limits, CSRF, isolation.
9. Add automated tests (mocked API) + migration tests.
10. Run doctor + full tests + backup verification.
11. Real owner-configured browser OAuth test only after explicit approval/config.

## Recommendation
- Phase 3 start karne se pehle real Google sign-in (Phase 2) ka owner-configured browser test complete karein.
- Phase 3 me YouTube scopes Phase 2 sign-in se alag rakhein. No public upload/publish in Phase 3.
