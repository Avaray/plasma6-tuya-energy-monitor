"""Tests of the copied energy_backend.tuya.api module, without network."""

import hashlib

import pytest
from energy_backend.cloud import classify_error
from energy_backend.history import FetchError, RateLimitedError
from energy_backend.tuya.api import TuyaAPI
from energy_backend.tuya.exceptions import InvalidAuthentication, InvalidUserSession


def _make_api(**kwargs):
    return TuyaAPI("user@example.com", "secret", country_code=48, **kwargs)


def test_constructor_accepts_country_code():
    api = _make_api()
    assert api._country_code == 48


def test_handle_returns_result_on_success():
    api = _make_api()
    assert api._handle({"success": True, "result": {"total": "1.23"}}) == {"total": "1.23"}


def test_handle_raises_session_invalid():
    api = _make_api()
    with pytest.raises(InvalidUserSession):
        api._handle({"success": False, "errorCode": "USER_SESSION_INVALID", "errorMsg": "expired"})


def test_handle_preserves_auth_error_details():
    api = _make_api()
    with pytest.raises(InvalidAuthentication, match="USER_PASSWD_WRONG"):
        api._handle({"success": False, "errorCode": "USER_PASSWD_WRONG", "errorMsg": "wrong password"})


@pytest.mark.parametrize(
    "code, msg, expected_cls, fragment",
    [
        ("REQUEST_TOO_FREQUENTLY", "try later", RateLimitedError, "try later"),
        ("API_NOT_FOUND", "no such api", FetchError, "API may have changed"),
        ("ILLEGAL_ACCESS", "denied", FetchError, "API may have changed"),
        ("OTHER_ERROR", "boom", FetchError, "OTHER_ERROR boom"),
    ],
)
def test_handle_preserves_error_code_for_cloud_classification(code, msg, expected_cls, fragment):
    api = _make_api()
    with pytest.raises(ValueError) as exc_info:
        api._handle({"success": False, "errorCode": code, "errorMsg": msg})
    classified = classify_error(str(exc_info.value))
    assert isinstance(classified, expected_cls)
    assert fragment in str(classified)


def test_mobile_hash_reorders_md5_chunks():
    api = _make_api()
    digest = hashlib.md5(b'{"a":1}').hexdigest()
    expected = digest[8:16] + digest[0:8] + digest[24:32] + digest[16:24]
    assert api._mobile_hash('{"a":1}') == expected


def test_sign_is_deterministic_and_ignores_unknown_keys():
    api = _make_api()
    base = {"a": "tuya.m.dp.stat.total", "v": "1.0", "time": "1700000000", "clientId": "cid"}
    with_extra = {**base, "ignored": "value", "lang": ""}
    assert api._sign(base) == api._sign(with_extra)


def test_api_uses_warsaw_timezone_and_requires_login():
    api = _make_api()
    with pytest.raises(ValueError, match="login"):
        api._api({"action": "tuya.m.dp.stat.total"}, {})


def test_api_passes_timeout_and_reraises_invalid_session_when_no_relogin():
    calls = []

    class FakeResponse:
        def json(self):
            return {"success": False, "errorCode": "USER_SESSION_INVALID", "errorMsg": "expired"}

    class FakeSession:
        def post(self, url, params=None, data=None, headers=None, timeout=None):
            calls.append((url, params, timeout))
            return FakeResponse()

    api = _make_api(timeout=7.5)
    api.sid = "sid123"
    api.session = FakeSession()
    with pytest.raises(InvalidUserSession, match="USER_SESSION_INVALID"):
        api._api({"action": "tuya.m.dp.stat.total"}, {}, do_not_relogin=True)
    assert len(calls) == 1
    assert calls[0][1]["timeZoneId"] == "Europe/Warsaw"
    assert calls[0][2] == 7.5


@pytest.mark.parametrize("payload", [None, "not-a-dict", [], {}])
def test_handle_rejects_malformed_payloads(payload):
    api = _make_api()
    with pytest.raises(ValueError):
        api._handle(payload)
