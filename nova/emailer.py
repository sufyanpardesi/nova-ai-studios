"""Provider-independent email delivery.

Backends:

* ``outbox`` (default) writes private JSON files under ``data/outbox``. This is
  a local development adapter; it never claims an email left the device.
* ``smtp`` sends through owner-configured SMTP (Gmail supported). If SMTP is
  selected but credentials are missing, delivery falls back to local outbox.
  If SMTP is configured but sending fails, the message is preserved to local
  outbox for recovery but the result is reported as NOT delivered.
* ``none`` disables delivery and reports that honestly.

Tokens and passwords are never written to application logs. The outbox files
contain the delivered message (including links) because they are the local
outbox record; logs must not contain those bodies.
"""

from __future__ import annotations

import json
import os
import secrets
import smtplib
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path


@dataclass(frozen=True)
class DeliveryResult:
    delivered: bool
    backend: str
    detail: str


@dataclass(frozen=True)
class EmailStatus:
    backend: str
    configured: bool
    detail: str


def outbox_dir(config) -> Path:
    path = Path(config["DATA_DIR"]) / "outbox"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def _from_address(config) -> str:
    name = (config.get("MAIL_FROM_NAME") or "NOVA AI Studios").strip() or "NOVA AI Studios"
    addr = (config.get("MAIL_FROM_ADDRESS") or "").strip()
    if addr:
        return formataddr((name, addr))
    # Backward compat with EMAIL_FROM
    return (config.get("EMAIL_FROM") or formataddr((name, "no-reply@localhost"))).strip()


def _smtp_configured(config) -> bool:
    host = (config.get("SMTP_HOST") or "").strip()
    username = (config.get("SMTP_USERNAME") or "").strip()
    password = config.get("SMTP_APP_PASSWORD") or config.get("SMTP_PASSWORD") or ""
    sender = (config.get("MAIL_FROM_ADDRESS") or "").strip() or (config.get("EMAIL_FROM") or "").strip()
    # Gmail SMTP needs host + username + app password + from address.
    return bool(host and username and password and sender)


def status(config) -> EmailStatus:
    backend = (config.get("EMAIL_BACKEND") or "none").lower()
    if backend == "outbox":
        return EmailStatus(
            backend="outbox",
            configured=True,
            detail="Local development outbox only. No message leaves this device.",
        )
    if backend == "smtp":
        if _smtp_configured(config):
            return EmailStatus(
                backend="smtp",
                configured=True,
                detail=(
                    f"SMTP delivery via {config.get('SMTP_HOST')}:{config.get('SMTP_PORT')} "
                    f"(STARTTLS={'on' if config.get('SMTP_USE_TLS', True) else 'off'}). "
                    "If SMTP fails, message is preserved to local outbox but not marked delivered."
                ),
            )
        return EmailStatus(
            backend="smtp",
            configured=False,
            detail=(
                "SMTP is selected but not fully configured (host/username/app password/from address missing). "
                "NOVA will use local outbox fallback until SMTP is configured."
            ),
        )
    return EmailStatus(
        backend="none",
        configured=False,
        detail="Email delivery is disabled. Verification and reset links cannot be delivered.",
    )


def send_email(config, to: str, subject: str, body: str, html: str | None = None) -> DeliveryResult:
    backend = (config.get("EMAIL_BACKEND") or "none").lower()
    if backend == "outbox":
        return _send_outbox(config, to, subject, body, html, reason="outbox")
    if backend == "smtp":
        if not _smtp_configured(config):
            # Missing config: retain local outbox development mode (honest fallback).
            return _send_outbox(config, to, subject, body, html, reason="smtp_not_configured_fallback")
        result = _send_smtp(config, to, subject, body, html)
        if result.delivered:
            return result
        # SMTP failed: preserve to local outbox but do NOT mark delivered.
        fallback = _send_outbox(config, to, subject, body, html, reason="smtp_failed_fallback")
        if fallback.delivered:
            return DeliveryResult(
                False,
                "smtp",
                f"{result.detail} Message preserved to local outbox for recovery.",
            )
        return DeliveryResult(False, "smtp", f"{result.detail} Outbox fallback also failed.")
    return DeliveryResult(False, "none", "Email delivery is disabled.")


def _send_outbox(config, to: str, subject: str, body: str, html: str | None = None, reason: str = "outbox") -> DeliveryResult:
    try:
        directory = outbox_dir(config)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        name = f"{stamp}-{secrets.token_hex(4)}.json"
        path = directory / name
        payload = {
            "to": to,
            "from": _from_address(config),
            "subject": subject,
            "body": body,
            "html": html or "",
            "reason": reason,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "backend": "outbox",
        }
        # Create with 0600 from the start; never log the body.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
        return DeliveryResult(True, "outbox", f"Written to local outbox: {path}")
    except Exception as exc:  # noqa: BLE001
        return DeliveryResult(False, "outbox", f"Could not write local outbox: {type(exc).__name__}")


