"""Phase 7 trend research engine (local, source-recorded, no fake trends)."""

from __future__ import annotations

import csv
import io
import uuid

from flask import Response, abort, flash, g, redirect, render_template, request, url_for

from .. import auth, db
from ..security import client_ip, ip_hash, limiter
from .modules import bp


def _clean(v: str, limit: int) -> str:
    return (v or "").replace("\x00", " ").strip()[:limit]


@bp.get("/trends")
@auth.login_required
def trends():
    q = _clean(request.args.get("q", ""), 100).lower()
    category = _clean(request.args.get("category", ""), 60)
    sql = "SELECT * FROM research_records WHERE user_id = ?"
    params = [g.user["id"]]
    if q:
        like = f"%{q}%"
        sql += " AND (LOWER(topic) LIKE ? OR LOWER(summary) LIKE ? OR LOWER(notes) LIKE ? OR LOWER(source_name) LIKE ?)"
        params.extend([like, like, like, like])
    if category:
        sql += " AND category = ?"
        params.append(category)
    sql += " ORDER BY created_at DESC LIMIT 200"
    rows = db.query_all(sql, tuple(params))
    categories = db.query_all("SELECT DISTINCT category FROM research_records WHERE user_id=? AND category != '' ORDER BY category ASC", (g.user["id"],))
    return render_template("research.html", rows=rows, q=q, category=category, categories=[r["category"] for r in categories])


@bp.post("/trends/save")
@auth.login_required
def trends_save():
    limiter().hit("research", f"ip:{client_ip()}")
    limiter().hit("research", f"user:{g.user['id']}")
    topic = _clean(request.form.get("topic", ""), 200)
    source_name = _clean(request.form.get("source_name", ""), 120)
    source_url = _clean(request.form.get("source_url", ""), 500)
    category = _clean(request.form.get("category", ""), 60)
    summary = _clean(request.form.get("summary", ""), 4000)
    notes = _clean(request.form.get("notes", ""), 4000)
    relevance = _clean(request.form.get("relevance", ""), 200)
    language = _clean(request.form.get("language", "en"), 20) or "en"
    source_verified = 1 if request.form.get("source_verified") == "yes" else 0
    if len(topic) < 2:
        flash("Topic is required.", "error")
        return redirect(url_for("modules.trends"))
    if not source_name:
        flash("Source name is required (be honest about where this came from).", "error")
        return redirect(url_for("modules.trends"))
    now = db.utc_now()
    rid = "res_" + uuid.uuid4().hex
    db.execute(
        """INSERT INTO research_records
           (id, user_id, channel_id, topic, source_name, source_url, retrieved_at, category, language, summary, relevance, source_verified, notes, created_at, updated_at)
           VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (rid, g.user["id"], topic, source_name, source_url, now, category, language, summary, relevance, source_verified, notes, now, now),
    )
    db.audit(g.user["id"], "research.saved", f"Saved research {topic[:80]}", ip_hash())
    flash("Research record saved.", "success")
    return redirect(url_for("modules.trends"))


@bp.post("/trends/<record_id>/delete")
@auth.login_required
def trends_delete(record_id: str):
    limiter().hit("research", f"ip:{client_ip()}")
    row = db.query_one("SELECT id FROM research_records WHERE id=? AND user_id=?", (record_id, g.user["id"]))
    if row is None:
        abort(404)
    db.execute("DELETE FROM research_records WHERE id=? AND user_id=?", (record_id, g.user["id"]))
    db.audit(g.user["id"], "research.deleted", f"Deleted research {record_id[:12]}", ip_hash())
    flash("Research record deleted.", "success")
    return redirect(url_for("modules.trends"))


@bp.get("/trends/export.csv")
@auth.login_required
def trends_export_csv():
    rows = db.query_all(
        """SELECT topic, category, source_name, source_url, retrieved_at, summary, relevance, source_verified, notes, created_at
           FROM research_records WHERE user_id=? ORDER BY created_at DESC""",
        (g.user["id"],),
    )
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["topic","category","source_name","source_url","retrieved_at","summary","relevance","source_verified","notes","created_at"])
    for r in rows:
        writer.writerow([r[k] for k in ["topic","category","source_name","source_url","retrieved_at","summary","relevance","source_verified","notes","created_at"]])
    return Response(out.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=nova-research.csv"})
