"""Вход через LDAPS: служебный поиск записи и простой bind пользователя."""

from __future__ import annotations

import os
import ssl
import uuid
from dataclasses import dataclass

import ldap3
from ldap3.abstract.attribute import Attribute
from ldap3.abstract.entry import Entry
from ldap3.core.exceptions import LDAPException, LDAPKeyError
from ldap3.core.results import RESULT_SIZE_LIMIT_EXCEEDED, RESULT_SUCCESS
from ldap3.utils.conv import escape_filter_chars

_TIMEOUT_SECONDS = 5
_USERNAME_PLACEHOLDER = "{username}"
_USER_ATTRIBUTES = ["distinguishedName", "objectGUID", "displayName", "mail"]


class DirectoryUnavailable(Exception):
    """Сеть, TLS, таймаут, служебный bind или ответ каталога."""


class AmbiguousDirectory(Exception):
    """Фильтр нашёл больше одной записи."""


class InvalidCredentials(Exception):
    """Запись не найдена или пароль пользователя отклонён."""


@dataclass(frozen=True, slots=True)
class DirectoryUser:
    """Запись каталога после успешного bind. Роль у каталога не читается."""

    dn: str
    object_guid: str
    display_name: str
    mail: str | None = None


def authenticate(username: str, password: str) -> DirectoryUser:
    """Найти учётную запись и проверить пароль простым bind.

    Пароль считается непустым: пустое значение отсекает служба входа до вызова.
    В фильтре ожидается ровно одно ``{username}``; иначе соединение не открывается.
    """

    url = _setting("AD_URL")
    base_dn = _setting("AD_BASE_DN")
    bind_dn = _setting("AD_BIND_DN")
    bind_password = _setting("AD_BIND_PASSWORD")
    ldap_filter = _user_filter(_setting("AD_USER_FILTER"), username)

    try:
        server = _server(url)
    except (LDAPException, OSError) as exc:
        raise DirectoryUnavailable from exc

    service = _connection(server, bind_dn, bind_password)
    user_connection: ldap3.Connection | None = None
    try:
        _open(service)
        if not _bind(service):
            raise DirectoryUnavailable
        found = _search(
            service,
            base=base_dn,
            ldap_filter=ldap_filter,
            scope=ldap3.SUBTREE,
            attributes=_USER_ATTRIBUTES,
            size_limit=2,
        )
        if len(found) == 0:
            raise InvalidCredentials
        entry = found[0]
        dn = _dn(entry)
        object_guid = _object_guid(entry)
        display_name = _display_name(entry, username)

        user_connection = _connection(server, dn, password)
        _open(user_connection)
        if not _bind(user_connection):
            raise InvalidCredentials
        attribute = _attribute(entry, "mail")
        mail = attribute.value if attribute is not None else None
        if isinstance(mail, list):
            mail = mail[0] if mail else None
        if isinstance(mail, bytes):
            mail = mail.decode("utf-8", errors="replace")
        return DirectoryUser(dn=dn, object_guid=object_guid, display_name=display_name,
                             mail=mail if isinstance(mail, str) else None)
    finally:
        _close(user_connection)
        _close(service)


def _setting(name: str) -> str:
    value = os.environ.get(name)
    if value is None:
        raise DirectoryUnavailable
    text = value.strip()
    if text == "":
        raise DirectoryUnavailable
    return text


def _user_filter(template: str, username: str) -> str:
    if template.count(_USERNAME_PLACEHOLDER) != 1:
        raise DirectoryUnavailable
    escaped = escape_filter_chars(username)
    return template.replace(_USERNAME_PLACEHOLDER, escaped, 1)


def _server(url: str) -> ldap3.Server:
    if not url.lower().startswith("ldaps://"):
        raise DirectoryUnavailable
    return ldap3.Server(
        url,
        use_ssl=True,
        tls=ldap3.Tls(validate=ssl.CERT_REQUIRED),
        get_info=ldap3.NONE,
        connect_timeout=_TIMEOUT_SECONDS,
    )


