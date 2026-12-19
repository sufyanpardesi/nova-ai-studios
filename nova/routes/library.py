"""Phase 8 library & upload manager (local, private, user-scoped)."""

from __future__ import annotations

import mimetypes
import os
import re
import uuid
from pathlib import Path

from flask import abort, current_app, flash, g, redirect, render_template, request, send_file, url_for
from werkzeug.utils import secure_filename

from .. import auth, db
from ..security import client_ip, ip_hash, limiter
from .modules import bp

ALLOWED_EXT = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp",
    ".mp4", ".webm", ".mov",
    ".mp3", ".wav", ".ogg", ".m4a",
    ".pdf", ".txt", ".md", ".srt", ".vtt",
}
ALLOWED_MIME_PREFIXES = ("image/", "video/", "audio/", "text/")
ALLOWED_MIME_EXACT = {"application/pdf"}


def _uploads_root() -> Path:
    root = Path(current_app.config["DATA_DIR"]) / current_app.config.get("UPLOAD_DIR_NAME", "uploads")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return root


def _user_dir(user_id: str) -> Path:
    d = _uploads_root() / user_id
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def _safe_name(name: str) -> str:
    name = secure_filename((name or "").replace("\x00", " ")).strip()
    return name[:120] or "file"


def _unique_name(directory: Path, name: str) -> str:
    base = Path(name).stem[:100] or "file"
    ext = Path(name).suffix.lower()[:20]
    candidate = f"{base}{ext}"
    n = 1
    while (directory / candidate).exists():
        n += 1
        candidate = f"{base}-{n}{ext}"[:120]
    return candidate


def _detect_mime(filename: str, provided: str = "") -> str:
    guess, _ = mimetypes.guess_type(filename)
    return (guess or provided or "application/octet-stream").lower()


def _kind_for(mime: str, ext: str) -> str:
    if mime.startswith("image/"): return "image"
    if mime.startswith("video/"): return "video"
    if mime.startswith("audio/"): return "audio"
    if ext in {".srt", ".vtt"}: return "subtitle"
    if mime.startswith("text/") or ext in {".md", ".txt"}: return "other"
    if mime == "application/pdf": return "other"
    return "other"


def _asset_or_404(asset_id: str, user_id: str):
    row = db.query_one("SELECT * FROM media_assets WHERE id = ? AND user_id = ?", (asset_id, user_id))
    if row is None:
        abort(404)
    return row


def _storage_usage(user_id: str) -> int:
    row = db.query_one("SELECT COALESCE(SUM(size_bytes),0) AS total FROM media_assets WHERE user_id = ?", (user_id,))
    return int(row["total"] or 0)


@bp.get("/library")
@auth.login_required
def library():
    q = (request.args.get("q") or "").strip().lower()
    kind = (request.args.get("kind") or "").strip().lower()
    sql = "SELECT * FROM media_assets WHERE user_id = ?"
    params = [g.user["id"]]
    if kind:
        sql += " AND kind = ?"
        params.append(kind)
    if q:
        sql += " AND (LOWER(original_name) LIKE ? OR LOWER(description) LIKE ?)"
        like = f"%{q[:100]}%"
        params.extend([like, like])
    sql += " ORDER BY created_at DESC LIMIT 200"
    assets = db.query_all(sql, tuple(params))
    return render_template(
        "library.html",
        assets=assets,
        q=q,
        kind=kind,
        storage_bytes=_storage_usage(g.user["id"]),
        max_upload_bytes=int(current_app.config.get("MAX_UPLOAD_BYTES", 8 * 1024 * 1024)),
        allowed_ext=sorted(ALLOWED_EXT),
    )


