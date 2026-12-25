"""Public CA certificates only. Owner input never supplies a filesystem path."""

from __future__ import annotations

import base64
import re
from datetime import datetime, timezone

from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization

from app.runtime.failures import AppFailed
from app.runtime.models import App, AppTLS

MAX_COUNT = 16
MAX_BYTES = 256 * 1024
PROFILES = frozenset({"node", "requests", "httpx", "java", "dotnet", "go", "manual"})
_BLOCK = re.compile(
    r"-----BEGIN CERTIFICATE-----\r?\n([A-Za-z0-9+/=\r\n]+)\r?\n-----END CERTIFICATE-----"
)


def invalid(message: str) -> AppFailed:
    return AppFailed(422, "tls_invalid", message)


def _certificate(match: re.Match, now: datetime) -> dict:
    try:
        raw = base64.b64decode(re.sub(r"[\r\n]", "", match[1]), validate=True)
        cert = x509.load_der_x509_certificate(raw)
        constraints = cert.extensions.get_extension_for_class(x509.BasicConstraints).value
        try:
            signs = cert.extensions.get_extension_for_class(x509.KeyUsage).value.key_cert_sign
        except x509.ExtensionNotFound:
            signs = True
        if not constraints.ca or not signs:
            raise invalid("Нужен сертификат центра сертификации с правом подписи сертификатов.")
        if not cert.not_valid_before_utc <= now <= cert.not_valid_after_utc:
            raise invalid("Срок действия сертификата истёк или ещё не наступил.")
        return {
            "fingerprint": cert.fingerprint(hashes.SHA256()).hex(),
            "subject": cert.subject.rfc4514_string(),
            "issuer": cert.issuer.rfc4514_string(),
            "valid_from": cert.not_valid_before_utc.isoformat(),
            "valid_until": cert.not_valid_after_utc.isoformat(),
            "pem": cert.public_bytes(serialization.Encoding.PEM).decode("ascii"),
        }
    except x509.ExtensionNotFound:
        raise invalid("Отсутствует признак центра сертификации (CA).") from None
    except (
        ValueError,
        TypeError,
        UnsupportedAlgorithm,
        x509.DuplicateExtension,
        x509.UnsupportedGeneralNameType,
        OverflowError,
    ):
        raise invalid("Не удалось прочитать сертификат X.509.") from None


def parse_pem(pem: object) -> list[dict]:
    if not isinstance(pem, str) or not pem.isascii() or len(pem) > MAX_BYTES:
        raise invalid("Нужен файл PEM размером до 256 КиБ.")
    if "PRIVATE KEY" in pem:
        raise invalid("Загрузка закрытых ключей запрещена. Выберите публичный сертификат CA.")
    now = datetime.now(timezone.utc)
    certs = []
    pos = 0
    for block in _BLOCK.finditer(pem):
        if pem[pos : block.start()].strip():
            raise invalid("Допустимы только блоки CERTIFICATE в формате PEM.")
        if len(certs) >= MAX_COUNT:
            raise invalid("Можно добавить до 16 сертификатов.")
        certs.append(_certificate(block, now))
        pos = block.end()
    if not certs or pem[pos:].strip():
        raise invalid("Ожидаются сертификаты CA в формате PEM без других данных.")
    if len({c["fingerprint"] for c in certs}) != len(certs):
        raise invalid("Сертификаты повторяются.")
    return certs


def public(certs: list[dict]) -> list[dict]:
    return [{key: value for key, value in cert.items() if key != "pem"} for cert in certs]


def fingerprints(config: dict | None) -> list[str]:
    return [c["fingerprint"] for c in config["certificates"]] if config else []


def update_config(value: object, current: dict | None) -> dict | None:
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {"profile", "keep", "pem"}:
        raise invalid("Проверьте настройки TLS.")
    profile, keep, pem = value["profile"], value["keep"], value["pem"]
    if not isinstance(profile, str) or profile not in PROFILES:
        raise invalid("Неизвестный профиль TLS.")
    known = {c["fingerprint"]: c["pem"] for c in current["certificates"]} if current else {}
    if (
        not isinstance(keep, list)
        or len(keep) > MAX_COUNT
        or not all(isinstance(key, str) and key in known for key in keep)
        or not isinstance(pem, str)
    ):
        raise invalid("Выберите сертификаты из текущей карточки.")
    return {
        "profile": profile,
        "certificates": parse_pem("".join(known[key] for key in keep) + pem),
    }


def owner_view(app: App, tls: AppTLS) -> dict:
    config = tls.config
    state = "saved" if config else "disabled"
    if config and tls.mounted and app.runtime_status == "running":
        state = "mounted"
    if tls.pending is not None or (config and app.runtime_status == "starting"):
        state = "applying"
    return {
        "profile": config["profile"] if config else None,
        "certificates": public(config["certificates"]) if config else [],
        "state": state,
        "error": tls.error,
    }
