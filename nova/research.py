"""Phase 7 trend research service layer.

This module stores *source records* the user enters themselves: a topic, the
source name/URL, when it was retrieved, and the user's own notes. NOVA does not
fetch live trends, does not invent view counts and does not independently
verify sources. The ``source_verified`` flag is only the user's own assertion.
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime
from urllib.parse import urlsplit

from . import db

# Field limits keep stored records predictable and prevent accidental abuse of
# the local database. Notes may be long; identity fields stay short.
LIMITS = {
    "topic": 200,
    "source_name": 200,
    "source_url": 2000,
    "retrieved_at": 64,
    "category": 80,
    "language": 40,
    "summary": 4000,
    "relevance": 2000,
    "notes": 8000,
}

EDITABLE_FIELDS = (
    "channel_id",
    "topic",
    "source_name",
    "source_url",
    "retrieved_at",
    "category",
    "language",
    "summary",
    "relevance",
    "source_verified",
    "notes",
)

EXPORT_FIELDS = (
    "id",
    "channel_id",
    "topic",
    "source_name",
    "source_url",
    "retrieved_at",
    "category",
    "language",
    "summary",
    "relevance",
    "source_verified",
    "notes",
    "created_at",
    "updated_at",
)


class ResearchValidationError(ValueError):
    """Raised when a submitted source record is not acceptable."""

    def __init__(self, messages: list[str]):
        self.messages = list(messages)
        super().__init__("; ".join(self.messages))


def normalize_url(url: str) -> str:
    """Return a comparison key for a source URL.

    Scheme, a leading ``www.`` and trailing slashes are ignored so that
    ``https://www.example.com/a/`` and ``http://example.com/a`` compare equal.
    Query strings and fragments are intentionally kept: they can distinguish
    two different pages on the same site.
    """

    value = (url or "").strip().lower()
    if not value:
        return ""
    if "://" in value:
        value = value.split("://", 1)[1]
    value = value.lstrip("/")
    if value.startswith("www."):
        value = value[4:]
    return value.rstrip("/")


def parse_retrieved_at(value: str) -> str | None:
    """Parse a user-entered date or date-time into a stable ISO string."""

    text = (value or "").strip()
    if not text:
        return None
    candidate = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    return parsed.isoformat(timespec="seconds")


def _clean(raw: dict, key: str) -> str:
    value = raw.get(key, "")
    if value is None:
        return ""
    return str(value).replace("\x00", "").strip()


def normalize_values(raw: dict) -> dict:
    """Convert form input into a plain dictionary of editable fields."""

    values: dict = {}
    for key in EDITABLE_FIELDS:
        if key == "source_verified":
            flag = _clean(raw, key).lower()
            values[key] = 1 if flag in {"1", "on", "yes", "true"} else 0
        else:
            values[key] = _clean(raw, key)
    if not values["language"]:
        values["language"] = "en"
    return values


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def validate_values(values: dict, user_id: str, exclude_id: str | None = None) -> list[str]:
    """Return friendly validation messages (empty list means valid)."""

    errors: list[str] = []
    if not values.get("topic"):
        errors.append("A topic is required.")
    elif len(values["topic"]) > LIMITS["topic"]:
        errors.append(f"Topic must be {LIMITS['topic']} characters or fewer.")

    if not values.get("source_name"):
        errors.append("A source name is required.")
    elif len(values["source_name"]) > LIMITS["source_name"]:
        errors.append(f"Source name must be {LIMITS['source_name']} characters or fewer.")

    source_url = values.get("source_url", "")
    if source_url:
        try:
            parsed = urlsplit(source_url)
        except ValueError:
            parsed = None
        if parsed is None or parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            errors.append("Source URL must be a full http:// or https:// address, or left blank.")
        elif any(character.isspace() for character in source_url):
            errors.append("Source URL cannot contain spaces.")
        elif len(source_url) > LIMITS["source_url"]:
            errors.append(f"Source URL must be {LIMITS['source_url']} characters or fewer.")
    elif len(source_url) > LIMITS["source_url"]:
        errors.append(f"Source URL must be {LIMITS['source_url']} characters or fewer.")

    if not values.get("retrieved_at"):
        errors.append("Enter the date you retrieved this source.")
    elif parse_retrieved_at(values["retrieved_at"]) is None:
        errors.append("Retrieval date is not valid. Use YYYY-MM-DD or a full date and time.")

    for key in ("category", "language", "summary", "relevance", "notes"):
        if len(values.get(key, "")) > LIMITS[key]:
            errors.append(f"{key.replace('_', ' ').capitalize()} is too long.")

    channel_id = values.get("channel_id", "")
    if channel_id:
        owned = db.query_one(
            "SELECT 1 FROM channels WHERE id = ? AND user_id = ?", (channel_id, user_id)
        )
        if owned is None:
            errors.append("Choose one of your own channels, or leave the channel blank.")

    if is_duplicate(user_id, values.get("source_url", ""), values.get("topic", ""), exclude_id):
        errors.append(
            "A record for this topic and source already exists. Edit that record instead "
            "of adding a duplicate."
        )
    return errors


def is_duplicate(
    user_id: str, source_url: str, topic: str, exclude_id: str | None = None
) -> bool:
    """True when the same user already saved this topic from this source."""

    key_url = normalize_url(source_url)
    key_topic = (topic or "").strip().lower()
    if not key_topic:
        return False
    rows = db.query_all(
        "SELECT id, source_url, topic FROM research_records WHERE user_id = ?", (user_id,)
    )
    for row in rows:
        if exclude_id and row["id"] == exclude_id:
            continue
        if normalize_url(row["source_url"]) == key_url and (row["topic"] or "").strip().lower() == key_topic:
            return True
    return False


def list_records(user_id: str, q: str = "", category: str = "") -> list:
    """List only the current user's records, optionally filtered."""

    sql = "SELECT * FROM research_records WHERE user_id = ?"
    params: list = [user_id]
    query = (q or "").strip()
    if query:
        pattern = f"%{_escape_like(query)}%"
        sql += (
            " AND (topic LIKE ? ESCAPE '\\' OR notes LIKE ? ESCAPE '\\' "
            "OR source_name LIKE ? ESCAPE '\\' OR source_url LIKE ? ESCAPE '\\')"
        )
        params.extend([pattern, pattern, pattern, pattern])
    selected_category = (category or "").strip()
    if selected_category:
        sql += " AND category = ?"
        params.append(selected_category)
    sql += " ORDER BY retrieved_at DESC, created_at DESC, id DESC"
    return db.query_all(sql, tuple(params))


