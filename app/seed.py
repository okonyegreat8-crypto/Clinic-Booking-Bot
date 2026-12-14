"""Demo data: one clinic, 4 services, 15 fake patients, ~3 weeks of appointments.

Fake patients use phones like "demo-01" so no real WhatsApp number can ever be messaged.
Run:  python -m app.seed          (adds data only if the database is empty)
      python -m app.seed --reset  (wipes clinic.db first)
"""
import os
import random
import sys
from datetime import timedelta

from . import db, slots
from .config import FMT, env, load_env, now_local

NAMES = [
    "Chidi Okafor", "Amaka Eze", "Tunde Bakare", "Ngozi Nwosu", "Emeka Obi",
    "Ifeoma Uche", "Segun Adeyemi", "Blessing Peterson", "Ibrahim Musa", "Joy Amadi",
    "Kelechi Dike", "Funke Balogun", "Obinna Eke", "Tamuno Briggs", "Sandra Wokoma",
]
SERVICES = [("Dental check-up", 10000), ("Teeth cleaning", 15000), ("X-ray", 12000), ("Tooth extraction", 25000)]


def seed(conn, now=None, force=False) -> bool:
    if conn.execute("SELECT COUNT(*) AS n FROM clinics").fetchone()["n"] and not force:
        return False
    now = now or now_local()
    rng = random.Random(42)

    cur = conn.execute(
        "INSERT INTO clinics(name, phone, address, open_time, close_time, slot_minutes, chairs, open_days) "
        "VALUES (?,?,?,?,?,?,?,?)",
        ("Bright Smile Dental", "0800 000 0000", "12 Demo Road, GRA Phase 2, Port Harcourt",
         "09:00", "17:00", 60, 2, "0,1,2,3,4,5"),
    )
    clinic_id = cur.lastrowid
    clinic = conn.execute("SELECT * FROM clinics WHERE id=?", (clinic_id,)).fetchone()
    service_ids = [
        conn.execute("INSERT INTO services(clinic_id, name, price_ngn) VALUES (?,?,?)", (clinic_id, n, p)).lastrowid
        for n, p in SERVICES
    ]
    patient_ids = [
        conn.execute("INSERT INTO patients(phone, name) VALUES (?,?)", (f"demo-{i:02d}", n)).lastrowid
        for i, n in enumerate(NAMES, 1)
    ]

    def make(start, status, past):
        created = (start - timedelta(days=3)).strftime(FMT)
        flags = 1 if past else 0
        conn.execute(
            "INSERT INTO appointments(clinic_id, patient_id, service_id, start_at, status, "
            "reminder_24_sent, reminder_2_sent, followup_sent, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (clinic_id, rng.choice(patient_ids), rng.choice(service_ids), start.strftime(FMT),
             status, flags, 0, flags, created),
        )

    # Past two weeks: mostly completed, 5 no-shows, 3 cancellations.
    past_slots = []
    for back in range(14, 0, -1):
        day = (now - timedelta(days=back)).date()
        daily = slots.day_slots(clinic, day)
        past_slots += rng.sample(daily, k=min(len(daily), rng.randint(2, 4)))
    chosen = rng.sample(range(len(past_slots)), 8)  # exactly 5 no-shows and 3 cancellations
    kinds = ["completed"] * len(past_slots)
    for n, i in enumerate(chosen):
        kinds[i] = "no_show" if n < 5 else "cancelled"
    for start, status in zip(past_slots, kinds):
        make(start, status, past=True)

    # Today and the next two weeks: a mix of confirmed and waiting-for-confirmation.
    for ahead in range(0, 14):
        day = (now + timedelta(days=ahead)).date()
        earliest = now + timedelta(minutes=slots.LEAD_MINUTES)
        daily = [t for t in slots.day_slots(clinic, day) if t >= earliest]
        for start in rng.sample(daily, k=min(len(daily), rng.randint(1, 3))):
            make(start, rng.choice(["confirmed", "confirmed", "booked"]), past=False)
    return True


def ensure_demo_data() -> bool:
    conn = db.connect()
    try:
        return seed(conn)
    finally:
        conn.close()


if __name__ == "__main__":
    load_env()
    if "--reset" in sys.argv:
        path = env("DATABASE_PATH", "clinic.db")
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(path + suffix):
                os.remove(path + suffix)
    print("Seeded demo data." if ensure_demo_data() else "Database already has data; use --reset to start over.")