def _send_smtp(config, to: str, subject: str, body: str, html: str | None = None) -> DeliveryResult:
    host = (config.get("SMTP_HOST") or "").strip()
    sender = _from_address(config)
    username = (config.get("SMTP_USERNAME") or "").strip()
    password = config.get("SMTP_APP_PASSWORD") or config.get("SMTP_PASSWORD") or ""
    if not host or not username or not password or not (config.get("MAIL_FROM_ADDRESS") or config.get("EMAIL_FROM")):
        return DeliveryResult(False, "smtp", "SMTP is not fully configured.")
    message = EmailMessage()
    message["From"] = sender
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    if html:
        message.add_alternative(html, subtype="html")
    port = int(config.get("SMTP_PORT", 587))
    timeout = int(config.get("SMTP_TIMEOUT", 15))
    use_tls = bool(config.get("SMTP_USE_TLS", True))
    try:
        with smtplib.SMTP(host, port, timeout=timeout) as client:
            client.ehlo()
            if use_tls:
                client.starttls()
                client.ehlo()
            client.login(username, password)
            client.send_message(message)
        return DeliveryResult(True, "smtp", "Accepted by the configured SMTP server.")
    except Exception as exc:  # noqa: BLE001 - never include credentials
        return DeliveryResult(False, "smtp", f"SMTP delivery failed: {type(exc).__name__}")


def _escape(value: str) -> str:
    return (
        (value or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )


def build_action_email(
    *,
    title: str,
    preheader: str,
    greeting: str,
    intro: str,
    action_label: str,
    action_url: str,
    expiry_text: str,
    security_note: str,
    footer_note: str,
) -> tuple[str, str]:
    """Return (plain_text, html) for a transactional NOVA email."""
    plain = "\n".join([
        title,
        "",
        greeting,
        "",
        intro,
        "",
        f"{action_label}: {action_url}",
        "",
        f"Expiry: {expiry_text}",
        "",
        f"Security: {security_note}",
        "",
        footer_note,
        "NOVA AI Studios",
    ])
    safe_title = _escape(title)
    safe_pre = _escape(preheader)
    safe_greeting = _escape(greeting)
    safe_intro = _escape(intro)
    safe_label = _escape(action_label)
    safe_url = _escape(action_url)
    safe_expiry = _escape(expiry_text)
    safe_security = _escape(security_note)
    safe_footer = _escape(footer_note)
    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{safe_title}</title>
</head>
<body style="margin:0;padding:0;background:#0b1220;color:#e5eefb;font-family:Arial,Helvetica,sans-serif;">
  <div style="display:none;max-height:0;overflow:hidden;opacity:0;">{safe_pre}</div>
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#0b1220;padding:24px 12px;">
    <tr><td align="center">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:620px;background:#121b2f;border:1px solid #22314f;border-radius:16px;overflow:hidden;">
        <tr>
          <td style="padding:28px 28px 16px 28px;background:linear-gradient(135deg,#0f1a2e,#13243d);border-bottom:1px solid #22314f;">
            <div style="font-size:12px;letter-spacing:1.6px;color:#8ee6c8;text-transform:uppercase;font-weight:700;">NOVA AI Studios</div>
            <h1 style="margin:10px 0 0 0;font-size:28px;line-height:1.2;color:#f4f8ff;">{safe_title}</h1>
          </td>
        </tr>
        <tr>
          <td style="padding:28px;">
            <p style="margin:0 0 14px 0;font-size:16px;line-height:1.7;color:#e5eefb;">{safe_greeting}</p>
            <p style="margin:0 0 22px 0;font-size:15px;line-height:1.7;color:#c9d7ee;">{safe_intro}</p>
            <p style="margin:0 0 24px 0;">
              <a href="{safe_url}" style="display:inline-block;background:#2dd4a3;color:#062018;text-decoration:none;font-weight:700;padding:14px 22px;border-radius:10px;font-size:15px;">{safe_label}</a>
            </p>
            <p style="margin:0 0 10px 0;font-size:13px;line-height:1.7;color:#9fb2d1;">If the button does not work, copy and paste this link into your browser:</p>
            <p style="margin:0 0 20px 0;font-size:13px;line-height:1.7;word-break:break-all;"><a href="{safe_url}" style="color:#8ee6c8;">{safe_url}</a></p>
            <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 18px 0;background:#0f1728;border:1px solid #22314f;border-radius:10px;">
              <tr><td style="padding:14px 16px;font-size:13px;line-height:1.7;color:#d7e5fb;"><strong style="color:#f4f8ff;">Expiry:</strong> {safe_expiry}</td></tr>
            </table>
            <p style="margin:0 0 10px 0;font-size:13px;line-height:1.7;color:#f3c87a;"><strong>Security:</strong> {safe_security}</p>
            <p style="margin:0;font-size:13px;line-height:1.7;color:#9fb2d1;">{safe_footer}</p>
          </td>
        </tr>
        <tr>
          <td style="padding:18px 28px;background:#0d1526;border-top:1px solid #22314f;font-size:12px;line-height:1.7;color:#8ea2c2;">
            NOVA AI Studios - Transactional security email<br>
            This message was sent because an account action was requested.
          </td>
        </tr>
      </table>
    </td></tr>
  </table>
</body>
</html>"""
    return plain, html
