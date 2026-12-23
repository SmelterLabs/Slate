"""Plain SMTP for email notifications (service/email.py). Any SMTP server works; a hosted
sender such as Resend, Postmark or SES takes its SMTP credentials here. Port 465 is implicit
TLS; any other port upgrades with STARTTLS when the server offers it. A message that signs its
reader in never leaves the local network unencrypted. Nothing else in Slate sends mail."""

from __future__ import annotations

import ipaddress
import smtplib
import ssl
from email.message import EmailMessage

from slate.settings import settings

TIMEOUT = 20.0


def enabled() -> bool:
    return bool(settings.smtp_host and settings.smtp_from)


def send(
    to: str, subject: str, text: str, html: str | None = None, *, sign_in: bool = False
) -> str | None:
    """Send one message. Returns None on success, else a short error; never raises, so one
    bad message (a header the stdlib refuses, say) is that message's failure only. `sign_in`
    marks a message whose link signs its reader in."""
    try:
        msg = EmailMessage()
        msg["From"] = settings.smtp_from
        msg["To"] = to
        msg["Subject"] = " ".join(subject.split())  # a header value may not hold a line break
        msg.set_content(text)
        if html:
            msg.add_alternative(html, subtype="html")
        ctx = ssl.create_default_context()
        if settings.smtp_port == 465:
            conn: smtplib.SMTP = smtplib.SMTP_SSL(
                settings.smtp_host, settings.smtp_port, timeout=TIMEOUT, context=ctx
            )
        else:
            conn = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=TIMEOUT)
        with conn:
            encrypted = settings.smtp_port == 465
            if not encrypted:
                conn.ehlo()
                if conn.has_extn("starttls"):
                    conn.starttls(context=ctx)
                    conn.ehlo()
                    encrypted = True
            if settings.smtp_user and not encrypted:
                # A server that offers no STARTTLS (or a network that stripped it) never gets
                # the password in the clear.
                return "the SMTP server offered no encryption; refusing to send the login"
            if sign_in and not encrypted:
                peer = ipaddress.ip_address(conn.sock.getpeername()[0])
                if not peer.is_private:  # a relay on this machine or network is fine
                    return "the SMTP server offered no encryption; refusing to send a sign-in link"
            if settings.smtp_user:
                conn.login(settings.smtp_user, settings.smtp_password)
            conn.send_message(msg)
    except Exception as exc:  # noqa: BLE001  # SMTP and socket errors, and bad header values
        return f"{type(exc).__name__}: {exc}"[:300]
    return None
