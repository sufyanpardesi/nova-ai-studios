"""Phase 8: Upload History (real local records only)."""

from __future__ import annotations

from flask import g, render_template, request

from .. import auth, db
from .modules import bp


def _clean(v: str, limit: int) -> str:
    return (v or "").replace("\x00", " ").strip()[:limit]


@bp.get("/history")
@auth.login_required
def history():
    status_filter = (request.args.get("status") or "").strip()
    q = _clean(request.args.get("q", ""), 100).lower()
    sql = """SELECT u.*, p.title AS project_title, c.title AS channel_title
             FROM uploads u
             LEFT JOIN video_projects p ON p.id=u.video_project_id AND p.user_id=u.user_id
             LEFT JOIN channels c ON c.id=u.channel_id AND c.user_id=u.user_id
             WHERE u.user_id=?"""
    params = [g.user["id"]]
    if status_filter:
        sql += " AND u.status=?"
        params.append(status_filter)
    if q:
        like = f"%{q}%"
        sql += " AND (LOWER(COALESCE(u.title,'')) LIKE ? OR LOWER(COALESCE(u.error_message,'')) LIKE ? OR LOWER(COALESCE(p.title,'')) LIKE ?)"
        params.extend([like, like, like])
    sql += " ORDER BY COALESCE(u.uploaded_at, u.updated_at, u.created_at) DESC, u.created_at DESC LIMIT 300"
    rows = db.query_all(sql, tuple(params))
    events = db.query_all(
        """SELECT j.*, u.title AS upload_title
           FROM upload_jobs j JOIN uploads u ON u.id=j.upload_id AND u.user_id=j.user_id
           WHERE j.user_id=? ORDER BY j.created_at DESC LIMIT 100""",
        (g.user["id"],),
    )
    return render_template("upload_history.html", rows=rows, events=events, status_filter=status_filter, q=q)
