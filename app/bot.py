"""Conversation logic for the booking bot.

Pure Python, no WhatsApp code in here: it takes text in and returns text out, so the same
logic runs in the terminal simulator, the web chat demo and the real WhatsApp webhook.

States: MENU -> BOOK_SERVICE -> BOOK_DAY -> BOOK_TIME -> (ASK_NAME for new patients) -> MENU
Rescheduling re-uses BOOK_DAY / BOOK_TIME with `resched_id` in the session data.
"""
import json
from datetime import date, datetime, timedelta

from . import slots
from .config import FMT
from .db import log_message

DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
GREETINGS = {"menu", "hi", "hello", "hey", "start", "0", "help"}
SESSION_TIMEOUT = timedelta(minutes=30)


# ---------- formatting helpers (also used by reminders.py) ----------

def fmt_day(d) -> str:
    return f"{d:%a} {d.day} {d:%b}"


def fmt_time(t: datetime) -> str:
    return t.strftime("%I:%M %p").lstrip("0")


def fmt_when(t: datetime) -> str:
    return f"{fmt_day(t)} at {fmt_time(t)}"


def parse(value: str) -> datetime:
    return datetime.strptime(value, FMT)


def first_name(patient) -> str:
    if patient and patient["name"]:
        return patient["name"].split()[0]
    return "there"


def _numbered(items) -> str:
    return "\n".join(f"{i}. {item}" for i, item in enumerate(items, 1))


def _pick(text: str, count: int, names=None):
    t = text.strip().lower()
    if t.isdigit() and 1 <= int(t) <= count:
        return int(t) - 1
    if names and t:
        for i, name in enumerate(names):
            n = name.lower()
            if t == n or (len(t) >= 3 and n.startswith(t)):
                return i
    return None


# ---------- session storage ----------

def _load(conn, clinic_id, phone, now):
    row = conn.execute(
        "SELECT state, data, updated_at FROM sessions WHERE clinic_id=? AND phone=?", (clinic_id, phone)
    ).fetchone()
    if not row:
        return "MENU", {}, False
    if now - parse(row["updated_at"]) > SESSION_TIMEOUT:
        return "MENU", {}, True  # abandoned half-finished flow: start fresh
    return row["state"], json.loads(row["data"]), True


def _save(conn, clinic_id, phone, state, data, now):
    conn.execute(
        """INSERT INTO sessions(clinic_id, phone, state, data, updated_at) VALUES (?,?,?,?,?)
           ON CONFLICT(clinic_id, phone) DO UPDATE SET
             state=excluded.state, data=excluded.data, updated_at=excluded.updated_at""",
        (clinic_id, phone, state, json.dumps(data), now.strftime(FMT)),
    )


# ---------- entry point ----------

def handle_message(conn, messenger, clinic_id: int, phone: str, text: str, now: datetime) -> list[str]:
    """Process one incoming message, send the replies, and return them."""
    clinic = conn.execute("SELECT * FROM clinics WHERE id=?", (clinic_id,)).fetchone()
    if clinic is None:
        raise ValueError(f"Unknown clinic {clinic_id}")
    text = (text or "").strip()
    log_message(conn, clinic_id, phone, "in", text, now)
    replies = _route(conn, clinic, phone, text, now)
    for reply in replies:
        messenger.send(conn, clinic, phone, reply, now=now)
    return replies


def _route(conn, clinic, phone, text, now) -> list[str]:
    cid = clinic["id"]
    low = text.lower()
    state, data, existed = _load(conn, cid, phone, now)
    patient = conn.execute("SELECT * FROM patients WHERE phone=?", (phone,)).fetchone()

    # A new patient has just been asked for their name: whatever they type is the name.
    if state == "ASK_NAME" and low not in ("menu", "cancel", "0"):
        return _got_name(conn, clinic, phone, text, data, now)

    action, appt_id = _parse_action(low)
    if action == "cancel" and appt_id is None and state.startswith("BOOK_"):
        _save(conn, cid, phone, "MENU", {}, now)
        return ["Okay, I've stopped that booking. Reply BOOK to start again or MENU for options."]
    if action:
        return _act(conn, clinic, phone, patient, action, appt_id, now)

    if low == "book":
        return _start_booking(conn, clinic, phone, now)
    if low in GREETINGS or not existed:
        return _menu(conn, clinic, phone, patient, now)

    if state == "MENU":
        if low == "1":
            return _start_booking(conn, clinic, phone, now)
        if low == "2":
            return _my_appointment(conn, clinic, phone, patient, now)
        if low == "3":
            return [_hours_text(clinic)]
    elif state == "BOOK_SERVICE":
        return _got_service(conn, clinic, phone, text, data, now)
    elif state == "BOOK_DAY":
        return _got_day(conn, clinic, phone, text, data, now)
    elif state == "BOOK_TIME":
        return _got_time(conn, clinic, phone, patient, text, data, now)

    return [f"Sorry, I didn't get that. Reply MENU to start again, or call us on {clinic['phone'] or 'the clinic'}."]


