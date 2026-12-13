"""SMS sending. Pick the backend in settings.SMS_BACKEND.

ConsoleBackend: nothing leaves the server; messages are stored in the outbox (founder/developer can read them).
When an SMS provider is bought (Kavenegar, SMS.ir, Melipayamak, …) a small backend class with the same
``send(to, text) -> (status, provider_ref)`` method is added here and selected via PARNIAN_SMS_BACKEND.
"""
import logging

from django.conf import settings
from django.utils.module_loading import import_string

from .models import SmsMessage

log = logging.getLogger(__name__)


class ConsoleBackend:
    def send(self, to: str, text: str):
        log.info("SMS (console) to %s: %s", to, text)
        return "console", ""


def send_sms(to: str, text: str, purpose: str = "message", sent_by=None) -> SmsMessage:
    msg = SmsMessage.objects.create(to=to, text=text, purpose=purpose, sent_by=sent_by)
    try:
        status, ref = import_string(settings.SMS_BACKEND)().send(to, text)
    except Exception as exc:              # provider down: keep the message, mark failed
        log.exception("SMS failed")
        status, ref = "failed", str(exc)[:80]
    msg.status, msg.provider_ref = status, ref
    msg.save(update_fields=["status", "provider_ref"])
    return msg
