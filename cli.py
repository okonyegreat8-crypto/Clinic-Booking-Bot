"""Chat with the bot in your terminal. No WhatsApp or Meta account needed.

    python cli.py                      # chat as a demo patient
    python cli.py --phone sim-2000     # chat as a different patient

Special commands:  :tick 24   pretend 24 hours passed and run reminders
                   :quit
"""
import argparse
import sys
from datetime import timedelta

from app import db
from app.bot import handle_message
from app.config import load_env, now_local
from app.messenger import ConsoleMessenger
from app.reminders import run_due
from app.seed import seed


def main():
    load_env()
    parser = argparse.ArgumentParser()
    parser.add_argument("--phone", default="sim-1001")
    parser.add_argument("--clinic", type=int, default=1)
    args = parser.parse_args()

    conn = db.connect()
    if seed(conn):
        print("(loaded demo clinic data)")
    messenger = ConsoleMessenger()
    print("Type a message as the patient. Try: hi   |   :tick 24   |   :quit")
    while True:
        try:
            text = input("\n\033[36myou>\033[0m ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if text in (":quit", ":q"):
            break
        if text.startswith(":tick"):
            hours = float(text.split()[1]) if len(text.split()) > 1 else 0.0
            counts = run_due(conn, messenger, now_local() + timedelta(hours=hours))
            print(f"  reminder job ran (+{hours}h): {counts}")
            continue
        if text:
            handle_message(conn, messenger, args.clinic, args.phone, text, now_local())


if __name__ == "__main__":
    sys.exit(main())
