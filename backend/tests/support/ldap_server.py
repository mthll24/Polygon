"""Минимальный LDAPS для испытаний этапа доступа.

Стаб принимает простой bind и search поверх TLS. Счётчик ``accepted`` растёт
только в ``accept()``: закрытый порт его не увеличивает. Сертификат сервера
подписан временным CA; PEM лежит в каталоге, который живёт, пока сервер запущен.
Ключи создаются в памяти. Клиент ldap3 с ``Tls(validate=ssl.CERT_REQUIRED)``
доверяет CA через ``SSL_CERT_FILE`` и должен открывать ``Server`` с
``get_info=NONE``, иначе после bind библиотека сама читает схему.
"""

from __future__ import annotations

import datetime as dt
import hmac
import ipaddress
import socket
import ssl
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from ldap3.core.results import (
    RESULT_AUTH_METHOD_NOT_SUPPORTED,
    RESULT_INVALID_CREDENTIALS,
    RESULT_NO_SUCH_OBJECT,
    RESULT_PROTOCOL_ERROR,
    RESULT_SIZE_LIMIT_EXCEEDED,
    RESULT_SUCCESS,
    RESULT_UNAVAILABLE_CRITICAL_EXTENSION,
)
from ldap3.protocol.rfc4511 import (
    LDAPDN,
    AttributeDescription,
    AttributeValue,
    BindResponse,
    LDAPMessage,
    LDAPString,
    MessageID,
    PartialAttribute,
    PartialAttributeList,
    ProtocolOp,
    ResultCode,
    SearchResultDone,
    SearchResultEntry,
    Vals,
)
from ldap3.utils.conv import escape_filter_chars
from pyasn1.codec.ber import encoder

_MAX_MESSAGE = 1024 * 1024
_SCOPE_NAMES = {0: "baseObject", 1: "singleLevel", 2: "wholeSubtree"}
_Attrs = dict[str, list[bytes]]


@dataclass
class LdapEntry:
    """Запись каталога. ``attributes`` можно менять между запросами."""

    dn: str
    attributes: _Attrs


@dataclass(frozen=True)
class BindEvent:
    connection_id: int
    dn: str
    result: int
    success: bool
    kind: str = "bind"


@dataclass(frozen=True)
class SearchEvent:
    connection_id: int
    bound_dn: str | None
    base: str
    scope: str
    filter: str
    attributes: tuple[str, ...]
    size_limit: int
    returned: int
    result: int
    kind: str = "search"


@dataclass(frozen=True)
class UnbindEvent:
    connection_id: int
    bound_dn: str | None
    kind: str = "unbind"


LdapEvent = BindEvent | SearchEvent | UnbindEvent


@dataclass
class Directory:
    """Пароли и записи, которые видит стаб. Общий объект можно менять на лету."""

    base_dn: str
    _passwords: dict[str, str] = field(default_factory=dict)
    _entries: list[LdapEntry] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def set_password(self, dn: str, password: str) -> None:
        with self._lock:
            self._passwords[dn.casefold()] = password

    def add_user(
        self,
        dn: str,
        password: str,
        *,
        sam: str,
        display_name: str,
        object_guid: bytes,
        member_of: tuple[str, ...] | list[str] = (),
        cn: str | None = None,
    ) -> LdapEntry:
        if len(object_guid) != 16:
            raise ValueError("object_guid must be 16 bytes")
        common_name = sam if cn is None else cn
        entry = LdapEntry(
            dn=dn,
            attributes={
                "distinguishedName": [dn.encode()],
                "sAMAccountName": [sam.encode()],
                "cn": [common_name.encode()],
                "displayName": [display_name.encode()],
                "objectGUID": [object_guid],
                "memberOf": [item.encode() for item in member_of],
                "objectClass": [b"user"],
            },
        )
        with self._lock:
            self._entries.append(entry)
            self._passwords[dn.casefold()] = password
        return entry

    def snapshot(self) -> tuple[str, dict[str, str], tuple[LdapEntry, ...]]:
        with self._lock:
            entries = tuple(
                LdapEntry(
                    entry.dn,
                    {name: list(values) for name, values in entry.attributes.items()},
                )
                for entry in self._entries
            )
            return self.base_dn, dict(self._passwords), entries


