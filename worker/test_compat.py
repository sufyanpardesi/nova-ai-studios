"""M1 local compatibility checks for ``/`` and ``/healthz``.

Uses only the standard library and the already-installed Flask test client.
It never imports a database migration, never touches the real ``data/`` tree,
and does not require Wrangler. The Cloudflare Workers runtime check is skipped
with an explicit reason when ``workers`` is unavailable.
"""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

from worker.entry import build_worker_app

_APPROVED_TMP = Path("/data/user/0/ai.antigem/files/usr/tmp/opencode")


class M1CompatibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(
            prefix="nova-m1-",
            dir=str(_APPROVED_TMP) if _APPROVED_TMP.is_dir() else None,
        )
        cls.app = build_worker_app(
            DATA_DIR=cls._tmp.name,
            DB_PATH=str(Path(cls._tmp.name) / "nova-test.db"),
            SECRET_KEY="m1-local-test-key-only-" + "x" * 48,
            COOKIE_SECURE=False,
            TESTING=True,
        )
        cls.client = cls.app.test_client()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_01_worker_entry_module_imports_offline(self) -> None:
        import worker.entry as entry

        self.assertTrue(callable(entry.build_worker_app))
        # Offline: no Worker app is built and no filesystem path is created.
        if importlib.util.find_spec("workers") is None:
            self.assertIsNone(entry.app)
            self.assertIsNone(entry.Default)

    def test_02_root_route(self) -> None:
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/html", response.content_type)
        self.assertGreater(len(response.data), 0)
        # Existing templates must keep their /static/... URLs.
        self.assertIn(b"/static/", response.data)

    def test_03_healthz_route(self) -> None:
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["database"], "ok")
        self.assertEqual(payload["app"], "NOVA AI Studios")
        self.assertIn("version", payload)
        self.assertIn("phase", payload)
        self.assertIn("time", payload)
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")

    def test_04_existing_static_paths_unchanged(self) -> None:
        response = self.client.get("/static/css/app.css")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/css", response.content_type)
        response.close()

    def test_05_cloudflare_worker_runtime(self) -> None:
        if importlib.util.find_spec("workers") is None:
            self.skipTest(
                "Cloudflare 'workers' runtime module is not installed locally "
                "(offline blocker); this is not a Worker-runtime success"
            )
        import worker.entry as entry

        self.assertIsNotNone(entry.Default)


if __name__ == "__main__":
    unittest.main()
