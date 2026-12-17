import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "api.db"))
    monkeypatch.setenv("DEMO_MODE", "1")
    monkeypatch.setenv("REMINDER_LOOP", "0")
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", "verify-me")
    for var in ("WHATSAPP_TOKEN", "WHATSAPP_APP_SECRET", "DASHBOARD_KEY"):
        monkeypatch.delenv(var, raising=False)
    from app.main import app
    with TestClient(app) as c:   # lifespan seeds the demo clinic
        yield c


def wa_payload(text, msg_id="wamid.1", sender="2348012345678", kind="text"):
    msg = {"from": sender, "id": msg_id, "type": kind}
    if kind == "text":
        msg["text"] = {"body": text}
    elif kind == "button":
        msg["button"] = {"payload": text, "text": text}
    return {"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {
        "messaging_product": "whatsapp", "metadata": {"phone_number_id": "123"}, "messages": [msg]}}]}]}


def test_health_and_pages(client):
    assert client.get("/health").json() == {"ok": True}
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == "/chat"
    assert "Patient chat demo" in client.get("/chat").text


def test_public_root_redirects_without_a_valid_dashboard_key(client, monkeypatch):
    monkeypatch.setenv("DASHBOARD_KEY", "letmein")
    for params in ({}, {"key": "YOUR_KEY"}):
        response = client.get("/", params=params, follow_redirects=False)
        assert response.status_code == 307
        assert response.headers["location"] == "/chat"
    assert "Clinic dashboard" in client.get("/", params={"key": "letmein"}).text


def test_dashboard_accepts_literal_plus_and_reserved_key_characters(client, monkeypatch):
    key = "a+b/c=d"
    monkeypatch.setenv("DASHBOARD_KEY", key)
    response = client.get("/?key=a+b/c=d", follow_redirects=False)
    assert response.status_code == 200
    assert client.get("/api/dashboard", params={"key": key}).status_code == 200


def test_public_root_redirects_when_dashboard_key_is_unconfigured(client):
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == "/chat"


def test_sim_info_returns_seeded_clinic_name(client):
    assert client.get("/api/sim/info").json() == {"clinic": "Bright Smile Dental"}


def test_webhook_verification(client):
    ok = client.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "42"})
    assert ok.status_code == 200 and ok.text == "42"
    bad = client.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "nope", "hub.challenge": "42"})
    assert bad.status_code == 403


def test_webhook_message_gets_answered_and_logged(client):
    assert client.post("/webhook", json=wa_payload("hi")).json() == {"ok": True}
    msgs = client.get("/api/sim/messages", params={"phone": "2348012345678"}).json()
    assert [m["direction"] for m in msgs] == ["in", "out"]
    assert "Welcome to Bright Smile Dental" in msgs[1]["body"]


def test_webhook_ignores_redelivered_message(client):
    client.post("/webhook", json=wa_payload("hi", msg_id="wamid.same"))
    client.post("/webhook", json=wa_payload("hi", msg_id="wamid.same"))
    msgs = client.get("/api/sim/messages", params={"phone": "2348012345678"}).json()
    assert len(msgs) == 2


def test_webhook_button_reply_is_understood(client):
    client.post("/webhook", json=wa_payload("hi", msg_id="a"))
    client.post("/webhook", json=wa_payload("Confirm", msg_id="b", kind="button"))
    last = client.get("/api/sim/messages", params={"phone": "2348012345678"}).json()[-1]
    assert "can't find an upcoming appointment" in last["body"]   # new number has nothing to confirm yet


def test_webhook_signature_is_enforced_when_secret_set(client, monkeypatch):
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "s3cret")
    body = json.dumps(wa_payload("hi")).encode()
    headers = {"Content-Type": "application/json"}
    assert client.post("/webhook", content=body, headers=headers).status_code == 403
    sig = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    assert client.post("/webhook", content=body, headers={**headers, "X-Hub-Signature-256": sig}).status_code == 200


def test_full_booking_through_simulator_then_dashboard(client):
    def say(text):
        client.post("/api/sim/message", json={"phone": "sim-4242", "text": text})
    for text in ["hi", "1", "1", "1", "1", "Test Patient"]:
        say(text)
    log = client.get("/api/sim/messages", params={"phone": "sim-4242"}).json()
    assert "Booked, Test!" in log[-1]["body"]

    snap = client.get("/api/dashboard").json()
    assert snap["clinic"] == "Bright Smile Dental"
    assert snap["no_show_rate_30d"] is not None
    assert snap["week"]["no_show"] >= 0


def test_dashboard_key_and_status_update(client, monkeypatch):
    monkeypatch.setenv("DASHBOARD_KEY", "letmein")
    assert client.get("/api/dashboard").status_code == 401
    assert client.get("/api/dashboard", params={"key": "letmein"}).status_code == 200
    snap = client.get("/api/dashboard", params={"key": "letmein"}).json()
    appt_id = (snap["today"] + snap["upcoming"])[0]["id"]
    ok = client.post(f"/api/appointments/{appt_id}/status", params={"key": "letmein"}, json={"status": "no_show"})
    assert ok.status_code == 200
    bad = client.post(f"/api/appointments/{appt_id}/status", params={"key": "letmein"}, json={"status": "banana"})
    assert bad.status_code == 400


def test_sim_rejects_real_looking_phone_numbers(client):
    r = client.post("/api/sim/message", json={"phone": "2348012345678", "text": "hi"})
    assert r.status_code == 400


def test_demo_endpoints_hidden_when_demo_mode_off(client, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "0")
    assert client.get("/chat").status_code == 404
    assert client.post("/api/dev/tick", json={}).status_code == 404


def test_tick_sends_reminders_for_seeded_unflagged_appointments(client):
    counts = client.post("/api/dev/tick", json={"advance_hours": 23}).json()
    assert set(counts) == {"completed", "reminder_24h", "reminder_2h", "followup"}
