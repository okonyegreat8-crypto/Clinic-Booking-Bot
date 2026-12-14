from datetime import datetime, timedelta

from app import dashboard, slots
from app.config import FMT
from app.reminders import run_due
from tests.conftest import NOW


def appointments(conn):
    return conn.execute("SELECT * FROM appointments ORDER BY id").fetchall()


def book_first_slot(chat, phone, name="Chidi Okafor", service="1", day="1", time="1"):
    chat(phone, "hi")
    chat(phone, "1")
    chat(phone, service)
    chat(phone, day)
    reply = chat(phone, time)
    if "name" in reply.lower():
        reply = chat(phone, name)
    return reply


# ---------- booking ----------

def test_new_patient_books_in_a_few_messages(chat, conn):
    assert "Welcome to Test Clinic" in chat("p1", "hi")
    assert "What would you like to book" in chat("p1", "1")
    assert "Pick a day" in chat("p1", "1")            # service: Check-up
    times = chat("p1", "1")                            # day: first open day
    assert "Pick a time" in times
    assert "What is your name" in chat("p1", "1")     # time: first slot
    done = chat("p1", "Chidi Okafor")
    assert "Booked, Chidi!" in done and "Check-up" in done

    appt = appointments(conn)[0]
    # Today is Monday 10:00; lead time 60 min means 11:00 is the first slot offered.
    assert appt["start_at"] == "2026-12-14 11:00"
    assert appt["status"] == "booked"
    patient = conn.execute("SELECT * FROM patients WHERE phone='p1'").fetchone()
    assert patient["name"] == "Chidi Okafor"


def test_returning_patient_is_not_asked_for_name_again(chat, conn):
    book_first_slot(chat, "p1")
    reply = book_first_slot(chat, "p1")
    assert "Booked, Chidi!" in reply
    assert len(appointments(conn)) == 2


def test_service_can_be_picked_by_name(chat):
    chat("p1", "hi"); chat("p1", "1")
    assert "Pick a day" in chat("p1", "cleaning")


def test_invalid_choice_asks_again(chat):
    chat("p1", "hi"); chat("p1", "1")
    assert "reply with a number" in chat("p1", "banana").lower()


def test_second_patient_cannot_take_a_full_slot(chat, conn):
    book_first_slot(chat, "p1")                         # takes Mon 11:00 (1 chair)
    chat("p2", "hi"); chat("p2", "1"); chat("p2", "1"); chat("p2", "1")
    times = chat("p2", "1")                             # list is built after p1 booked
    assert "11:00 AM" not in times
    assert len([a for a in appointments(conn) if a["start_at"] == "2026-12-14 11:00"]) == 1


def test_slot_taken_between_listing_and_choosing(chat, conn):
    chat("p2", "hi"); chat("p2", "1"); chat("p2", "1"); chat("p2", "1")   # p2 now sees the time list
    book_first_slot(chat, "p1")                                              # p1 grabs 11:00 first
    reply = chat("p2", "1")                                                  # p2 picks "11:00"
    assert "just taken" in reply
    assert len(appointments(conn)) == 1


def test_unknown_text_gets_polite_fallback(chat):
    chat("p1", "hi")
    assert "didn't get that" in chat("p1", "what is the meaning of life")


def test_opening_hours(chat):
    chat("p1", "hi")
    out = chat("p1", "3")
    assert "Mon, Tue, Wed, Thu, Fri, Sat" in out and "09:00 to 17:00" in out


def test_menu_resets_a_half_finished_booking(chat, conn):
    chat("p1", "hi"); chat("p1", "1"); chat("p1", "1")
    assert "Welcome" in chat("p1", "menu")
    assert appointments(conn) == []


def test_stale_session_starts_fresh(chat):
    chat("p1", "hi"); chat("p1", "1")
    later = NOW + timedelta(hours=2)
    assert "didn't get that" not in chat("p1", "1", now=later)   # treated as a new menu, not a service pick


# ---------- confirm / cancel / reschedule ----------

def test_confirm_cancel_flow(chat, conn):
    book_first_slot(chat, "p1")
    assert "confirmed" in chat("p1", "Confirm").lower()
    assert appointments(conn)[0]["status"] == "confirmed"
    assert "cancelled" in chat("p1", "cancel").lower()
    assert appointments(conn)[0]["status"] == "cancelled"
    assert "can't find an upcoming" in chat("p1", "confirm")


def test_button_payload_with_appointment_id(chat, conn):
    book_first_slot(chat, "p1")
    appt_id = appointments(conn)[0]["id"]
    assert "confirmed" in chat("p1", f"CONFIRM:{appt_id}").lower()
    assert "can't find" in chat("p1", "CONFIRM:9999")


def test_cannot_act_on_someone_elses_appointment(chat, conn):
    book_first_slot(chat, "p1")
    appt_id = appointments(conn)[0]["id"]
    chat("p2", "hi")
    assert "can't find" in chat("p2", f"cancel:{appt_id}")
    assert appointments(conn)[0]["status"] == "booked"


def test_cancelled_slot_opens_up_again(chat, conn):
    book_first_slot(chat, "p1")
    chat("p1", "cancel")
    clinic = conn.execute("SELECT * FROM clinics WHERE id=1").fetchone()
    assert datetime(2026, 12, 14, 11, 0) in slots.free_slots(conn, clinic, NOW.date(), NOW)


