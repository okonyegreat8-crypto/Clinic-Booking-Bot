"""Numbers for the owner dashboard."""
from datetime import datetime, timedelta

from .config import FMT

STATUSES = ("booked", "confirmed", "cancelled", "completed", "no_show")


def _rows(conn, clinic_id, lo: datetime, hi: datetime):
    rows = conn.execute(
        """SELECT a.id, a.start_at, a.status, p.name AS patient, p.phone, s.name AS service
           FROM appointments a JOIN patients p ON p.id=a.patient_id JOIN services s ON s.id=a.service_id
           WHERE a.clinic_id=? AND a.start_at>=? AND a.start_at<? ORDER BY a.start_at""",
        (clinic_id, lo.strftime(FMT), hi.strftime(FMT)),
    ).fetchall()
    return [dict(r) for r in rows]


def snapshot(conn, clinic_id: int, now: datetime) -> dict:
    clinic = conn.execute("SELECT * FROM clinics WHERE id=?", (clinic_id,)).fetchone()
    midnight = now.replace(hour=0, minute=0)
    tomorrow = midnight + timedelta(days=1)
    week_start = midnight - timedelta(days=now.weekday())
    week_end = week_start + timedelta(days=7)

    week = {s: 0 for s in STATUSES}
    for r in conn.execute(
        "SELECT status, COUNT(*) AS n FROM appointments WHERE clinic_id=? AND start_at>=? AND start_at<? GROUP BY status",
        (clinic_id, week_start.strftime(FMT), week_end.strftime(FMT)),
    ):
        week[r["status"]] = r["n"]

    sent = conn.execute(
        "SELECT COALESCE(SUM(reminder_24_sent + reminder_2_sent), 0) AS n FROM appointments "
        "WHERE clinic_id=? AND start_at>=? AND start_at<?",
        (clinic_id, week_start.strftime(FMT), week_end.strftime(FMT)),
    ).fetchone()["n"]

    past = conn.execute(
        "SELECT status, COUNT(*) AS n FROM appointments WHERE clinic_id=? AND start_at>=? AND start_at<? "
        "AND status IN ('completed','no_show') GROUP BY status",
        (clinic_id, (midnight - timedelta(days=30)).strftime(FMT), now.strftime(FMT)),
    ).fetchall()
    counts = {r["status"]: r["n"] for r in past}
    attended_or_missed = counts.get("completed", 0) + counts.get("no_show", 0)
    no_show_rate = round(100 * counts.get("no_show", 0) / attended_or_missed) if attended_or_missed else None

    return {
        "clinic": clinic["name"],
        "now": now.strftime(FMT),
        "today": _rows(conn, clinic_id, midnight, tomorrow),
        "upcoming": _rows(conn, clinic_id, tomorrow, tomorrow + timedelta(days=7)),
        "week": week,
        "reminders_sent_week": sent,
        "no_show_rate_30d": no_show_rate,
    }