# ---------- menu and info ----------

def _menu(conn, clinic, phone, patient, now):
    _save(conn, clinic["id"], phone, "MENU", {}, now)
    name = f", {first_name(patient)}" if patient and patient["name"] else ""
    return [
        f"Welcome to {clinic['name']}{name}! Reply with a number:\n"
        "1. Book an appointment\n"
        "2. My appointment (confirm, reschedule or cancel)\n"
        "3. Opening hours and location\n\n"
        "You can reply MENU at any time to start again."
    ]


def _hours_text(clinic) -> str:
    days = [int(x) for x in clinic["open_days"].split(",") if x.strip() != ""]
    names = ", ".join(DAY_NAMES[d] for d in days)
    lines = [clinic["name"]]
    if clinic["address"]:
        lines.append(clinic["address"])
    lines.append(f"Open {names}, {clinic['open_time']} to {clinic['close_time']}")
    if clinic["phone"]:
        lines.append(f"Call: {clinic['phone']}")
    lines.append("\nReply BOOK to make an appointment.")
    return "\n".join(lines)


# ---------- booking flow ----------

def _start_booking(conn, clinic, phone, now):
    services = conn.execute("SELECT id, name FROM services WHERE clinic_id=? ORDER BY id", (clinic["id"],)).fetchall()
    if not services:
        return [f"Booking isn't set up yet. Please call us on {clinic['phone'] or 'the clinic'}."]
    data = {"services": [s["id"] for s in services]}
    _save(conn, clinic["id"], phone, "BOOK_SERVICE", data, now)
    return ["What would you like to book?\n" + _numbered([s["name"] for s in services])]


def _got_service(conn, clinic, phone, text, data, now):
    ids = data.get("services", [])
    names = [conn.execute("SELECT name FROM services WHERE id=?", (i,)).fetchone()["name"] for i in ids]
    idx = _pick(text, len(ids), names)
    if idx is None:
        return ["Please reply with a number from the list, or MENU to start again."]
    data["service_id"] = ids[idx]
    return _days_reply(conn, clinic, phone, data, now, "Pick a day:")


def _days_reply(conn, clinic, phone, data, now, header):
    days = slots.open_days(conn, clinic, now)
    if not days:
        _save(conn, clinic["id"], phone, "MENU", {}, now)
        return [f"Sorry, we have no open slots in the next three weeks. Please call us on {clinic['phone'] or 'the clinic'}."]
    data["days"] = [d.isoformat() for d, _ in days]
    _save(conn, clinic["id"], phone, "BOOK_DAY", data, now)
    lines = [f"{fmt_day(d)} ({n} slot{'s' if n != 1 else ''} open)" for d, n in days]
    return [f"{header}\n" + _numbered(lines)]


def _got_day(conn, clinic, phone, text, data, now):
    days = data.get("days", [])
    idx = _pick(text, len(days))
    if idx is None:
        return ["Please reply with a number from the list, or MENU to start again."]
    data["day"] = days[idx]
    return _times_reply(conn, clinic, phone, data, now, "")


def _times_reply(conn, clinic, phone, data, now, prefix):
    day = date.fromisoformat(data["day"])
    free = slots.free_slots(conn, clinic, day, now, exclude_id=data.get("resched_id"))[:10]
    if not free:
        return _days_reply(conn, clinic, phone, data, now, f"{prefix}That day just filled up. Pick another day:".strip())
    data["times"] = [t.strftime(FMT) for t in free]
    _save(conn, clinic["id"], phone, "BOOK_TIME", data, now)
    return [f"{prefix}Pick a time on {fmt_day(day)}:\n".lstrip() + _numbered([fmt_time(t) for t in free])]


def _got_time(conn, clinic, phone, patient, text, data, now):
    times = data.get("times", [])
    idx = _pick(text, len(times))
    if idx is None:
        return ["Please reply with a number from the list, or MENU to start again."]
    start = parse(times[idx])

    if data.get("resched_id"):
        appt = conn.execute(
            "SELECT a.id, s.name AS service FROM appointments a JOIN services s ON s.id=a.service_id WHERE a.id=?",
            (data["resched_id"],),
        ).fetchone()
        if not slots.move(conn, clinic, data["resched_id"], start, now):
            return _times_reply(conn, clinic, phone, data, now, "Sorry, that time was just taken. ")
        _save(conn, clinic["id"], phone, "MENU", {}, now)
        return [
            f"Done! Your {appt['service']} appointment is now {fmt_when(start)}. "
            "We'll remind you before the visit.\nReply CANCEL if you can't make it."
        ]

    if start not in slots.free_slots(conn, clinic, start.date(), now):
        return _times_reply(conn, clinic, phone, data, now, "Sorry, that time was just taken. ")

    if patient is None or not patient["name"]:
        data["start"] = start.strftime(FMT)
        _save(conn, clinic["id"], phone, "ASK_NAME", data, now)
        return ["Almost done. What is your name?"]
    return _finish_booking(conn, clinic, phone, patient["id"], patient["name"], data, start, now)


