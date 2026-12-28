"""Only the worker reads the SMTP credentials. Never log SMTP replies or messages."""

from __future__ import annotations

import os
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import formatdate
from pathlib import Path

from app.notifications.contacts import valid


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    sender: str
    mode: str
    login: str = ""
    password: str = field(default="", repr=False)
    ca_file: str = ""

    @property
    def endpoint(self):
        return f"{self.host}:{self.port} · {self.mode.upper()} · {self.sender}"


def settings():
    host = os.getenv("SMTP_HOST", "").strip()
    if not host:
        return None
    mode = os.getenv("SMTP_SECURITY", "starttls").lower()
    port = int(os.getenv("SMTP_PORT") or ("465" if mode == "tls" else "587"))
    sender = os.getenv("SMTP_FROM", "").strip()
    if (
        mode not in ("tls", "starttls")
        or not 1 <= port <= 65535
        or not valid(sender)
        or any(ch.isspace() or ch in "/@\\?#" for ch in host)
    ):
        raise ValueError("SMTP")
    user = os.getenv("SMTP_USERNAME", "")
    password = ""
    if user:
        password = (
            Path(os.environ.get("SMTP_PASSWORD_FILE", "")).read_text(encoding="utf8").rstrip("\r\n")
        )
        if not password:
            raise ValueError("SMTP_PASSWORD_FILE")
    return Settings(host, port, sender, mode, user, password, os.getenv("SMTP_CA_FILE", ""))


@dataclass(frozen=True)
class Letter:
    key: str
    recipient: str
    title: str
    body: str


def _rejection(code):
    if 400 <= code < 500:
        return "queued", f"Временный отказ SMTP ({code})"
    return "failed", f"Сервер отклонил запрос ({code})"


def transmit(config: Settings, letter: Letter | None):
    server = None
    transmitting = False
    try:
        ctx = ssl.create_default_context()
        if config.ca_file:
            ctx.load_verify_locations(cafile=config.ca_file)
        if config.mode == "tls":
            server = smtplib.SMTP_SSL(config.host, config.port, timeout=8, context=ctx)
        else:
            server = smtplib.SMTP(config.host, config.port, timeout=8)
            server.ehlo()
            server.starttls(context=ctx)
        server.ehlo()
        if config.login:
            server.login(config.login, config.password)
        if not letter:
            code, _ = server.noop()
            return ("accepted", None) if code == 250 else _rejection(code)
        msg = EmailMessage(policy=SMTP)
        msg["From"] = config.sender
        msg["To"] = letter.recipient
        msg["Date"] = formatdate(localtime=False)
        msg["Message-ID"] = f"<{letter.key}@{config.sender.split('@')[1]}>"
        msg["Subject"] = "Polygon · " + letter.title
        msg.set_content(letter.body, charset="utf-8", cte="quoted-printable")
        raw = msg.as_bytes()
        code, _ = server.mail(config.sender)
        if code != 250:
            return _rejection(code)
        code, _ = server.rcpt(letter.recipient)
        if code not in (250, 251):
            return _rejection(code)
        transmitting = True
        code, _ = server.data(raw)
        return ("accepted", None) if code == 250 else _rejection(code)
    except smtplib.SMTPResponseException as exc:
        return _rejection(exc.smtp_code)
    except ssl.SSLCertVerificationError:
        return "failed", "Не подтверждены сертификат или имя SMTP-сервера"
    except (smtplib.SMTPNotSupportedError, FileNotFoundError, PermissionError, ValueError):
        return "failed", "Проверьте параметры TLS и авторизации SMTP"
    except OSError:
        if transmitting:
            return "uncertain", "Нет подтверждения приёма письма"
        return "queued", "Нет соединения с сервером SMTP"
    finally:
        if server:
            server.close()
