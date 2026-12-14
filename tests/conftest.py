import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db  # noqa: E402
from app.messenger import Messenger  # noqa: E402

# A fixed "now": Monday 14 December 2026, 10:00 (clinic open Mon to Sat, 09:00 to 17:00).
NOW = datetime(2026, 12, 14, 10, 0)


class Recorder(Messenger):
    """Remembers what would have been sent, including the WhatsApp template used."""

    def __init__(self):
        self.sent = []

    def _deliver(self, clinic, phone, text, template):
        self.sent.append({"phone": phone, "text": text, "template": template})


@pytest.fixture
def conn(tmp_path):
    c = db.connect(str(tmp_path / "test.db"))
    c.execute(
        "INSERT INTO clinics(id, name, phone, address, open_time, close_time, slot_minutes, chairs, open_days) "
        "VALUES (1, 'Test Clinic', '0800 111', '1 Test Rd', '09:00', '17:00', 60, 1, '0,1,2,3,4,5')"
    )
    c.execute("INSERT INTO services(id, clinic_id, name) VALUES (1, 1, 'Check-up'), (2, 1, 'Cleaning')")
    yield c
    c.close()


@pytest.fixture
def messenger():
    return Recorder()


@pytest.fixture
def chat(conn, messenger):
    """chat(phone, text, now=NOW) -> the bot's replies, joined into one string."""
    from app.bot import handle_message

    def say(phone, text, now=NOW):
        return "\n".join(handle_message(conn, messenger, 1, phone, text, now))

    return say
