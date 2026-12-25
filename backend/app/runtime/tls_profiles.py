"""Resolve trust material from a stopped inspection container. Never run image code."""

from __future__ import annotations

import io
import re
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.serialization import pkcs12
from docker.errors import NotFound

from app.runtime.failures import AppFailed, PermanentFailure
from app.runtime.tls_certificates import parse_pem

ROOT = "/run/polygon"
PEM = ROOT + "/ca.pem"
STORE = ROOT + "/trust.p12"
MAX_BASE = 2 * 1024 * 1024
MAX_FILE = MAX_BASE + 512 * 1024
_VARIABLE = {
    "node": "NODE_EXTRA_CA_CERTS",
    "requests": "REQUESTS_CA_BUNDLE",
    "httpx": "SSL_CERT_FILE",
    "go": "SSL_CERT_FILE",
    "dotnet": "SSL_CERT_FILE",
}
_MANUAL = "Проверьте исходное хранилище или выберите ручной режим."


class TLSPreparationError(PermanentFailure):
    pass


@dataclass(frozen=True)
class PreparedTLS:
    target: str
    content: bytes
    variables: dict[str, str]


def check_conflicts(profile: str, env: dict[str, str]) -> None:
    names = {
        "node": ["NODE_EXTRA_CA_CERTS"],
        "requests": ["REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"],
        "httpx": ["SSL_CERT_FILE", "SSL_CERT_DIR"],
        "go": ["SSL_CERT_FILE", "SSL_CERT_DIR"],
        "dotnet": ["SSL_CERT_FILE", "SSL_CERT_DIR"],
        "java": ["JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS"],
        "manual": [],
    }[profile]
    for name in names:
        if name in env:
            raise AppFailed(422, "tls_conflict", f"В окружении уже задана {name}. " + _MANUAL)
    if profile == "node" and env.get("NODE_TLS_REJECT_UNAUTHORIZED") == "0":
        raise AppFailed(422, "tls_conflict", "Включите проверку TLS в Node.js.")


def _archive(container, path: str):
    try:
        return container.get_archive(path)
    except NotFound:
        return None


def _read(container, path: str) -> bytes | None:
    result = _archive(container, path)
    if result is None:
        return None
    chunks, info = result
    try:
        if not 0 < info["size"] <= MAX_BASE or info.get("linkTarget"):
            raise TLSPreparationError("Неподдерживаемый файл CA. " + _MANUAL)
        # Only read one regular file. Never extract image names or links to disk.
        data = bytearray()
        for chunk in chunks:
            if len(data) + len(chunk) > MAX_BASE + 65536:
                raise TLSPreparationError("Слишком большое хранилище CA. " + _MANUAL)
            data.extend(chunk)
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
            entry = archive.next()
            if (
                not entry
                or not entry.isfile()
                or entry.size != info["size"]
                or entry.name != path.rsplit("/", 1)[1]
                or entry.sparse
            ):
                raise TLSPreparationError("Не удалось проверить файл CA. " + _MANUAL)
            return archive.extractfile(entry).read(MAX_BASE)
    finally:
        if hasattr(chunks, "close"):
            chunks.close()


def _base(container, profile: str, env: dict[str, str]) -> bytes:
    if profile in {"requests", "httpx"}:
        # A custom venv or multiple interpreters must not silently select system roots.
        version = env.get("PYTHON_VERSION", "")
        if not re.fullmatch(r"3\.\d{1,2}(?:\.\d+)?", version):
            raise TLSPreparationError("Не удалось определить версию Python. " + _MANUAL)
        short = ".".join(version.split(".")[:2])
        prefix = env.get("VIRTUAL_ENV", "/usr/local")
        if prefix not in {"/usr/local", "/opt/venv", "/app/.venv", "/venv"} or env.get(
            "PYTHONPATH"
        ):
            raise TLSPreparationError("Нестандартное окружение Python. " + _MANUAL)
        paths = [f"{prefix}/lib/python{short}/site-packages/certifi/cacert.pem"]
    else:
        paths = [
            "/etc/ssl/certs/ca-certificates.crt",
            "/etc/pki/tls/certs/ca-bundle.crt",
            "/etc/ssl/ca-bundle.pem",
            "/etc/ssl/cert.pem",
        ]
    for path in paths:
        data = _read(container, path)
        if data is not None:
            if b"PRIVATE KEY" in data or b"-----BEGIN CERTIFICATE-----" not in data:
                raise TLSPreparationError("Не удалось распознать исходные CA. " + _MANUAL)
            x509.load_pem_x509_certificates(data)
            return data
    raise TLSPreparationError("Не найден штатный набор CA. " + _MANUAL)


