# Clinic booking bot

WhatsApp booking, automatic reminders, follow-ups and an owner dashboard for private clinics.
Built so you can develop and demo **without a Meta account**: the same bot logic runs in your
terminal, in a web chat that looks like WhatsApp, and (once Meta unblocks you) on real WhatsApp.

## Run it (5 minutes)

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                    # Windows: copy .env.example .env
uvicorn app.main:app --reload
```

Then open:

| URL | What it is |
| --- | --- |
| http://localhost:8000/chat | The patient's side. Looks like WhatsApp. Book, confirm, reschedule, cancel. |
| http://localhost:8000/?key=change-me | The clinic owner's dashboard (key is `DASHBOARD_KEY` in `.env`). |

Demo tip: in the chat, click **fast-forward 1 day and send reminders** after booking to show the
reminder arriving. Then tap **Confirm** and watch the dashboard update.

Prefer the terminal? `python cli.py` (type `:tick 24` to simulate reminders, `:quit` to leave).

Tests: `python -m pytest` (36 tests: booking, double-booking, cancel, reschedule, reminders, webhook, dashboard).

## What it does

- **Booking** on WhatsApp: service, day, time, name (first time only). Under a minute.
- **Reminders**: 24 hours before; a second nudge 2 hours before to anyone who hasn't confirmed.
- **Confirm / Reschedule / Cancel** by reply or button. Cancelled slots open up again automatically.
- **Follow-up** the morning after a visit: "Reply BOOK when you're ready for your next visit."
- **Dashboard**: today and next 7 days, confirmed vs waiting, reminders sent, no-shows, 30-day no-show rate.
  The owner marks visits Attended or No-show.
- A confirmed appointment whose time has passed becomes *Completed* automatically.

## Connect real WhatsApp (when your Meta account works)

1. Meta developer app with the WhatsApp product. Note the **phone number ID** and a **token**
   (use a permanent system-user token for production).
2. Create these templates in WhatsApp Manager (language `en`, or set `WHATSAPP_TEMPLATE_LANGUAGE`):
   - `appointment_reminder` (Utility). Body params in order: name, service, clinic, day, time. Quick-reply buttons: Confirm, Reschedule, Cancel
   - `visit_follow_up` (Marketing). Body params: name, clinic
   - `booking_confirmation` is optional; the bot replies with normal text inside the 24-hour chat window.
3. Put it on a public HTTPS URL (Render, Railway, a VPS), and fill in `.env`:
   `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET`, and set `DEMO_MODE=0`.
4. In the Meta dashboard: WhatsApp > Configuration > Webhook.
   Callback URL `https://YOUR-URL/webhook`, verify token = your `WHATSAPP_VERIFY_TOKEN`, subscribe to **messages**.

Start command for hosting: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`

Test numbers: the free Meta test number can message up to 5 numbers you verify. To set up a real clinic
you need their own number registered as a WhatsApp Business number.

## Deploy to Render

Create a new Blueprint in Render from this repository. Render reads `render.yaml` for the web service
and `.python-version` for the Python runtime. The Blueprint starts in demo mode and generates a
dashboard key; find the key in the service's environment settings. Before using real patient data, set
`DEMO_MODE=0`, configure the WhatsApp environment variables above, and use persistent storage for the
SQLite database or move it to a managed database.

## How it is organised

```
app/bot.py        conversation logic (text in, text out; no WhatsApp code)
app/slots.py      free slots, safe booking and moving (no double-booking)
app/reminders.py  reminder / follow-up job; runs every minute inside the server
app/messenger.py  sends messages: log-only, console, or WhatsApp Cloud API
app/main.py       FastAPI: /webhook, dashboard API, demo chat
app/dashboard.py  dashboard numbers
app/db.py         SQLite tables (maps one to one to Postgres/Supabase)
app/seed.py       fake clinic + patients for demos
app/static/       dashboard.html and chat.html
```

## Safety notes

- Demo patients use phones like `demo-01` and the chat simulator uses `sim-...`. The WhatsApp sender
  skips anything that isn't a real number, so demo data can never message a real person.
- Set `DEMO_MODE=0` on any server with real patients (turns off seeding, the web chat and fast-forward).
- Set `DASHBOARD_KEY`. Without it, anyone with the URL can see patient names and phone numbers.
- Only name, phone number and appointment time are stored. No medical details; keep it that way.
  Nigeria's data protection law (NDPA) applies once you hold real patient data, so tell clinics what you store.
- SQLite is a single file. On hosts with temporary disks (Render free tier) it is wiped on redeploy:
  use a persistent disk, or move `app/db.py` to Supabase before the first paying clinic.

## Next steps (in order)

1. Deploy it and connect your WhatsApp number.
2. Pilot with one clinic: set their hours, services and chairs in the `clinics` / `services` tables.
3. Add a small admin page for clinics to edit services and hours.
4. Phase 2 from the spec: walk-in queue updates. Phase 3: Paystack payment links.
