"""RFC 6238 TOTP and recovery-code primitive tests."""

from __future__ import annotations

import base64
import time
import unittest

from nova import totp


class TOTPVectorTests(unittest.TestCase):
    """Published RFC 6238 SHA-1 vectors (8-digit), adapted to 6 digits."""

    SECRET = base64.b32encode(b"12345678901234567890").decode("ascii").rstrip("=")

    def test_rfc6238_vectors(self):
        vectors = {
            59: "287082",
            1111111109: "081804",
            1111111111: "050471",
            1234567890: "005924",
            2000000000: "279037",
        }
        for timestamp, expected in vectors.items():
            self.assertEqual(totp.code_at(self.SECRET, timestamp), expected, timestamp)

    def test_verify_accepts_current_and_adjacent_window(self):
        secret = totp.generate_secret()
        now = time.time()
        self.assertIsNotNone(totp.verify(secret, totp.code_at(secret, now)))
        self.assertIsNotNone(totp.verify(secret, totp.code_at(secret, now - 30)))
        self.assertIsNotNone(totp.verify(secret, totp.code_at(secret, now + 30)))
        self.assertIsNone(totp.verify(secret, totp.code_at(secret, now + 120)))

    def test_replay_guard_rejects_old_step(self):
        secret = totp.generate_secret()
        step = totp.step_at()
        code = totp.code_at(secret, time.time())
        self.assertEqual(totp.verify(secret, code, minimum_step=step), None)


class TOTPValidationTests(unittest.TestCase):
    def test_invalid_codes_are_rejected(self):
        secret = totp.generate_secret()
        for bad in ("", "12345", "abcdef", "1234567", " 12 34 5 "):
            self.assertIsNone(totp.verify(secret, bad), bad)

    def test_invalid_secret_raises(self):
        with self.assertRaises(totp.TOTPError):
            totp.decode_secret("not valid base32 !!!")
        with self.assertRaises(totp.TOTPError):
            totp.decode_secret("")

    def test_grouping_and_provisioning_uri(self):
        secret = "JBSWY3DPEHPK3PXP"
        self.assertEqual(totp.group_secret(secret), "JBSW Y3DP EHPK 3PXP")
        uri = totp.provisioning_uri(secret, "user@example.com")
        self.assertTrue(uri.startswith("otpauth://totp/"))
        self.assertIn("secret=JBSWY3DPEHPK3PXP", uri)
        self.assertIn("issuer=NOVA%20AI%20Studios", uri)


if __name__ == "__main__":
    unittest.main()