@bp.post("/library/upload")
@auth.login_required
def library_upload():
    limiter().hit("asset", f"ip:{client_ip()}")
    limiter().hit("asset", f"user:{g.user['id']}")
    f = request.files.get("file")
    if not f or not f.filename:
        flash("Choose a file to upload.", "error")
        return redirect(url_for("modules.library"))
    original = _safe_name(f.filename)
    ext = Path(original).suffix.lower()
    if ext not in ALLOWED_EXT:
        flash("This file type is not allowed.", "error")
        return redirect(url_for("modules.library"))
    mime = _detect_mime(original, f.mimetype or "")
    if not (mime.startswith(ALLOWED_MIME_PREFIXES) or mime in ALLOWED_MIME_EXACT):
        flash("This file type is not allowed.", "error")
        return redirect(url_for("modules.library"))
    max_bytes = int(current_app.config.get("MAX_UPLOAD_BYTES", 8 * 1024 * 1024))
    # read limited
    data = f.read(max_bytes + 1)
    if len(data) > max_bytes:
        flash(f"File is too large. Max size is {max_bytes // (1024*1024)} MB.", "error")
        return redirect(url_for("modules.library"))
    if len(data) == 0:
        flash("Uploaded file is empty.", "error")
        return redirect(url_for("modules.library"))

    user_dir = _user_dir(g.user["id"])
    stored_name = _unique_name(user_dir, original)
    # prevent path traversal
    dest = (user_dir / stored_name).resolve()
    if user_dir.resolve() not in dest.parents:
        flash("Invalid file name.", "error")
        return redirect(url_for("modules.library"))
    dest.write_bytes(data)

    asset_id = "ast_" + uuid.uuid4().hex
    now = db.utc_now()
    kind = _kind_for(mime, ext)
    description = (request.form.get("description") or "").replace("\x00", " ").strip()[:500]
    project_id = (request.form.get("project_id") or "").strip() or None
    # validate project ownership if provided
    if project_id:
        proj = db.query_one("SELECT id FROM video_projects WHERE id = ? AND user_id = ?", (project_id, g.user["id"]))
        if proj is None:
            project_id = None
    rel_path = f"{g.user['id']}/{stored_name}"
    db.execute(
        """INSERT INTO media_assets
           (id, user_id, kind, storage_path, mime_type, original_name, size_bytes, checksum, project_id, privacy_status, description, license, attribution, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, 'private', ?, '', '', ?)""",
        (asset_id, g.user["id"], kind, rel_path, mime[:120], original, len(data), project_id, description, now),
    )
    db.audit(g.user["id"], "library.uploaded", f"Uploaded {original[:80]} ({kind})", ip_hash())
    flash("File uploaded to your private library.", "success")
    return redirect(url_for("modules.library"))


@bp.get("/library/<asset_id>/download")
@auth.login_required
def library_download(asset_id: str):
    asset = _asset_or_404(asset_id, g.user["id"])
    path = (_uploads_root() / asset["storage_path"]).resolve()
    user_dir = _user_dir(g.user["id"]).resolve()
    if user_dir not in path.parents and path != user_dir:
        abort(404)
    if not path.exists():
        flash("File is missing from storage.", "error")
        return redirect(url_for("modules.library"))
    return send_file(path, as_attachment=True, download_name=asset["original_name"] or "download")


@bp.post("/library/<asset_id>/rename")
@auth.login_required
def library_rename(asset_id: str):
    limiter().hit("asset", f"ip:{client_ip()}")
    asset = _asset_or_404(asset_id, g.user["id"])
    new_name = _safe_name(request.form.get("name", ""))
    ext = Path(asset["original_name"] or "file").suffix.lower()
    if not new_name.lower().endswith(ext):
        new_name = new_name + ext
    db.execute("UPDATE media_assets SET original_name = ? WHERE id = ? AND user_id = ?", (new_name[:120], asset_id, g.user["id"]))
    db.audit(g.user["id"], "library.renamed", f"Renamed asset {asset_id[:12]}", ip_hash())
    flash("File renamed.", "success")
    return redirect(url_for("modules.library"))


@bp.post("/library/<asset_id>/delete")
@auth.login_required
def library_delete(asset_id: str):
    limiter().hit("asset", f"ip:{client_ip()}")
    asset = _asset_or_404(asset_id, g.user["id"])
    path = (_uploads_root() / asset["storage_path"]).resolve()
    user_dir = _user_dir(g.user["id"]).resolve()
    # delete DB row first (ownership constrained)
    db.execute("DELETE FROM media_assets WHERE id = ? AND user_id = ?", (asset_id, g.user["id"]))
    if user_dir in path.parents and path.exists():
        try:
            path.unlink()
        except Exception:
            current_app.logger.warning("failed to delete asset file %s", path)
    db.audit(g.user["id"], "library.deleted", f"Deleted asset {asset_id[:12]}", ip_hash())
    flash("File deleted.", "success")
    return redirect(url_for("modules.library"))