def get_record(user_id: str, record_id: str):
    """Fetch a record only when it belongs to ``user_id``."""

    return db.query_one(
        "SELECT * FROM research_records WHERE id = ? AND user_id = ?", (record_id, user_id)
    )


def _stored_values(values: dict) -> tuple:
    return (
        values["channel_id"] or None,
        values["topic"],
        values["source_name"],
        values["source_url"],
        parse_retrieved_at(values["retrieved_at"]),
        values["category"],
        values["language"],
        values["summary"],
        values["relevance"],
        values["source_verified"],
        values["notes"],
    )


def create_record(user_id: str, raw: dict, ip_hash: str = ""):
    """Validate and insert a new source record owned by ``user_id``."""

    values = normalize_values(raw)
    errors = validate_values(values, user_id)
    if errors:
        raise ResearchValidationError(errors)

    record_id = "res_" + secrets.token_urlsafe(12)
    now = db.utc_now()
    db.execute(
        """INSERT INTO research_records
           (id, user_id, channel_id, topic, source_name, source_url, retrieved_at,
            category, language, summary, relevance, source_verified, notes,
            created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (record_id, user_id, *_stored_values(values), now, now),
    )
    db.audit(
        user_id,
        "research.created",
        f"Source record created (id={record_id[:16]}).",
        ip_hash,
    )
    return get_record(user_id, record_id)


def update_record(user_id: str, record_id: str, raw: dict, ip_hash: str = ""):
    """Update an owned record. Returns None when the id is not owned."""

    if get_record(user_id, record_id) is None:
        return None
    values = normalize_values(raw)
    errors = validate_values(values, user_id, exclude_id=record_id)
    if errors:
        raise ResearchValidationError(errors)

    db.execute(
        """UPDATE research_records SET channel_id = ?, topic = ?, source_name = ?,
               source_url = ?, retrieved_at = ?, category = ?, language = ?,
               summary = ?, relevance = ?, source_verified = ?, notes = ?,
               updated_at = ?
           WHERE id = ? AND user_id = ?""",
        (*_stored_values(values), db.utc_now(), record_id, user_id),
    )
    db.audit(
        user_id,
        "research.updated",
        f"Source record updated (id={record_id[:16]}).",
        ip_hash,
    )
    return get_record(user_id, record_id)


def delete_record(user_id: str, record_id: str, ip_hash: str = "") -> bool:
    """Delete an owned record. Returns False when the id is not owned."""

    if get_record(user_id, record_id) is None:
        return False
    db.execute(
        "DELETE FROM research_records WHERE id = ? AND user_id = ?", (record_id, user_id)
    )
    db.audit(
        user_id,
        "research.deleted",
        f"Source record deleted (id={record_id[:16]}).",
        ip_hash,
    )
    return True


def export_records(user_id: str) -> str:
    """Return only the current user's research records as JSON.

    The payload contains no credentials, session data or other users' rows.
    """

    rows = db.query_all(
        "SELECT * FROM research_records WHERE user_id = ? ORDER BY created_at DESC, id DESC",
        (user_id,),
    )
    payload = {
        "exported_at": db.utc_now(),
        "count": len(rows),
        "records": [{key: row[key] for key in EXPORT_FIELDS} for row in rows],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)