def _got_name(conn, clinic, phone, text, data, now):
    name = " ".join(text.split())[:60]
    if len(name) < 2:
        return ["Please type your name so we can book you in."]
    conn.execute(
        "INSERT INTO patients(phone, name) VALUES (?,?) ON CONFLICT(phone) DO UPDATE SET name=excluded.name",
        (phone, name),
    )
    patient = conn.execute("SELECT * FROM patients WHERE phone=?", (phone,)).fetchone()
    return _finish_booking(conn, clinic, phone, patient["id"], name, data, parse(data["start"]), now)


def _finish_booking(conn, clinic, phone, patient_id, name, data, start, now):
    appt_id = slots.book(conn, clinic, patient_id, data["service_id"], start, now)
    if appt_id is None:
        return _times_reply(conn, clinic, phone, data, now, "Sorry, that time was just taken. ")
    service = conn.execute("SELECT name FROM services WHERE id=?", (data["service_id"],)).fetchone()["name"]
    _save(conn, clinic["id"], phone, "MENU", {}, now)
    return [
        f"Booked, {name.split()[0]}! {service} at {clinic['name']} on {fmt_when(start)}.\n"
        "We'll remind you before the visit. Reply CANCEL to cancel or RESCHEDULE to change it."
    ]


# ---------- confirm / cancel / reschedule ----------

def _parse_action(low: str):
    word, _, rest = low.partition(":")
    if word in ("confirm", "cancel", "reschedule") and (rest == "" or rest.isdigit()):
        return word, (int(rest) if rest else None)
    return None, None


def _next_appointment(conn, clinic_id, patient, appt_id, now):
    if patient is None:
        return None
    if appt_id is not None:
        return conn.execute(
            """SELECT a.*, s.name AS service FROM appointments a JOIN services s ON s.id=a.service_id
               WHERE a.id=? AND a.patient_id=? AND a.clinic_id=? AND a.status IN ('booked','confirmed')""",
            (appt_id, patient["id"], clinic_id),
        ).fetchone()
    return conn.execute(
        """SELECT a.*, s.name AS service FROM appointments a JOIN services s ON s.id=a.service_id
           WHERE a.patient_id=? AND a.clinic_id=? AND a.status IN ('booked','confirmed') AND a.start_at>=?
           ORDER BY a.start_at LIMIT 1""",
        (patient["id"], clinic_id, now.strftime(FMT)),
    ).fetchone()


def _my_appointment(conn, clinic, phone, patient, now):
    appt = _next_appointment(conn, clinic["id"], patient, None, now)
    if not appt:
        return ["You have no upcoming appointments. Reply BOOK to make one."]
    status = "confirmed" if appt["status"] == "confirmed" else "waiting for your confirmation"
    return [
        f"Your next appointment: {appt['service']} on {fmt_when(parse(appt['start_at']))} ({status}).\n"
        "Reply CONFIRM, RESCHEDULE or CANCEL."
    ]


def _act(conn, clinic, phone, patient, action, appt_id, now):
    appt = _next_appointment(conn, clinic["id"], patient, appt_id, now)
    if not appt:
        return ["I can't find an upcoming appointment for you. Reply BOOK to make one."]
    start = parse(appt["start_at"])
    if action == "confirm":
        conn.execute("UPDATE appointments SET status='confirmed' WHERE id=?", (appt["id"],))
        return [f"Thank you, {first_name(patient)}. Your {appt['service']} appointment on {fmt_when(start)} is confirmed. See you at {clinic['name']}!"]
    if action == "cancel":
        conn.execute("UPDATE appointments SET status='cancelled' WHERE id=?", (appt["id"],))
        _save(conn, clinic["id"], phone, "MENU", {}, now)
        return [f"Your {appt['service']} appointment on {fmt_when(start)} has been cancelled. Reply BOOK whenever you want a new time."]
    # reschedule
    data = {"resched_id": appt["id"], "service_id": appt["service_id"]}
    return _days_reply(conn, clinic, phone, data, now, "Sure. Pick a new day:")
