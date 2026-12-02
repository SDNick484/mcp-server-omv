"""The redactor every OMV result passes through (``client.redact``), and that ``OmvClient.call`` applies it.

Defense in depth behind the policy's sensitive-read denials: whatever a call returns, for every origin, the value
of a secret-looking key is ``"[redacted]"``, an empty value stays empty, and nothing else changes shape.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from omv_mcp.client import REDACTED, OmvClient, is_secret_key, redact
from omv_mcp.config import Settings
from omv_mcp.policy import Origin, Permit


@pytest.mark.parametrize(
    "key",
    [
        "password",
        "passwd",
        "pass",
        "secret",
        "psk",
        "wpapsk",
        "bindpw",
        "privatekey",
        "token",
        "apikey",
        "rootpassword",  # ends in password
        "smtppassword",
        "clientsecret",  # ends in secret
        "sharedsecret",
        "PASSWORD",
        "Password",
        "WpaPsk",
        "BindPW",
        "ApiKey",
        "Client_Secret",
    ],
)
def test_secret_keys(key):
    assert is_secret_key(key)
    assert redact({key: "hunter2"}) == {key: REDACTED}


@pytest.mark.parametrize(
    "key",
    [
        "passwordauthentication",  # SSH: a boolean setting
        "PasswordAuthentication",
        "nullpasswords",  # SMB: a boolean setting
        "passthrough",
        "secretary",
        "tokens",
        "username",
        "comment",
        "pubkeyauthentication",
        "keyfile",
        "uuid",
    ],
)
def test_keys_that_only_look_close_are_kept(key):
    assert not is_secret_key(key)
    assert redact({key: "value"}) == {key: "value"}


def test_a_non_string_key_is_not_a_secret():
    assert not is_secret_key(7)
    assert not is_secret_key(None)


def test_nested_objects_and_lists():
    result = {
        "total": 2,
        "data": [
            {"name": "backup", "username": "alex", "password": "s3cret", "options": {"psk": "x", "port": 873}},
            {"name": "media", "users": [{"name": "sam", "Password": "y"}, {"name": "jordan", "password": ""}]},
        ],
        "wireless": [[{"wpapsk": "passphrase", "ssid": "example"}]],
    }
    assert redact(result) == {
        "total": 2,
        "data": [
            {"name": "backup", "username": "alex", "password": REDACTED, "options": {"psk": REDACTED, "port": 873}},
            {"name": "media", "users": [{"name": "sam", "Password": REDACTED}, {"name": "jordan", "password": ""}]},
        ],
        "wireless": [[{"wpapsk": REDACTED, "ssid": "example"}]],
    }


@pytest.mark.parametrize("empty", ["", None, [], {}])
def test_empty_values_stay_empty(empty):
    assert redact({"password": empty}) == {"password": empty}
    assert redact([{"secret": empty}]) == [{"secret": empty}]


@pytest.mark.parametrize("value", ["x", 0, 1, False, True, 1.5, ["a"], {"a": 1}, " "])
def test_any_other_value_under_a_secret_key_is_redacted(value):
    assert redact({"token": value}) == {"token": REDACTED}


def test_a_boolean_setting_named_like_a_password_option_is_kept():
    ssh = {"enable": True, "port": 22, "passwordauthentication": False, "pubkeyauthentication": True}
    assert redact(ssh) == ssh


@pytest.mark.parametrize("value", [None, True, 0, 3.5, "password", "/tmp/bgstatusAbC123", []])
def test_scalars_and_empty_containers_pass_through(value):
    assert redact(value) == value


def test_the_input_is_not_changed_and_order_is_kept():
    value = {"b": 1, "password": "x", "a": [{"secret": "y", "z": 2}], "c": {"token": "t"}}
    before = copy.deepcopy(value)
    out = redact(value)
    assert value == before
    assert list(out) == ["b", "password", "a", "c"]
    assert list(out["a"][0]) == ["secret", "z"]


def test_without_secrets_the_result_is_equal():
    value: dict[str, Any] = {
        "total": 1,
        "data": [{"devicefile": "/dev/sda", "size": "4000787030016", "smart": {"temp": 31, "ok": True}}],
        "nested": [[1, 2, [3, {"x": None}]]],
    }
    assert redact(value) == value


def test_deep_nesting_does_not_exhaust_the_stack():
    depth = 5000
    value: dict[str, Any] = {"password": "x"}
    for _ in range(depth):
        value = {"a": [value]}
    out = redact(value)
    for _ in range(depth):
        out = out["a"][0]
    assert out == {"password": REDACTED}


# --- through OmvClient.call ---------------------------------------------------------------------------
class CannedRunner:
    def __init__(self, answer: Any) -> None:
        self.answer = answer

    async def run(self, permit: Permit) -> Any:
        return self.answer


@pytest.mark.anyio
@pytest.mark.parametrize("origin", list(Origin))
async def test_every_origin_gets_redacted_results(origin):
    answer = {"enable": True, "passwordauthentication": True, "rows": [{"name": "m", "password": "x", "pass": ""}]}
    client = OmvClient(Settings(host="nas.example.com"), CannedRunner(answer))
    result = await client.call("SSH", "get", origin=origin)
    assert result == {
        "enable": True,
        "passwordauthentication": True,
        "rows": [{"name": "m", "password": REDACTED, "pass": ""}],
    }
    assert answer["rows"][0]["password"] == "x"  # the runner's object is left alone


@pytest.mark.anyio
async def test_a_list_result_is_redacted_through_list_all():
    answer = {"total": 1, "data": [{"name": "job", "password": "x"}]}
    client = OmvClient(Settings(host="nas.example.com"), CannedRunner(answer))
    assert await client.list_all("SMB", "getShareList") == [{"name": "job", "password": REDACTED}]
