"""Web server: WhatsApp webhook, owner dashboard, and (in demo mode) a web chat simulator.

Run:  uvicorn app.main:app --reload
"""
import asyncio
import hashlib
import hmac
import logging
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from urllib.parse import unquote_to_bytes

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel

from . import dashboard, db
from .bot import handle_message
from .config import env, flag, load_env, now_local
from .messenger import Messenger, build_messenger
from .reminders import run_due

load_env()
log = logging.getLogger("clinic")
STATIC = Path(__file__).parent / "static"


def get_conn():
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


def require_key(key: str | None = Query(default=None), x_dashboard_key: str | None = Header(default=None)):
    expected = env("DASHBOARD_KEY")
    if expected and not hmac.compare_digest(expected, key or x_dashboard_key or ""):
        raise HTTPException(401, "Missing or wrong dashboard key")


def demo_only():
    if not flag("DEMO_MODE"):
        raise HTTPException(404, "Not found")


def default_clinic_id() -> int:
    return int(env("CLINIC_ID", "1"))


def _tick(advance_hours: float = 0.0) -> dict:
    conn = db.connect()
    try:
        return run_due(conn, build_messenger(), now_local() + timedelta(hours=advance_hours))
    finally:
        conn.close()


async def _reminder_loop():
    while True:
        try:
            counts = await run_in_threadpool(_tick)
            if any(counts.values()):
                log.info("Reminder job: %s", counts)
        except Exception:
            log.exception("Reminder job failed")
        await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if flag("DEMO_MODE"):
        from .seed import ensure_demo_data
        await run_in_threadpool(ensure_demo_data)
    task = asyncio.create_task(_reminder_loop()) if flag("REMINDER_LOOP", "1") else None
    yield
    if task:
        task.cancel()


app = FastAPI(title="Clinic booking", lifespan=lifespan)


@app.get("/health")
def health():
    return {"ok": True}


# ---------------- WhatsApp webhook ----------------

@app.get("/webhook")
def verify_webhook(
    mode: str | None = Query(default=None, alias="hub.mode"),
    token: str | None = Query(default=None, alias="hub.verify_token"),
    challenge: str | None = Query(default=None, alias="hub.challenge"),
):
    expected = env("WHATSAPP_VERIFY_TOKEN")
    if mode == "subscribe" and expected and token == expected:
        return Response(content=challenge or "", media_type="text/plain")
    raise HTTPException(403, "Verification failed")


def _extract_text(msg: dict) -> str:
    kind = msg.get("type")
    if kind == "text":
        return msg["text"].get("body", "")
    if kind == "button":  # tap on a template quick-reply button
        return msg["button"].get("payload") or msg["button"].get("text", "")
    if kind == "interactive":
        inter = msg["interactive"]
        reply = inter.get("button_reply") or inter.get("list_reply") or {}
        return reply.get("id") or reply.get("title", "")
    return ""  # images, voice notes etc.: the bot answers with its normal fallback


def _process_webhook(payload: dict) -> int:
    conn = db.connect()
    messenger = build_messenger()
    handled = 0
    try:
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                number_id = value.get("metadata", {}).get("phone_number_id")
                clinic = None
                if number_id:
                    clinic = conn.execute("SELECT id FROM clinics WHERE wa_phone_number_id=?", (number_id,)).fetchone()
                clinic_id = clinic["id"] if clinic else default_clinic_id()
                for msg in value.get("messages", []):
                    msg_id = msg.get("id")
                    if msg_id:
                        seen = conn.execute("INSERT OR IGNORE INTO processed(msg_id) VALUES (?)", (msg_id,))
                        if seen.rowcount == 0:
                            continue  # redelivery of a message we already answered
                    handle_message(conn, messenger, clinic_id, msg["from"], _extract_text(msg), now_local())
                    handled += 1
    finally:
        conn.close()
    return handled


@app.post("/webhook")
async def receive_webhook(request: Request):
    raw = await request.body()
    secret = env("WHATSAPP_APP_SECRET")
    if secret:
        sent = request.headers.get("x-hub-signature-256", "")
        good = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sent, good):
            raise HTTPException(403, "Bad signature")
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(400, "Invalid JSON")
    try:
        await run_in_threadpool(_process_webhook, payload)
    except Exception:
        log.exception("Webhook processing failed")  # still answer 200 so Meta doesn't retry forever
    return {"ok": True}


# ---------------- owner dashboard ----------------

@app.get("/")
def dashboard_page(request: Request):
    # Keep the public demo landing page on chat; only a valid key opens the owner dashboard.
    if flag("DEMO_MODE"):
        expected = env("DASHBOARD_KEY")
        key = None
        for component in request.scope["query_string"].split(b"&"):
            name, separator, value = component.partition(b"=")
            if name == b"key" and separator:
                try:
                    key = unquote_to_bytes(value).decode("utf-8")
                except UnicodeDecodeError:
                    key = ""
        if not expected or not key or not hmac.compare_digest(expected, key):
            return RedirectResponse("/chat")
    return FileResponse(STATIC / "dashboard.html")


@app.get("/api/dashboard", dependencies=[Depends(require_key)])
def api_dashboard(conn=Depends(get_conn)):
    return dashboard.snapshot(conn, default_clinic_id(), now_local())


class StatusIn(BaseModel):
    status: str


@app.post("/api/appointments/{appt_id}/status", dependencies=[Depends(require_key)])
def set_status(appt_id: int, body: StatusIn, conn=Depends(get_conn)):
    if body.status not in dashboard.STATUSES:
        raise HTTPException(400, f"status must be one of {', '.join(dashboard.STATUSES)}")
    cur = conn.execute(
        "UPDATE appointments SET status=? WHERE id=? AND clinic_id=?", (body.status, appt_id, default_clinic_id())
    )
    if cur.rowcount == 0:
        raise HTTPException(404, "Appointment not found")
    return {"ok": True}


# ---------------- demo mode: web chat simulator ----------------

@app.get("/chat")
def chat_page():
    demo_only()
    return FileResponse(STATIC / "chat.html")


class SimIn(BaseModel):
    phone: str
    text: str


@app.post("/api/sim/message")
def sim_message(body: SimIn, conn=Depends(get_conn)):
    demo_only()
    if not body.phone.startswith("sim-"):
        raise HTTPException(400, "Simulator phones must start with 'sim-'")
    handle_message(conn, Messenger(), default_clinic_id(), body.phone, body.text, now_local())
    return {"ok": True}


@app.get("/api/sim/messages")
def sim_messages(phone: str, after: int = 0, conn=Depends(get_conn)):
    demo_only()
    rows = conn.execute(
        "SELECT id, direction, body, created_at FROM messages WHERE phone=? AND id>? ORDER BY id", (phone, after)
    ).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/sim/info")
def sim_info(conn=Depends(get_conn)):
    """Clinic name for the chat page header. Open (no dashboard key) because the demo chat is public."""
    demo_only()
    row = conn.execute("SELECT name FROM clinics WHERE id=?", (default_clinic_id(),)).fetchone()
    return {"clinic": row["name"] if row else "Clinic"}


class TickIn(BaseModel):
    advance_hours: float = 0.0


@app.post("/api/dev/tick")
async def dev_tick(body: TickIn):
    """Demo helper: pretend `advance_hours` have passed and run the reminder job now."""
    demo_only()
    return JSONResponse(await run_in_threadpool(_tick, body.advance_hours))
