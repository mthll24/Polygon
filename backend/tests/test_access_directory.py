"""Каталог LDAPS: неверный пароль, фильтр, группы и порядок bind."""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from app.auth.directory import (
    AmbiguousDirectory,
    DirectoryUnavailable,
    DirectoryUser,
    InvalidCredentials,
    NotInGroup,
    authenticate,
)

from tests.support.ldap_server import BindEvent, Directory, LdapServer, SearchEvent, UnbindEvent

BASE_DN = "dc=example,dc=test"
BIND_DN = "cn=svc,dc=example,dc=test"
BIND_PASSWORD = "svc-secret"
USERS_GROUP = "cn=platform-users,ou=groups,dc=example,dc=test"
ADMINS_GROUP = "cn=platform-admins,ou=groups,dc=example,dc=test"
USER_FILTER = "(sAMAccountName={username})"
ALICE_DN = "cn=alice,ou=people,dc=example,dc=test"
ALICE_PASSWORD = "alice-secret"
_DIRECTORY_SOURCE = Path(__file__).resolve().parents[1] / "app" / "auth" / "directory.py"


@pytest.fixture
def catalog() -> Directory:
    directory = Directory(BASE_DN)
    directory.set_password(BIND_DN, BIND_PASSWORD)
    return directory


@pytest.fixture
def ldap(catalog: Directory) -> Iterator[LdapServer]:
    with LdapServer(catalog) as server:
        yield server


def _trust(
    monkeypatch: pytest.MonkeyPatch,
    server: LdapServer,
    ca_file: str | None = None,
) -> None:
    monkeypatch.setenv("AD_URL", server.url)
    monkeypatch.setenv("AD_BASE_DN", BASE_DN)
    monkeypatch.setenv("AD_BIND_DN", BIND_DN)
    monkeypatch.setenv("AD_BIND_PASSWORD", BIND_PASSWORD)
    monkeypatch.setenv("AD_USERS_GROUP", USERS_GROUP)
    monkeypatch.setenv("AD_ADMINS_GROUP", ADMINS_GROUP)
    monkeypatch.setenv("AD_USER_FILTER", USER_FILTER)
    monkeypatch.setenv("SSL_CERT_FILE", server.ca_file if ca_file is None else ca_file)


def _add_user(
    catalog: Directory,
    dn: str,
    *,
    sam: str,
    password: str = ALICE_PASSWORD,
    display_name: str = "Алиса",
    member_of: tuple[str, ...] = (),
    object_guid: uuid.UUID | None = None,
) -> uuid.UUID:
    guid = uuid.uuid4() if object_guid is None else object_guid
    catalog.add_user(
        dn,
        password,
        sam=sam,
        display_name=display_name,
        object_guid=guid.bytes_le,
        member_of=member_of,
    )
    return guid


def _steps(server: LdapServer) -> tuple[BindEvent | SearchEvent, ...]:
    return tuple(event for event in server.events if not isinstance(event, UnbindEvent))


def test_e2_17(monkeypatch: pytest.MonkeyPatch, catalog: Directory, ldap: LdapServer) -> None:
    password = "wrong-password-e2-17"
    _add_user(catalog, ALICE_DN, sam="alice", member_of=(USERS_GROUP,))
    _trust(monkeypatch, ldap)

    with pytest.raises(InvalidCredentials):
        authenticate("alice", password)

    steps = _steps(ldap)
    assert [type(step) for step in steps] == [BindEvent, SearchEvent, BindEvent]
    service_bind, search, user_bind = steps
    assert isinstance(service_bind, BindEvent)
    assert service_bind.success is True
    assert service_bind.dn == BIND_DN
    assert isinstance(search, SearchEvent)
    assert search.returned == 1
    assert isinstance(user_bind, BindEvent)
    assert user_bind.success is False
    assert user_bind.result == 49
    assert user_bind.dn == ALICE_DN
    assert all(not isinstance(step, SearchEvent) or step.bound_dn != ALICE_DN for step in steps)
    trace = "\n".join(ldap.trace())
    assert password not in trace
    assert BIND_PASSWORD not in trace
    assert USER_FILTER not in trace


def test_e2_19(monkeypatch: pytest.MonkeyPatch, catalog: Directory, ldap: LdapServer) -> None:
    _add_user(catalog, ALICE_DN, sam="alice", member_of=(USERS_GROUP,))
    _trust(monkeypatch, ldap)

    with pytest.raises(InvalidCredentials):
        authenticate("nobody", ALICE_PASSWORD)

    steps = _steps(ldap)
    assert [type(step) for step in steps] == [BindEvent, SearchEvent]
    search = steps[1]
    assert isinstance(search, SearchEvent)
    assert search.returned == 0
    assert search.result == 0
    binds = [step for step in steps if isinstance(step, BindEvent)]
    assert len(binds) == 1
    assert binds[0].dn == BIND_DN
    assert binds[0].success is True


def test_e2_20(monkeypatch: pytest.MonkeyPatch, catalog: Directory, ldap: LdapServer) -> None:
    _add_user(catalog, ALICE_DN, sam="alice", member_of=(USERS_GROUP,))
    _add_user(
        catalog,
        "cn=alice2,ou=people,dc=example,dc=test",
        sam="alice",
        member_of=(USERS_GROUP,),
    )
    _trust(monkeypatch, ldap)

    with pytest.raises(AmbiguousDirectory):
        authenticate("alice", ALICE_PASSWORD)

    steps = _steps(ldap)
    assert [type(step) for step in steps] == [BindEvent, SearchEvent]
    search = steps[1]
    assert isinstance(search, SearchEvent)
    assert search.returned == 2
    assert search.size_limit == 2
    assert search.scope == "wholeSubtree"
    binds = [step for step in ldap.events if isinstance(step, BindEvent)]
    assert [step.dn for step in binds] == [BIND_DN]


