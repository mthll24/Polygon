import pytest
from app.runtime.failures import AppFailed
from app.runtime.tls_certificates import MAX_BYTES, parse_pem, public, update_config
from app.runtime.tls_profiles import check_conflicts

from tests.support.tls_lab import issue, pem


def test_multiple_and_replace():
    one, two = pem(issue()), pem(issue("second"))
    config = update_config({"keep": [], "profile": "go", "pem": one + two}, None)
    items = public(config["certificates"])
    assert len(items) == 2 and all("pem" not in c for c in items)
    change = {"keep": [items[0]["fingerprint"]], "profile": "manual", "pem": ""}
    assert update_config(change, config)["certificates"] == parse_pem(one)
    with pytest.raises(AppFailed):
        update_config(change, None)
    assert update_config(None, config) is None


def test_exact_limits():
    bundle = "".join(pem(issue()) for _ in range(16))
    assert len(parse_pem(bundle.ljust(MAX_BYTES))) == 16
    for invalid in [bundle + pem(issue()), bundle.ljust(MAX_BYTES + 1)]:
        with pytest.raises(AppFailed):
            parse_pem(invalid)


def test_invalid_input():
    valid = pem(issue())
    for item in [
        None,
        "",
        "x",
        valid + valid,
        valid + "unknown",
        "junk" + valid,
        valid + "\x00",
        "-----BEGIN PRIVATE KEY-----",
        valid.replace("MI", "!!", 1),
        pem(issue(expired=True)),
        pem(issue(ca=False)),
        pem(issue(signs=False)),
    ]:
        with pytest.raises(AppFailed) as info:
            parse_pem(item)
        assert info.value.status_code == 422


@pytest.mark.parametrize(
    ("profile", "name"),
    [
        ("node", "NODE_EXTRA_CA_CERTS"),
        ("requests", "REQUESTS_CA_BUNDLE"),
        ("httpx", "SSL_CERT_DIR"),
        ("java", "JAVA_TOOL_OPTIONS"),
        ("go", "SSL_CERT_FILE"),
        ("dotnet", "SSL_CERT_FILE"),
    ],
)
def test_env_conflicts(profile, name):
    with pytest.raises(AppFailed) as info:
        check_conflicts(profile, {name: "hidden"})
    assert name in info.value.message and "hidden" not in info.value.message
    check_conflicts("manual", {name: "custom"})
