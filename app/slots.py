"""Which times are free, and safe booking / moving of appointments."""
from datetime import date, datetime, timedelta

from .config import FMT

ACTIVE = ("booked", "confirmed")
LEAD_MINUTES = 60  # don't offer a slot that starts in less than an hour


def _hm(value: str) -> tuple[int, int]:
    h, m = value.split(":")
    return int(h), int(m)


def day_slots(clinic, day: date) -> list[datetime]:
    """Every slot the clinic could offer on `day`, ignoring bookings."""
    open_days = {int(x) for x in clinic["open_days"].split(",") if x.strip() != ""}
    if day.weekday() not in open_days:
        return []
    oh, om = _hm(clinic["open_time"])
    ch, cm = _hm(clinic["close_time"])
    t = datetime(day.year, day.month, day.day, oh, om)
    end = datetime(day.year, day.month, day.day, ch, cm)
    step = timedelta(minutes=clinic["slot_minutes"])
    out = []
    while t + step <= end:
        out.append(t)
        t += step
    return out


def free_slots(conn, clinic, day: date, now: datetime, exclude_id: int | None = None) -> list[datetime]:
    rows = conn.execute(
        """SELECT start_at, COUNT(*) AS n FROM appointments
           WHERE clinic_id=? AND substr(start_at,1,10)=? AND status IN ('booked','confirmed') AND id != ?
           GROUP BY start_at""",
        (clinic["id"], day.isoformat(), exclude_id if exclude_id is not None else -1),
    ).fetchall()
    taken = {r["start_at"]: r["n"] for r in rows}
    earliest = now + timedelta(minutes=LEAD_MINUTES)
    return [
        t for t in day_slots(clinic, day)
        if t >= earliest and taken.get(t.strftime(FMT), 0) < clinic["chairs"]
    ]


def open_days(conn, clinic, now: datetime, count: int = 5, horizon: int = 21) -> list[tuple[date, int]]:
    out = []
    for i in range(horizon):
        day = now.date() + timedelta(days=i)
        n = len(free_slots(conn, clinic, day, now))
        if n:
            out.append((day, n))
        if len(out) == count:
            break
    return out


def book(conn, clinic, patient_id: int, service_id: int, start: datetime, now: datetime) -> int | None:
    """Create an appointment, or return None if the slot was taken in the meantime."""
    conn.execute("BEGIN IMMEDIATE")  # takes the write lock so two people can't grab the same slot
    try:
        if start not in free_slots(conn, clinic, start.date(), now):
            conn.execute("ROLLBACK")
            return None
        cur = conn.execute(
            "INSERT INTO appointments(clinic_id, patient_id, service_id, start_at, status, created_at) "
            "VALUES (?,?,?,?, 'booked', ?)",
            (clinic["id"], patient_id, service_id, start.strftime(FMT), now.strftime(FMT)),
        )
        conn.execute("COMMIT")
        return cur.lastrowid
    except Exception:
        conn.execute("ROLLBACK")
        raise


def move(conn, clinic, appt_id: int, start: datetime, now: datetime) -> bool:
    """Reschedule an appointment. Reminders start over and it needs confirming again."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        if start not in free_slots(conn, clinic, start.date(), now, exclude_id=appt_id):
            conn.execute("ROLLBACK")
            return False
        conn.execute(
            "UPDATE appointments SET start_at=?, status='booked', reminder_24_sent=0, reminder_2_sent=0 "
            "WHERE id=?",
            (start.strftime(FMT), appt_id),
        )
        conn.execute("COMMIT")
        return True
    except Exception:
        conn.execute("ROLLBACK")
        raise