def _connection(server: ldap3.Server, user: str, password: str) -> ldap3.Connection:
    return ldap3.Connection(
        server,
        user=user,
        password=password,
        authentication=ldap3.SIMPLE,
        auto_bind=ldap3.AUTO_BIND_NONE,
        client_strategy=ldap3.SYNC,
        auto_referrals=False,
        auto_escape=False,
        check_names=False,
        raise_exceptions=False,
        receive_timeout=_TIMEOUT_SECONDS,
        lazy=False,
        version=3,
    )


def _open(connection: ldap3.Connection) -> None:
    try:
        connection.open(read_server_info=False)
    except (LDAPException, OSError) as exc:
        raise DirectoryUnavailable from exc
    if connection.closed:
        raise DirectoryUnavailable


def _bind(connection: ldap3.Connection) -> bool:
    try:
        return bool(connection.bind(read_server_info=False))
    except (LDAPException, OSError) as exc:
        raise DirectoryUnavailable from exc


def _search(
    connection: ldap3.Connection,
    *,
    base: str,
    ldap_filter: str,
    scope: str,
    attributes: list[str],
    size_limit: int,
) -> list[Entry]:
    """Поиск с пределом выборки. Больше одной записи — ``AmbiguousDirectory``."""

    try:
        connection.search(
            search_base=base,
            search_filter=ldap_filter,
            search_scope=scope,
            attributes=attributes,
            size_limit=size_limit,
            time_limit=_TIMEOUT_SECONDS,
            auto_escape=False,
        )
        found = list(connection.entries)
    except (LDAPException, OSError) as exc:
        raise DirectoryUnavailable from exc
    code = _result_code(connection)
    if code == RESULT_SIZE_LIMIT_EXCEEDED:
        raise AmbiguousDirectory
    if code != RESULT_SUCCESS:
        raise DirectoryUnavailable
    if len(found) > 1:
        raise AmbiguousDirectory
    return found


def _result_code(connection: ldap3.Connection) -> int | None:
    result = connection.result
    if not isinstance(result, dict):
        return None
    code = result.get("result")
    if isinstance(code, int):
        return code
    return None


def _close(connection: ldap3.Connection | None) -> None:
    if connection is None:
        return
    try:
        if connection.closed:
            sock = connection.socket
            if sock is not None:
                sock.close()
            return
        connection.unbind()
    except (LDAPException, OSError):
        return


def _attribute(entry: Entry, name: str) -> Attribute | None:
    try:
        return entry[name]
    except LDAPKeyError:
        return None


def _dn(entry: Entry) -> str:
    attribute = _attribute(entry, "distinguishedName")
    if attribute is not None:
        value = attribute.value
        if isinstance(value, list):
            value = value[0] if value else ""
        if isinstance(value, bytes):
            value = value.decode("utf-8")
        if isinstance(value, str) and value != "":
            return value
    dn = entry.entry_dn
    if not isinstance(dn, str) or dn == "":
        raise DirectoryUnavailable
    return dn


def _object_guid(entry: Entry) -> str:
    attribute = _attribute(entry, "objectGUID")
    if attribute is None or not attribute.raw_values:
        raise DirectoryUnavailable
    raw = attribute.raw_values[0]
    try:
        parsed = uuid.UUID(bytes_le=raw)
    except (ValueError, TypeError) as exc:
        raise DirectoryUnavailable from exc
    return str(parsed)


def _display_name(entry: Entry, username: str) -> str:
    attribute = _attribute(entry, "displayName")
    if attribute is None:
        return username
    value = attribute.value
    if isinstance(value, list):
        value = value[0] if value else ""
    if isinstance(value, bytes):
        value = value.decode("utf-8")
    if not isinstance(value, str) or value == "":
        return username
    return value