def test_e2_23(monkeypatch: pytest.MonkeyPatch, ldap: LdapServer) -> None:
    username = "a)(objectClass=*"
    _trust(monkeypatch, ldap)

    with pytest.raises(InvalidCredentials):
        authenticate(username, "injection-secret")

    searches = [step for step in _steps(ldap) if isinstance(step, SearchEvent)]
    assert len(searches) == 1
    assert "(objectClass=*" not in searches[0].filter
    assert searches[0].filter == r"(sAMAccountName=a\29\28objectClass=\2a)"


def test_e2_24(monkeypatch: pytest.MonkeyPatch, catalog: Directory, ldap: LdapServer) -> None:
    _add_user(
        catalog,
        ALICE_DN,
        sam="alice",
        member_of=("cn=other,ou=groups,dc=example,dc=test",),
    )
    _trust(monkeypatch, ldap)

    with pytest.raises(NotInGroup):
        authenticate("alice", ALICE_PASSWORD)

    steps = _steps(ldap)
    assert [type(step) for step in steps] == [BindEvent, SearchEvent, BindEvent, SearchEvent]
    user_bind = steps[2]
    groups = steps[3]
    assert isinstance(user_bind, BindEvent)
    assert user_bind.success is True
    assert user_bind.dn == ALICE_DN
    assert isinstance(groups, SearchEvent)
    assert groups.bound_dn == BIND_DN
    assert "memberOf" in groups.attributes
    trace = "\n".join(ldap.trace())
    assert ALICE_PASSWORD not in trace
    assert USER_FILTER not in trace


def test_e2_54(monkeypatch: pytest.MonkeyPatch, catalog: Directory, ldap: LdapServer) -> None:
    mixed = "CN=Platform-Users,OU=Groups,DC=Example,DC=Test"
    assert mixed != USERS_GROUP
    assert mixed.casefold() == USERS_GROUP.casefold()
    guid = _add_user(catalog, ALICE_DN, sam="alice", member_of=(mixed,))
    _trust(monkeypatch, ldap)

    user = authenticate("alice", ALICE_PASSWORD)

    assert isinstance(user, DirectoryUser)
    assert user.dn == ALICE_DN
    assert user.object_guid == str(guid)
    assert user.display_name == "Алиса"
    assert user.is_user is True
    assert user.is_admin is False


def test_e2_55(monkeypatch: pytest.MonkeyPatch, catalog: Directory, ldap: LdapServer) -> None:
    nested = "cn=platform-users-child,ou=groups,dc=example,dc=test"
    assert nested.casefold() != USERS_GROUP.casefold()
    assert nested.casefold() != ADMINS_GROUP.casefold()
    _add_user(catalog, ALICE_DN, sam="alice", member_of=(nested,))
    _trust(monkeypatch, ldap)

    with pytest.raises(NotInGroup):
        authenticate("alice", ALICE_PASSWORD)


def test_e2_61(monkeypatch: pytest.MonkeyPatch, catalog: Directory, ldap: LdapServer) -> None:
    sam = "a*lice"
    guid = _add_user(catalog, ALICE_DN, sam=sam, display_name="Алиса", member_of=(USERS_GROUP,))
    _trust(monkeypatch, ldap)

    user = authenticate(sam, ALICE_PASSWORD)

    assert user.object_guid == str(guid)
    assert user.is_user is True
    assert user.is_admin is False
    steps = _steps(ldap)
    assert len(steps) == 4
    service_bind, search_user, user_bind, search_groups = steps
    assert isinstance(service_bind, BindEvent)
    assert service_bind.success is True
    assert service_bind.dn == BIND_DN
    assert isinstance(search_user, SearchEvent)
    assert search_user.base == BASE_DN
    assert search_user.scope == "wholeSubtree"
    assert search_user.size_limit == 2
    assert search_user.filter == r"(sAMAccountName=a\2alice)"
    assert search_user.bound_dn == BIND_DN
    assert search_user.connection_id == service_bind.connection_id
    assert search_user.returned == 1
    assert isinstance(user_bind, BindEvent)
    assert user_bind.success is True
    assert user_bind.dn == ALICE_DN
    assert user_bind.connection_id != service_bind.connection_id
    assert isinstance(search_groups, SearchEvent)
    assert search_groups.scope == "baseObject"
    assert search_groups.base.casefold() == ALICE_DN.casefold()
    assert any(name.casefold() == "memberof" for name in search_groups.attributes)
    assert search_groups.bound_dn == BIND_DN
    assert search_groups.connection_id == service_bind.connection_id
    assert ldap.accepted == 2


def test_e2_64(monkeypatch: pytest.MonkeyPatch, catalog: Directory, ldap: LdapServer) -> None:
    source = _DIRECTORY_SOURCE.read_text(encoding="utf-8")
    assert "CERT_REQUIRED" in source
    assert "CERT_NONE" not in source
    _add_user(catalog, ALICE_DN, sam="alice", member_of=(USERS_GROUP,))
    _trust(monkeypatch, ldap, ca_file=ldap.unrelated_ca_file)

    with pytest.raises(DirectoryUnavailable):
        authenticate("alice", ALICE_PASSWORD)

    deadline = time.monotonic() + 2
    while ldap.tls_failures < 1 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert ldap.accepted >= 1
    assert ldap.tls_failures >= 1
    assert not any(isinstance(event, BindEvent) for event in ldap.events)
