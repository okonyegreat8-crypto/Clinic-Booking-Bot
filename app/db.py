"""SQLite storage. Swap for Supabase/Postgres later: the tables map one to one."""
import sqlite3

from .config import FMT, env, now_local

SCHEMA = """
CREATE TABLE IF NOT EXISTS clinics (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  phone TEXT,
  address TEXT,
  open_time TEXT NOT NULL DEFAULT '09:00',
  close_time TEXT NOT NULL DEFAULT '17:00',
  slot_minutes INTEGER NOT NULL DEFAULT 60,
  chairs INTEGER NOT NULL DEFAULT 1,
  open_days TEXT NOT NULL DEFAULT '0,1,2,3,4,5',   -- Monday=0
  wa_phone_number_id TEXT                          -- which WhatsApp number belongs to this clinic
);
CREATE TABLE IF NOT EXISTS services (
  id INTEGER PRIMARY KEY,
  clinic_id INTEGER NOT NULL REFERENCES clinics(id),
  name TEXT NOT NULL,
  price_ngn INTEGER
);
CREATE TABLE IF NOT EXISTS patients (
  id INTEGER PRIMARY KEY,
  phone TEXT NOT NULL UNIQUE,
  name TEXT
);
CREATE TABLE IF NOT EXISTS appointments (
  id INTEGER PRIMARY KEY,
  clinic_id INTEGER NOT NULL REFERENCES clinics(id),
  patient_id INTEGER NOT NULL REFERENCES patients(id),
  service_id INTEGER NOT NULL REFERENCES services(id),
  start_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'booked',   -- booked | confirmed | cancelled | completed | no_show
  reminder_24_sent INTEGER NOT NULL DEFAULT 0,
  reminder_2_sent INTEGER NOT NULL DEFAULT 0,
  followup_sent INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_appt_start ON appointments(clinic_id, start_at);
CREATE TABLE IF NOT EXISTS sessions (
  clinic_id INTEGER NOT NULL,
  phone TEXT NOT NULL,
  state TEXT NOT NULL,
  data TEXT NOT NULL DEFAULT '{}',
  updated_at TEXT NOT NULL,
  PRIMARY KEY (clinic_id, phone)
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY,
  clinic_id INTEGER,
  phone TEXT NOT NULL,
  direction TEXT NOT NULL,                 -- in | out
  body TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_phone ON messages(phone, id);
CREATE TABLE IF NOT EXISTS processed (      -- WhatsApp redelivers webhooks; remember what we handled
  msg_id TEXT PRIMARY KEY
);
"""


def connect(path: str | None = None) -> sqlite3.Connection:
    path = path or env("DATABASE_PATH", "clinic.db")
    # isolation_level=None = autocommit; bookings use explicit BEGIN IMMEDIATE / COMMIT.
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    return conn


def log_message(conn, clinic_id, phone, direction, body, now=None):
    now = now or now_local()
    conn.execute(
        "INSERT INTO messages(clinic_id, phone, direction, body, created_at) VALUES (?,?,?,?,?)",
        (clinic_id, phone, direction, body, now.strftime(FMT)),
    )
