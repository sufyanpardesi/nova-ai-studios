"""Phase 8: Analytics (real local data only; no fabricated metrics)."""

from __future__ import annotations

from flask import current_app, g, render_template

from .. import auth, db
from .modules import bp


def _count(sql, params=()):
    row = db.query_one(sql, params)
    return int(list(row.keys() and row)[0]) if row else 0


@bp.get("/analytics")
@auth.login_required
def analytics():
    uid = g.user["id"]
    # Real local workspace data only.
    project_rows = db.query_all("SELECT status, COUNT(*) AS c FROM video_projects WHERE user_id=? GROUP BY status", (uid,))
    project_status = {r["status"]: int(r["c"]) for r in project_rows}
    upload_rows = db.query_all("SELECT status, COUNT(*) AS c FROM uploads WHERE user_id=? GROUP BY status", (uid,))
    upload_status = {r["status"]: int(r["c"]) for r in upload_rows}
    schedule_rows = db.query_all("SELECT status, COUNT(*) AS c FROM schedules WHERE user_id=? GROUP BY status", (uid,))
    schedule_status = {r["status"]: int(r["c"]) for r in schedule_rows}

    totals = {
        "projects": _count("SELECT COUNT(*) AS c FROM video_projects WHERE user_id=?", (uid,)),
        "channels": _count("SELECT COUNT(*) AS c FROM channels WHERE user_id=?", (uid,)),
        "uploads": _count("SELECT COUNT(*) AS c FROM uploads WHERE user_id=?", (uid,)),
        "schedules": _count("SELECT COUNT(*) AS c FROM schedules WHERE user_id=?", (uid,)),
        "assets": _count("SELECT COUNT(*) AS c FROM media_assets WHERE user_id=?", (uid,)),
        "research": _count("SELECT COUNT(*) AS c FROM research_records WHERE user_id=?", (uid,)),
        "reviews": _count("SELECT COUNT(*) AS c FROM project_reviews WHERE user_id=?", (uid,)),
        "render_jobs": _count("SELECT COUNT(*) AS c FROM render_jobs WHERE user_id=?", (uid,)),
    }

    # Real channel snapshots (only what API stored). No fake metrics.
    snapshots = db.query_all(
        """SELECT s.captured_at, s.channel_id, c.title AS channel_title, s.metrics_json
           FROM channel_snapshots s JOIN channels c ON c.id=s.channel_id AND c.user_id=s.user_id
           WHERE s.user_id=? ORDER BY s.captured_at DESC LIMIT 20""",
        (uid,),
    )
    parsed = []
    for s in snapshots:
        metrics = {}
        try:
            import json
            metrics = json.loads(s["metrics_json"] or "{}")
        except Exception:
            metrics = {}
        parsed.append({"captured_at": s["captured_at"], "channel_title": s["channel_title"], "metrics": metrics})

    recent_uploads = db.query_all(
        """SELECT u.title, u.status, u.created_at, u.uploaded_at, p.title AS project_title
           FROM uploads u LEFT JOIN video_projects p ON p.id=u.video_project_id AND p.user_id=u.user_id
           WHERE u.user_id=? ORDER BY u.created_at DESC LIMIT 8""",
        (uid,),
    )
    recent_projects = db.query_all(
        """SELECT title, status, updated_at FROM video_projects WHERE user_id=? ORDER BY updated_at DESC LIMIT 8""",
        (uid,),
    )

    # Recent upload worker job history (real local records only).
    recent_upload_jobs = db.query_all(
        """SELECT j.action, j.status, j.detail, j.created_at, u.title AS upload_title
           FROM upload_jobs j
           JOIN uploads u ON u.id=j.upload_id AND u.user_id=j.user_id
           WHERE j.user_id=? ORDER BY j.created_at DESC LIMIT 10""",
        (uid,),
    )

    # Recent calendar scheduler executions from audit log.
    recent_schedule_executions = db.query_all(
        """SELECT event, detail, created_at FROM audit_log
           WHERE user_id=? AND event='calendar.schedule_executed'
           ORDER BY created_at DESC LIMIT 10""",
        (uid,),
    )

    # Background loop status (read from app extensions).
    loops = current_app.extensions.get("nova_background_loops")
    background_running = loops is not None and not loops._stop.is_set()

    # Simple real-data series for charts (no fake numbers)
    def series(status_map, keys):
        return [{"label": k, "value": int(status_map.get(k, 0))} for k in keys]

    charts = {
        "projects": series(project_status, ["draft","in_production","awaiting_review","approved","rejected","rendered","uploaded","failed"]),
        "uploads": series(upload_status, ["queued","uploading","uploaded","failed","cancelled"]),
        "schedules": series(schedule_status, ["planned","done","cancelled"]),
    }
    maxes = {k: max([x["value"] for x in v] + [1]) for k, v in charts.items()}

    return render_template("analytics.html", totals=totals, charts=charts, maxes=maxes,
                           snapshots=parsed, recent_uploads=recent_uploads, recent_projects=recent_projects,
                           recent_upload_jobs=recent_upload_jobs,
                           recent_schedule_executions=recent_schedule_executions,
                           background_running=background_running,
                           project_status=project_status, upload_status=upload_status, schedule_status=schedule_status)