def test_reschedule_moves_the_appointment_and_resets_confirmation(chat, conn):
    book_first_slot(chat, "p1")
    chat("p1", "confirm")
    assert "new day" in chat("p1", "reschedule").lower()
    chat("p1", "2")                                      # second open day (Tuesday)
    done = chat("p1", "3")                               # third slot that day
    assert "now Tue 15 Dec at 11:00 AM" in done
    appt = appointments(conn)[0]
    assert appt["start_at"] == "2026-12-15 11:00" and appt["status"] == "booked"
    assert len(appointments(conn)) == 1


def test_cancel_during_booking_stops_the_booking(chat, conn):
    chat("p1", "hi"); chat("p1", "1")
    assert "stopped that booking" in chat("p1", "cancel")
    assert appointments(conn) == []


def test_my_appointment_shows_status(chat):
    book_first_slot(chat, "p1")
    out = chat("p1", "menu") and chat("p1", "2")
    assert "Check-up" in out and "waiting for your confirmation" in out


# ---------- reminders ----------

def make_appt(conn, patient_phone="p9", start=None, status="booked", created=None):
    conn.execute("INSERT OR IGNORE INTO patients(phone, name) VALUES (?, 'Ada Obi')", (patient_phone,))
    pid = conn.execute("SELECT id FROM patients WHERE phone=?", (patient_phone,)).fetchone()["id"]
    cur = conn.execute(
        "INSERT INTO appointments(clinic_id, patient_id, service_id, start_at, status, created_at) VALUES (1,?,1,?,?,?)",
        (pid, start.strftime(FMT), status, (created or NOW - timedelta(days=3)).strftime(FMT)),
    )
    return cur.lastrowid


def test_24h_reminder_sent_once_with_template(conn, messenger):
    make_appt(conn, start=NOW + timedelta(hours=20))
    assert run_due(conn, messenger, NOW)["reminder_24h"] == 1
    assert run_due(conn, messenger, NOW + timedelta(minutes=1))["reminder_24h"] == 0
    msg = messenger.sent[0]
    assert msg["template"]["name"] == "appointment_reminder"
    assert msg["template"]["params"] == ["Ada", "Check-up", "Test Clinic", "Tue 15 Dec", "6:00 AM"]
    assert "CONFIRM" in msg["text"]


def test_no_reminder_for_far_future_or_cancelled(conn, messenger):
    make_appt(conn, start=NOW + timedelta(hours=40))
    make_appt(conn, start=NOW + timedelta(hours=10), status="cancelled")
    assert run_due(conn, messenger, NOW) == {"completed": 0, "reminder_24h": 0, "reminder_2h": 0, "followup": 0}
    assert messenger.sent == []


def test_no_reminder_right_after_booking(conn, messenger):
    make_appt(conn, start=NOW + timedelta(hours=20), created=NOW - timedelta(minutes=5))
    assert run_due(conn, messenger, NOW)["reminder_24h"] == 0


def test_two_hour_reminder_only_for_unconfirmed(conn, messenger):
    make_appt(conn, "p8", start=NOW + timedelta(hours=1, minutes=30), status="booked")
    make_appt(conn, "p7", start=NOW + timedelta(hours=1, minutes=30), status="confirmed")
    counts = run_due(conn, messenger, NOW)
    assert counts["reminder_2h"] == 1 and counts["reminder_24h"] == 0
    assert [m["phone"] for m in messenger.sent] == ["p8"]


def test_confirmed_visit_auto_completes_and_gets_follow_up_next_morning(conn, messenger):
    appt = make_appt(conn, start=NOW - timedelta(hours=3), status="confirmed")
    assert run_due(conn, messenger, NOW)["completed"] == 1
    assert conn.execute("SELECT status FROM appointments WHERE id=?", (appt,)).fetchone()["status"] == "completed"
    assert run_due(conn, messenger, NOW)["followup"] == 0                     # same day: too early
    next_morning = (NOW + timedelta(days=1)).replace(hour=10, minute=5)
    assert run_due(conn, messenger, next_morning)["followup"] == 1
    assert run_due(conn, messenger, next_morning + timedelta(minutes=1))["followup"] == 0
    assert messenger.sent[-1]["template"]["name"] == "visit_follow_up"
    assert "Reply BOOK" in messenger.sent[-1]["text"]


def test_stale_old_visits_get_no_follow_up(conn, messenger):
    make_appt(conn, start=NOW - timedelta(days=10), status="completed")
    assert run_due(conn, messenger, NOW)["followup"] == 0


def test_patient_can_reply_book_after_follow_up(chat):
    assert "What would you like to book" in chat("p1", "BOOK")


# ---------- dashboard numbers ----------

def test_dashboard_snapshot(conn, messenger):
    make_appt(conn, "p1", start=NOW.replace(hour=11), status="confirmed")
    make_appt(conn, "p2", start=NOW + timedelta(days=2), status="booked")
    make_appt(conn, "p3", start=NOW - timedelta(days=3), status="completed")
    make_appt(conn, "p4", start=NOW - timedelta(days=4), status="no_show")
    snap = dashboard.snapshot(conn, 1, NOW)
    assert [a["status"] for a in snap["today"]] == ["confirmed"]
    assert len(snap["upcoming"]) == 1
    assert snap["no_show_rate_30d"] == 50
    assert snap["week"]["confirmed"] == 1
