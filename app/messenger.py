"""Sending messages. The bot never talks to WhatsApp directly; it goes through a Messenger.

- Messenger          logs to the database only (used by the web chat simulator and tests)
- ConsoleMessenger   also prints to the terminal (used by cli.py)
- WhatsAppMessenger  also sends through the WhatsApp Cloud API
"""
import logging

import httpx

from . import db
from .config import env

log = logging.getLogger("clinic.messenger")


class Messenger:
    def send(self, conn, clinic, phone: str, text: str, template: dict | None = None, now=None) -> None:
        db.log_message(conn, clinic["id"], phone, "out", text, now)
        self._deliver(clinic, phone, text, template)

    def _deliver(self, clinic, phone, text, template) -> None:
        pass


class ConsoleMessenger(Messenger):
    def _deliver(self, clinic, phone, text, template) -> None:
        tag = f" [template: {template['name']}]" if template else ""
        print(f"\n  \033[32mbot{tag}\033[0m ({phone}):")
        for line in text.splitlines():
            print(f"    {line}")


class WhatsAppMessenger(Messenger):
    API = "https://graph.facebook.com/v23.0"

    def __init__(self, token: str, default_phone_number_id: str = "", language: str = "en"):
        self.token = token
        self.default_phone_number_id = default_phone_number_id
        self.language = language

    def _deliver(self, clinic, phone, text, template) -> None:
        # Simulator and demo patients ("sim-...", "demo-...") are not real WhatsApp numbers.
        to = phone.lstrip("+")
        if not to.isdigit():
            return
        phone_number_id = (clinic["wa_phone_number_id"] if clinic else None) or self.default_phone_number_id
        if not phone_number_id:
            log.error("No WhatsApp phone number id configured; message to %s not sent", to)
            return
        if template:
            payload = {
                "messaging_product": "whatsapp",
                "to": to,
                "type": "template",
                "template": {
                    "name": template["name"],
                    "language": {"code": self.language},
                    "components": [{
                        "type": "body",
                        "parameters": [{"type": "text", "text": str(p)} for p in template["params"]],
                    }],
                },
            }
        else:
            payload = {"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": text}}
        try:
            r = httpx.post(
                f"{self.API}/{phone_number_id}/messages",
                json=payload,
                headers={"Authorization": f"Bearer {self.token}"},
                timeout=15,
            )
            r.raise_for_status()
        except Exception as exc:  # never let one failed send crash the bot or the reminder job
            log.error("WhatsApp send to %s failed: %s", to, exc)


def build_messenger() -> Messenger:
    token = env("WHATSAPP_TOKEN")
    if token:
        return WhatsAppMessenger(token, env("WHATSAPP_PHONE_NUMBER_ID"), env("WHATSAPP_TEMPLATE_LANGUAGE", "en"))
    return Messenger()