class LdapServer:
    """LDAPS на 127.0.0.1. Контекстный менеджер вызывает start и stop."""

    def __init__(
        self,
        directory: Directory,
        *,
        host: str = "127.0.0.1",
        certificate_host: str | None = None,
    ) -> None:
        self.directory = directory
        self.host = host
        self.certificate_host = host if certificate_host is None else certificate_host
        self._port: int | None = None
        self._ca_file: str | None = None
        self._unrelated_ca_file: str | None = None
        self._tmpdir: tempfile.TemporaryDirectory[str] | None = None
        self._context: ssl.SSLContext | None = None
        self._listen: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._handlers: list[threading.Thread] = []
        self._clients: list[socket.socket] = []
        self._stopping = threading.Event()
        self._lock = threading.Lock()
        self._accepted = 0
        self._tls_failures = 0
        self._events: list[LdapEvent] = []
        self._started = False

    def __enter__(self) -> LdapServer:
        self.start()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.stop()

    @property
    def port(self) -> int:
        if self._port is None:
            raise RuntimeError("LDAP server is not started")
        return self._port

    @property
    def url(self) -> str:
        return f"ldaps://{self.host}:{self.port}"

    @property
    def ca_file(self) -> str:
        if self._ca_file is None:
            raise RuntimeError("LDAP server is not started")
        return self._ca_file

    @property
    def unrelated_ca_file(self) -> str:
        """CA, которым сертификат сервера не подписан. Для E2-64."""

        if self._unrelated_ca_file is None:
            raise RuntimeError("LDAP server is not started")
        return self._unrelated_ca_file

    @property
    def accepted(self) -> int:
        with self._lock:
            return self._accepted

    @property
    def tls_failures(self) -> int:
        with self._lock:
            return self._tls_failures

    @property
    def events(self) -> tuple[LdapEvent, ...]:
        with self._lock:
            return tuple(self._events)

    def trace(self) -> tuple[str, ...]:
        """Порядок операций. Пароль bind в события не записывается."""

        lines: list[str] = []
        for event in self.events:
            if isinstance(event, BindEvent):
                state = "ok" if event.success else f"result={event.result}"
                lines.append(f"bind {state} dn={event.dn} connection={event.connection_id}")
            elif isinstance(event, SearchEvent):
                attrs = ",".join(event.attributes)
                lines.append(
                    "search "
                    f"base={event.base} scope={event.scope} filter={event.filter} "
                    f"attrs={attrs} bound={event.bound_dn} returned={event.returned} "
                    f"result={event.result} connection={event.connection_id}"
                )
            elif isinstance(event, UnbindEvent):
                lines.append(f"unbind bound={event.bound_dn} connection={event.connection_id}")
            else:
                raise RuntimeError(f"unknown LDAP event {type(event)!r}")
        return tuple(lines)

    def start(self) -> None:
        if self._started:
            raise RuntimeError("LDAP server is already started")
        self._stopping.clear()
        self._tmpdir = tempfile.TemporaryDirectory(prefix="dump-ldap-")
        try:
            root = Path(self._tmpdir.name)
            materials = _write_materials(root, self.certificate_host)
            self._ca_file = str(materials[0])
            self._unrelated_ca_file = str(materials[1])
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(certfile=materials[2], keyfile=materials[3])
            self._context = context
            listen = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listen.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listen.bind((self.host, 0))
            listen.listen(16)
            listen.settimeout(0.2)
            self._listen = listen
            self._port = int(listen.getsockname()[1])
            self._thread = threading.Thread(target=self._accept_loop, name="ldap-ldaps", daemon=True)
            self._thread.start()
            self._started = True
        except Exception:
            self.stop()
            raise

    def stop(self) -> None:
        self._stopping.set()
        listen = self._listen
        self._listen = None
        if listen is not None:
            _close_quietly(listen)
        with self._lock:
            clients = list(self._clients)
        for client in clients:
            _close_quietly(client)
        thread = self._thread
        self._thread = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=3)
        for handler in self._handlers:
            if handler is not threading.current_thread():
                handler.join(timeout=1)
        self._handlers.clear()
        if self._tmpdir is not None:
            self._tmpdir.cleanup()
            self._tmpdir = None
        self._ca_file = None
        self._unrelated_ca_file = None
        self._context = None
        self._port = None
        self._started = False

    def _accept_loop(self) -> None:
        listen = self._listen
        if listen is None:
            return
        while not self._stopping.is_set():
            try:
                client, _addr = listen.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with self._lock:
                self._accepted += 1
                connection_id = self._accepted
                self._clients.append(client)
            handler = threading.Thread(
                target=self._handle_client,
                args=(client, connection_id),
                name=f"ldap-{connection_id}",
                daemon=True,
            )
            self._handlers.append(handler)
            handler.start()

    def _handle_client(self, client: socket.socket, connection_id: int) -> None:
        context = self._context
        tls: ssl.SSLSocket | None = None
        try:
            if context is None:
                return
            try:
                tls = context.wrap_socket(client, server_side=True)
            except (ssl.SSLError, OSError):
                with self._lock:
                    self._tls_failures += 1
                return
            tls.settimeout(30)
            bound_dn: str | None = None
            buffer = b""
            while not self._stopping.is_set():
                try:
                    chunk = tls.recv(16384)
                except TimeoutError:
                    break
                except OSError:
                    break
                if not chunk:
                    break
                buffer += chunk
                if len(buffer) > _MAX_MESSAGE:
                    break
                while True:
                    size = _message_size(buffer)
                    if size == -1:
                        break
                    if size < 0 or size > _MAX_MESSAGE or len(buffer) < size:
                        if size < -1 or size > _MAX_MESSAGE:
                            return
                        break
                    raw = buffer[:size]
                    buffer = buffer[size:]
                    try:
                        message_id, tag, operation, critical = _parse_message(raw)
                        bound_dn, close = self._dispatch(
                            tls,
                            connection_id,
                            message_id,
                            tag,
                            operation,
                            critical,
                            bound_dn,
                        )
                    except (ValueError, IndexError):
                        return
                    if close:
                        return
        finally:
            if tls is not None:
                _close_quietly(tls)
            _close_quietly(client)
            with self._lock:
                if client in self._clients:
                    self._clients.remove(client)

    def _dispatch(
        self,
        tls: ssl.SSLSocket,
        connection_id: int,
        message_id: int,
        tag: int,
        operation: _Tlv,
        critical: bool,
        bound_dn: str | None,
    ) -> tuple[str | None, bool]:
        if tag == 0x60:
            return self._bind(tls, connection_id, message_id, operation, critical), False
        if tag == 0x63:
            self._search(tls, connection_id, message_id, operation, critical, bound_dn)
            return bound_dn, False
        if tag == 0x42:
            self._append(UnbindEvent(connection_id=connection_id, bound_dn=bound_dn))
            return None, True
        if tag == 0x50:
            return bound_dn, False
        return bound_dn, True

    def _bind(
        self,
        tls: ssl.SSLSocket,
        connection_id: int,
        message_id: int,
        operation: _Tlv,
        critical: bool,
    ) -> str | None:
        version = _ber_int(operation.children[0])
        dn = _text(operation.children[1].body)
        auth = operation.children[2]
        if critical:
            result = RESULT_UNAVAILABLE_CRITICAL_EXTENSION
            password = ""
        elif version != 3:
            result = RESULT_PROTOCOL_ERROR
            password = ""
        elif auth.tag != 0x80:
            result = RESULT_AUTH_METHOD_NOT_SUPPORTED
            password = ""
        else:
            password = _text(auth.body)
            result = self._check_password(dn, password)
        success = result == RESULT_SUCCESS
        self._append(
            BindEvent(
                connection_id=connection_id,
                dn=dn,
                result=result,
                success=success,
            )
        )
        _send(tls, _encode(message_id, "bindResponse", _ldap_result(BindResponse, result)))
        if success and dn:
            return dn
        return None

    def _check_password(self, dn: str, password: str) -> int:
        if password == "":
            return RESULT_INVALID_CREDENTIALS
        _base, passwords, _entries = self.directory.snapshot()
        expected = passwords.get(dn.casefold())
        if expected is None:
            return RESULT_INVALID_CREDENTIALS
        if hmac.compare_digest(expected.encode(), password.encode()):
            return RESULT_SUCCESS
        return RESULT_INVALID_CREDENTIALS

    def _search(
        self,
        tls: ssl.SSLSocket,
        connection_id: int,
        message_id: int,
        operation: _Tlv,
        critical: bool,
        bound_dn: str | None,
    ) -> None:
        base = _text(operation.children[0].body)
        scope_id = _ber_int(operation.children[1])
        scope = _SCOPE_NAMES.get(scope_id, str(scope_id))
        size_limit = _ber_int(operation.children[3])
        types_only = operation.children[5].body not in {b"", b"\x00"}
        attributes = tuple(_text(item.body) for item in operation.children[7].children)
        parsed_filter = _parse_filter(operation.children[6])
        filter_text = _filter_text(parsed_filter)
        if critical:
            result = RESULT_UNAVAILABLE_CRITICAL_EXTENSION
            returned: list[LdapEntry] = []
        elif scope_id not in _SCOPE_NAMES:
            result = RESULT_PROTOCOL_ERROR
            returned = []
        else:
            result, returned = _select_entries(
                self.directory.snapshot(),
                base,
                scope_id,
                parsed_filter,
                size_limit,
            )
        payloads = [
            _encode(message_id, "searchResEntry", _entry_message(entry, attributes, types_only))
            for entry in returned
        ]
        payloads.append(_encode(message_id, "searchResDone", _ldap_result(SearchResultDone, result)))
        _send(tls, b"".join(payloads))
        self._append(
            SearchEvent(
                connection_id=connection_id,
                bound_dn=bound_dn,
                base=base,
                scope=scope,
                filter=filter_text,
                attributes=attributes,
                size_limit=size_limit,
                returned=len(returned),
                result=result,
            )
        )

    def _append(self, event: LdapEvent) -> None:
        with self._lock:
            self._events.append(event)