def _java(container, env: dict[str, str], extra: bytes) -> PreparedTLS:
    home = env.get("JAVA_HOME", "")
    if not re.fullmatch(r"/(?:opt|usr/lib/jvm)/[a-zA-Z0-9_+./-]+", home) or ".." in home:
        raise TLSPreparationError("Не удалось определить JAVA_HOME. " + _MANUAL)
    if _read(container, home + "/lib/security/jssecacerts") is not None:
        raise TLSPreparationError("Обнаружено собственное хранилище jssecacerts. " + _MANUAL)
    data = _read(container, home + "/lib/security/cacerts")
    if data is None:
        raise TLSPreparationError("Не найдено хранилище JVM. " + _MANUAL)
    # Only read the conventional public JDK truststore. Do not copy keys or
    # use binaries, providers, arguments or passwords supplied by the image.
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "cacerts"
        path.write_bytes(data)
        result = subprocess.run(
            [
                "keytool",
                "-J-Xmx96m",
                "-J-Duser.language=en",
                "-list",
                "-rfc",
                "-keystore",
                str(path),
                "-storepass",
                "changeit",
            ],
            timeout=15,
            capture_output=True,
            check=False,
        )
    if result.returncode or b"KeyEntry" in result.stdout:
        raise TLSPreparationError("Нестандартное хранилище JVM. " + _MANUAL)
    original = x509.load_pem_x509_certificates(result.stdout)
    certificates = dict.fromkeys(original + x509.load_pem_x509_certificates(extra))
    store = pkcs12.serialize_java_truststore(
        [pkcs12.PKCS12Certificate(cert, f"ca-{i}".encode()) for i, cert in enumerate(certificates)],
        serialization.NoEncryption(),
    )
    return PreparedTLS(
        STORE,
        store,
        {
            "JAVA_TOOL_OPTIONS": f"-Djavax.net.ssl.trustStore={STORE} -Djavax.net.ssl.trustStoreType=PKCS12"
        },
    )


def prepare(client, image, config: dict, environment: dict[str, str]) -> PreparedTLS:
    profile = config["profile"]
    extra = "".join(c["pem"] for c in config["certificates"])
    try:
        parse_pem(extra)
        spec = image.attrs["Config"]
        env = {s.partition("=")[0]: s.partition("=")[2] for s in spec.get("Env") or []}
        env.update(environment)
        check_conflicts(profile, env)
        if profile == "java" and "javax.net.ssl.trustStore" in str(
            [spec.get("Cmd"), spec.get("Entrypoint")]
        ):
            raise TLSPreparationError("Образ уже задаёт параметры trustStore. " + _MANUAL)
        for volume in spec.get("Volumes") or {}:
            path = volume.rstrip("/") + "/"
            if (ROOT + "/").startswith(path) or path.startswith(ROOT + "/"):
                raise TLSPreparationError("Путь TLS пересекается с томом образа.")
        probe = client.containers.create(
            image=image.id,
            network_disabled=True,
            entrypoint=["/bin/false"],
            labels={"polygon.tls.probe": "1"},
        )
        try:
            collision = _archive(probe, ROOT)
            if collision:
                if hasattr(collision[0], "close"):
                    collision[0].close()
                raise TLSPreparationError(f"Путь {ROOT} уже занят в образе.")
            raw = extra.encode("ascii")
            if profile == "java":
                return _java(probe, env, raw)
            if profile not in {"node", "manual"}:
                raw = _base(probe, profile, env) + b"\n" + raw
            return PreparedTLS(PEM, raw, {} if profile == "manual" else {_VARIABLE[profile]: PEM})
        finally:
            probe.remove(v=True, force=True)
    except AppFailed as exc:
        raise TLSPreparationError(exc.message) from None
    except TLSPreparationError:
        raise
    except Exception:
        raise TLSPreparationError(
            "Не удалось подготовить хранилище сертификатов. " + _MANUAL
        ) from None
