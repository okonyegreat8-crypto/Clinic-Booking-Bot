"""Scheduled job: reminders and follow-ups. Safe to run every minute; each message goes out once.

- 24h reminder  : active appointment starting within 24 hours
- 2h reminder   : only if the patient still hasn't confirmed
- follow-up     : the day after a completed visit, from 10:00, "book your next visit"
- auto-complete : a confirmed appointment whose time has passed becomes 'completed'
                  (the clinic can change it to 'no_show' on the dashboard)

WhatsApp only allows a business to start a conversation with an approved template, so each
message carries a `template` (name + parameters) that WhatsAppMessenger uses. Other messengers
just show the plain text.
"""
from datetime import timedelta

from .bot import first_name, fmt_day, fmt_time, parse
from .config import FMT

REMINDER_TEMPLATE = "appointment_reminder"   # utility: params = name, service, clinic, day, time
FOLLOWUP_TEMPLATE = "visit_follow_up"        # marketing: params = name, clinic
MIN_AGE_FOR_24H = timedelta(hours=3)         # don't "remind" someone right after they booked
FOLLOWUP_MAX_AGE = timedelta(days=3)         # never send stale follow-ups


def reminder_message(clinic, patient, service: str, start):
    name = first_name(patient)
    text = (
        f"Hello {name}, this is a reminder of your {service} appointment at {clinic['name']} "
        f"on {fmt_day(start)} at {fmt_time(start)}. Please confirm or let us know if you need to change it.\n"
        "Reply CONFIRM, RESCHEDULE or CANCEL."
    )
    template = {"name": REMINDER_TEMPLATE, "params": [name, service, clinic["name"], fmt_day(start), fmt_time(start)]}
    return text, template


def followup_message(clinic, patient):
    name = first_name(patient)
    text = f"Hello {name}, thank you for visiting {clinic['name']}. Reply BOOK when you're ready to schedule your next visit."
    return text, {"name": FOLLOWUP_TEMPLATE, "params": [name, clinic["name"]]}


def run_due(conn, messenger, now) -> dict:
    counts = {"completed": 0, "reminder_24h": 0, "reminder_2h": 0, "followup": 0}
    now_s = now.strftime(FMT)

    # 1. Auto-complete confirmed appointments that are over.
    for a in conn.execute(
        "SELECT a.id, a.start_at, c.slot_minutes FROM appointments a JOIN clinics c ON c.id=a.clinic_id "
        "WHERE a.status='confirmed' AND a.start_at < ?", (now_s,)
    ).fetchall():
        if parse(a["start_at"]) + timedelta(minutes=a["slot_minutes"]) <= now:
            conn.execute("UPDATE appointments SET status='completed' WHERE id=?", (a["id"],))
            counts["completed"] += 1

    # 2. Reminders for upcoming appointments.
    horizon = (now + timedelta(hours=24)).strftime(FMT)
    upcoming = conn.execute(
        """SELECT a.*, s.name AS service FROM appointments a JOIN services s ON s.id=a.service_id
           WHERE a.status IN ('booked','confirmed') AND a.start_at > ? AND a.start_at <= ?""",
        (now_s, horizon),
    ).fetchall()
    for a in upcoming:
        start, created = parse(a["start_at"]), parse(a["created_at"])
        clinic = conn.execute("SELECT * FROM clinics WHERE id=?", (a["clinic_id"],)).fetchone()
        patient = conn.execute("SELECT * FROM patients WHERE id=?", (a["patient_id"],)).fetchone()

        if start - now <= timedelta(hours=2):
            # Close to the visit: only nudge people who never confirmed, and not if the 24h
            # reminder already went out in the last 2 hours or they just booked.
            if (a["status"] == "booked" and not a["reminder_2_sent"] and now - created >= timedelta(hours=1)):
                text, tpl = reminder_message(clinic, patient, a["service"], start)
                messenger.send(conn, clinic, patient["phone"], text, template=tpl, now=now)
                conn.execute("UPDATE appointments SET reminder_2_sent=1, reminder_24_sent=1 WHERE id=?", (a["id"],))
                counts["reminder_2h"] += 1
        elif not a["reminder_24_sent"] and now - created >= MIN_AGE_FOR_24H:
            text, tpl = reminder_message(clinic, patient, a["service"], start)
            messenger.send(conn, clinic, patient["phone"], text, template=tpl, now=now)
            conn.execute("UPDATE appointments SET reminder_24_sent=1 WHERE id=?", (a["id"],))
            counts["reminder_24h"] += 1

    # 3. Follow-ups the day after a completed visit.
    for a in conn.execute(
        "SELECT * FROM appointments WHERE status='completed' AND followup_sent=0 AND start_at >= ?",
        ((now - FOLLOWUP_MAX_AGE).strftime(FMT),),
    ).fetchall():
        start = parse(a["start_at"])
        due = (start + timedelta(days=1)).replace(hour=10, minute=0)
        if now >= due:
            clinic = conn.execute("SELECT * FROM clinics WHERE id=?", (a["clinic_id"],)).fetchone()
            patient = conn.execute("SELECT * FROM patients WHERE id=?", (a["patient_id"],)).fetchone()
            text, tpl = followup_message(clinic, patient)
            messenger.send(conn, clinic, patient["phone"], text, template=tpl, now=now)
            conn.execute("UPDATE appointments SET followup_sent=1 WHERE id=?", (a["id"],))
            counts["followup"] += 1

    return counts