def closed_port(host: str = "127.0.0.1") -> int:
    """Свободный порт, на котором сейчас никто не слушает."""

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def _write_materials(root: Path, certificate_host: str) -> tuple[Path, Path, Path, Path]:
    ca_key, ca_cert = _certificate_authority("dump-ldap-test-ca")
    other_cert = _certificate_authority("dump-ldap-unrelated-ca")[1]
    leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = dt.datetime.now(dt.timezone.utc)
    leaf = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, certificate_host)]))
        .issuer_name(ca_cert.subject)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=2))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(_subject_alt_name(certificate_host), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_encipherment=True,
                key_cert_sign=False,
                crl_sign=False,
                content_commitment=False,
                data_encipherment=False,
                key_agreement=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    ca_path = root / "ca.pem"
    unrelated_path = root / "unrelated-ca.pem"
    cert_path = root / "server.pem"
    key_path = root / "server.key"
    ca_pem = _pem_cert(ca_cert)
    ca_path.write_bytes(ca_pem)
    unrelated_path.write_bytes(_pem_cert(other_cert))
    cert_path.write_bytes(_pem_cert(leaf) + ca_pem)
    key_path.write_bytes(
        leaf_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    return ca_path, unrelated_path, cert_path, key_path


def _certificate_authority(common_name: str) -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = dt.datetime.now(dt.timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=2))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_cert_sign=True,
                crl_sign=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    return key, cert


def _subject_alt_name(host: str) -> x509.SubjectAlternativeName:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return x509.SubjectAlternativeName([x509.DNSName(host)])
    return x509.SubjectAlternativeName([x509.IPAddress(address)])


def _pem_cert(cert: x509.Certificate) -> bytes:
    return cert.public_bytes(serialization.Encoding.PEM)


def _ldap_result(cls: type[BindResponse] | type[SearchResultDone], code: int) -> BindResponse | SearchResultDone:
    result = cls()
    result["resultCode"] = ResultCode(code)
    result["matchedDN"] = LDAPDN("")
    result["diagnosticMessage"] = LDAPString("")
    return result


def _entry_message(entry: LdapEntry, requested: tuple[str, ...], types_only: bool) -> SearchResultEntry:
    message = SearchResultEntry()
    message["object"] = LDAPDN(entry.dn)
    partials = PartialAttributeList()
    index = 0
    for name, values in _selected(entry.attributes, requested):
        partial = PartialAttribute()
        partial["type"] = AttributeDescription(name)
        vals = Vals()
        if not types_only:
            for value_index, value in enumerate(values):
                vals.setComponentByPosition(value_index, AttributeValue(value))
        partial["vals"] = vals
        partials.setComponentByPosition(index, partial)
        index += 1
    message["attributes"] = partials
    return message


def _selected(stored: _Attrs, requested: tuple[str, ...]) -> list[tuple[str, list[bytes]]]:
    if not requested or any(item == "*" for item in requested):
        return [(name, list(values)) for name, values in stored.items()]
    chosen: list[tuple[str, list[bytes]]] = []
    folded = {name.casefold(): values for name, values in stored.items()}
    for item in requested:
        if item in {"*", "+", "1.1"}:
            continue
        values = folded.get(item.casefold())
        if values is not None:
            chosen.append((item, list(values)))
    return chosen


def _select_entries(
    snapshot: tuple[str, dict[str, str], tuple[LdapEntry, ...]],
    base: str,
    scope: int,
    filter_node: _Filter,
    size_limit: int,
) -> tuple[int, list[LdapEntry]]:
    base_dn, _passwords, entries = snapshot
    if scope == 0 and _rdns(base) == ():
        candidates = [_root_entry(base_dn)]
    elif not _base_exists(base, base_dn, entries):
        return RESULT_NO_SUCH_OBJECT, []
    elif scope == 0:
        candidates = [entry for entry in entries if _rdns(entry.dn) == _rdns(base)]
    elif scope == 1:
        parent = _rdns(base)
        candidates = [
            entry
            for entry in entries
            if len(_rdns(entry.dn)) == len(parent) + 1 and _rdns(entry.dn)[1:] == parent
        ]
    else:
        candidates = [entry for entry in entries if _under(entry.dn, base)]
    matched = [entry for entry in candidates if _match(entry, filter_node)]
    if size_limit > 0 and len(matched) > size_limit:
        return RESULT_SIZE_LIMIT_EXCEEDED, matched[:size_limit]
    return RESULT_SUCCESS, matched


def _root_entry(base_dn: str) -> LdapEntry:
    return LdapEntry(
        "",
        {
            "namingContexts": [base_dn.encode()],
            "supportedLDAPVersion": [b"3"],
            "objectClass": [b"top"],
        },
    )


def _base_exists(base: str, base_dn: str, entries: tuple[LdapEntry, ...]) -> bool:
    if _rdns(base) == ():
        return True
    if _rdns(base) == _rdns(base_dn) or _under(base_dn, base):
        return True
    return any(_under(entry.dn, base) or _rdns(entry.dn) == _rdns(base) for entry in entries)


def _under(dn: str, base: str) -> bool:
    entry = _rdns(dn)
    parent = _rdns(base)
    if not parent:
        return True
    if len(entry) < len(parent):
        return False
    return entry[-len(parent) :] == parent


def _rdns(dn: str) -> tuple[str, ...]:
    if dn == "":
        return ()
    parts: list[str] = []
    current: list[str] = []
    escaped = False
    for char in dn:
        if escaped:
            current.append(char)
            escaped = False
            continue
        if char == "\\":
            current.append(char)
            escaped = True
            continue
        if char == ",":
            parts.append("".join(current).strip().casefold())
            current = []
            continue
        current.append(char)
    parts.append("".join(current).strip().casefold())
    return tuple(parts)


@dataclass(frozen=True)
class _Tlv:
    tag: int
    body: bytes
    children: tuple[_Tlv, ...]


@dataclass(frozen=True)
class _Filter:
    kind: str
    name: str = ""
    value: bytes = b""
    children: tuple[_Filter, ...] = ()
    pieces: tuple[tuple[str, bytes], ...] = ()


def _match(entry: LdapEntry, node: _Filter) -> bool:
    if node.kind == "and":
        return bool(node.children) and all(_match(entry, child) for child in node.children)
    if node.kind == "or":
        return any(_match(entry, child) for child in node.children)
    if node.kind == "not":
        return not _match(entry, node.children[0])
    if node.kind == "equality":
        return _equality(entry, node.name, node.value)
    if node.kind == "present":
        return bool(_values(entry, node.name))
    if node.kind == "substring":
        return _substring(entry, node)
    if node.kind in {"greaterOrEqual", "lessOrEqual", "approx", "extensible"}:
        return False
    raise RuntimeError(f"unsupported LDAP filter {node.kind}")


def _equality(entry: LdapEntry, name: str, raw: bytes) -> bool:
    values = _values(entry, name)
    if not values:
        return False
    if name.casefold() == "objectguid":
        return any(raw == value for value in values)
    try:
        folded = raw.decode("utf-8").casefold()
    except UnicodeDecodeError:
        return any(raw == value for value in values)
    for value in values:
        try:
            if value.decode("utf-8").casefold() == folded:
                return True
        except UnicodeDecodeError:
            continue
    return False


def _substring(entry: LdapEntry, node: _Filter) -> bool:
    values = _values(entry, node.name)
    pieces = [(kind, _text(raw).casefold()) for kind, raw in node.pieces]
    for value in values:
        try:
            text = value.decode("utf-8").casefold()
        except UnicodeDecodeError:
            continue
        if _substring_pieces(text, pieces):
            return True
    return False


def _substring_pieces(text: str, pieces: list[tuple[str, str]]) -> bool:
    position = 0
    for kind, piece in pieces:
        if kind == "initial":
            if not text.startswith(piece):
                return False
            position = len(piece)
        elif kind == "any":
            found = text.find(piece, position)
            if found < 0:
                return False
            position = found + len(piece)
        elif kind == "final":
            start = len(text) - len(piece)
            if start < position or not text.endswith(piece):
                return False
            position = len(text)
        else:
            return False
    return True


def _values(entry: LdapEntry, name: str) -> list[bytes]:
    for key, values in entry.attributes.items():
        if key.casefold() == name.casefold():
            return values
    return []


def _filter_text(node: _Filter) -> str:
    if node.kind == "and":
        return "(&" + "".join(_filter_text(child) for child in node.children) + ")"
    if node.kind == "or":
        return "(|" + "".join(_filter_text(child) for child in node.children) + ")"
    if node.kind == "not":
        return f"(!{_filter_text(node.children[0])})"
    if node.kind == "equality":
        return _assertion_text(node, "=")
    if node.kind == "greaterOrEqual":
        return _assertion_text(node, ">=")
    if node.kind == "lessOrEqual":
        return _assertion_text(node, "<=")
    if node.kind == "approx":
        return _assertion_text(node, "~=")
    if node.kind == "present":
        return f"({node.name}=*)"
    if node.kind == "substring":
        return _substring_text(node)
    if node.kind == "extensible":
        return "(extensibleMatch)"
    raise RuntimeError(f"unsupported LDAP filter {node.kind}")


def _assertion_text(node: _Filter, operator: str) -> str:
    return f"({node.name}{operator}{escape_filter_chars(_text(node.value))})"


def _substring_text(node: _Filter) -> str:
    body = ""
    for kind, raw in node.pieces:
        piece = escape_filter_chars(_text(raw))
        if kind == "initial":
            body += f"{piece}*"
        elif kind == "any":
            if not body.endswith("*"):
                body += "*"
            body += f"{piece}*"
        elif kind == "final":
            if not body.endswith("*"):
                body += "*"
            body += piece
    return f"({node.name}={body})"


def _parse_message(raw: bytes) -> tuple[int, int, _Tlv, bool]:
    """Свой разбор BER запроса.

    pyasn1 не декодирует AND/OR в том виде, в каком их кодирует ldap3.
    """

    items = _read_tlvs(raw)
    if len(items) != 1 or items[0].tag != 0x30 or len(items[0].children) < 2:
        raise ValueError("not an LDAP message")
    message = items[0]
    critical = False
    if len(message.children) >= 3:
        critical = _control_is_critical(message.children[2])
    return _ber_int(message.children[0]), message.children[1].tag, message.children[1], critical


def _parse_filter(node: _Tlv) -> _Filter:
    number = node.tag & 0x1F
    if number == 0:
        return _Filter("and", children=tuple(_parse_filter(child) for child in node.children))
    if number == 1:
        return _Filter("or", children=tuple(_parse_filter(child) for child in node.children))
    if number == 2:
        return _Filter("not", children=(_parse_filter(node.children[0]),))
    if number in {3, 5, 6, 8}:
        kinds = {3: "equality", 5: "greaterOrEqual", 6: "lessOrEqual", 8: "approx"}
        return _Filter(kinds[number], name=_text(node.children[0].body), value=node.children[1].body)
    if number == 7:
        return _Filter("present", name=_text(node.body))
    if number == 4:
        pieces: list[tuple[str, bytes]] = []
        labels = {0: "initial", 1: "any", 2: "final"}
        for part in node.children[1].children:
            label = labels.get(part.tag & 0x1F)
            if label is None:
                raise ValueError("bad substring filter")
            pieces.append((label, part.body))
        return _Filter("substring", name=_text(node.children[0].body), pieces=tuple(pieces))
    if number == 9:
        return _Filter("extensible")
    raise ValueError(f"bad LDAP filter tag {node.tag:#x}")


def _control_is_critical(node: _Tlv) -> bool:
    for control in node.children:
        for part in control.children:
            if part.tag == 0x01 and part.body not in {b"", b"\x00"}:
                return True
    return False


def _read_tlvs(data: bytes) -> tuple[_Tlv, ...]:
    items: list[_Tlv] = []
    offset = 0
    while offset < len(data):
        if offset + 2 > len(data):
            raise ValueError("truncated LDAP tag")
        tag = data[offset]
        length_byte = data[offset + 1]
        if length_byte <= 127:
            length = length_byte
            header = 2
        else:
            count = length_byte - 128
            if count == 0 or count > 4 or offset + 2 + count > len(data):
                raise ValueError("bad LDAP length")
            length = int.from_bytes(data[offset + 2 : offset + 2 + count], "big")
            header = 2 + count
        end = offset + header + length
        if end > len(data):
            raise ValueError("truncated LDAP value")
        body = data[offset + header : end]
        children = _read_tlvs(body) if tag & 0x20 else ()
        items.append(_Tlv(tag, body, children))
        offset = end
    return tuple(items)


def _ber_int(node: _Tlv) -> int:
    if not node.body:
        raise ValueError("empty LDAP integer")
    return int.from_bytes(node.body, "big", signed=True)


def _text(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _encode(message_id: int, op_name: str, operation: object) -> bytes:
    message = LDAPMessage()
    message["messageID"] = MessageID(message_id)
    message["protocolOp"] = ProtocolOp().setComponentByName(op_name, operation)
    encoded = encoder.encode(message)
    if isinstance(encoded, bytes):
        return encoded
    return bytes(encoded)


def _send(tls: ssl.SSLSocket, payload: bytes) -> None:
    view = memoryview(payload)
    while view:
        sent = tls.send(view)
        if sent <= 0:
            raise OSError("LDAP response was not sent")
        view = view[sent:]


def _message_size(data: bytes) -> int:
    if len(data) < 2:
        return -1
    if data[0] != 0x30:
        return -2
    if data[1] <= 127:
        return data[1] + 2
    length_octets = data[1] - 128
    if length_octets == 0 or length_octets > 4:
        return -2
    if len(data) < 2 + length_octets:
        return -1
    value_length = int.from_bytes(data[2 : 2 + length_octets], "big")
    return value_length + 2 + length_octets


def _close_quietly(sock: socket.socket) -> None:
    try:
        sock.close()
    except OSError:
        return
