"""Test-only helpers for Google OAuth ID-token verification.

The project has no ``cryptography``/``jwt`` dependency, so these helpers build
and RS256-sign synthetic ID tokens with a fixed 2048-bit test key. They prove
the verifier's signature, issuer, audience, expiry and nonce checks in
isolation. They do **not** prove a live Google integration.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time

KEY_ID = "nova-test-key-1"
N = int(
    "21789531871392504405778562513010165215338627381044823461773621018250710854574759444076616118008511008635961982597393766426252652764380231256162125083762226065976419288084873913248485656877451759231987591640795303189437392173286889797500508533064454434975332284913893875664027418351759476422616218857083389808526368801429201969493986199476717652088738304485504068408317764200234658668134601599753202397689588355859741135771170691776165617132136080765473828540676310462542763702634738563998423025122111183010881239900950364622093995720897747808864261046337746763366188611492367458401318054732363228851779405631595111853"
)
E = 65537
D = int(
    "1644762716752044178027473774384870948018374195554095269319531000462124702039784167261959197640845689606208766466412972252478323286470070403348246529279212236574535700721056368903676679502765672107674178187085377189650835086763969114061293860156398005551413229373774097119336308323331158427494124459251896323928396369860549431766759694084877954692178180415889232335662744560671381210809387886811899299342624708568270321845764265326367423171521674779044073587795804570227622087426340697932196449654297487073785719835935138004260901510675088854187280356617221553743306990531241667238204836823141118718002253881501994881"
)


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def jwks() -> dict:
    return {
        "keys": [
            {
                "kty": "RSA",
                "alg": "RS256",
                "use": "sig",
                "kid": KEY_ID,
                "n": b64url(N.to_bytes(256, "big")),
                "e": b64url(E.to_bytes(3, "big")),
            }
        ]
    }


def _rs256_sign(message: bytes) -> bytes:
    digest = hashlib.sha256(message).digest()
    digest_info = bytes.fromhex("3031300d060960864801650304020105000420")
    t = digest_info + digest
    k = 256
    encoded = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    signature = pow(int.from_bytes(encoded, "big"), D, N)
    return signature.to_bytes(k, "big")


def sign_id_token(claims: dict, kid: str = KEY_ID) -> str:
    header = {"alg": "RS256", "typ": "JWT", "kid": kid}
    header_b64 = b64url(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = b64url(json.dumps(claims, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    signature_b64 = b64url(_rs256_sign(signing_input))
    return f"{header_b64}.{payload_b64}.{signature_b64}"


def claims(
    client_id: str,
    nonce: str,
    *,
    subject: str = "google-subject-1",
    email: str = "google.user@example.com",
    email_verified: bool = True,
    issuer: str = "https://accounts.google.com",
    audience: str | None = None,
    now: float | None = None,
    ttl: int = 300,
    name: str = "Google User",
) -> dict:
    issued = time.time() if now is None else now
    return {
        "iss": issuer,
        "aud": audience or client_id,
        "sub": subject,
        "email": email,
        "email_verified": email_verified,
        "name": name,
        "picture": "https://example.invalid/avatar.png",
        "iat": int(issued),
        "exp": int(issued + ttl),
        "nonce": nonce,
    }
