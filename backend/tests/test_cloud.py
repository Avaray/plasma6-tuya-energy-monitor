import sys
import types
from datetime import date, datetime, timedelta, timezone

import pytest
from contract import validate
from energy_backend.cloud import CloudFetcher, classify_error, probe, tuya_api_factory
from energy_backend.config import ConfigError
from energy_backend.history import FetchError, HistoryService, RateLimitedError
from energy_backend.store import Store
from fake_tuya import FakeTuyaApi, factory_for

TODAY = date(2026, 12, 20)
DAYS = "tuya.m.dp.stat.days.list"
MONTHS = "tuya.m.dp.rang.stat.month.list"
TOTAL = "tuya.m.dp.stat.total"
HOURS = "tuya.m.dp.rang.stat.hour.list"


def fetcher_for(api, **kwargs):
    kwargs.setdefault("today", lambda: TODAY)
    return CloudFetcher(factory_for(api), "dev123", **kwargs)


# ---- total ----------------------------------------------------------------


def test_total_request_and_parsing():
    api = FakeTuyaApi({TOTAL: {"time": 1707841280, "total": "0.04"}})
    assert fetcher_for(api).fetch_total() == 0.04
    assert api.calls == [(TOTAL, {"devId": "dev123", "dpId": 17, "type": "sum"})]


@pytest.mark.parametrize("payload", [{"time": 1}, {"total": "abc"}, {"total": "-1"}, {"total": None}, {"total": "nan"}, {"total": True}])
def test_total_rejects_bad_payloads(payload):
    with pytest.raises(FetchError):
        fetcher_for(FakeTuyaApi({TOTAL: payload})).fetch_total()


# ---- month days ------------------------------------------------------------------


def test_month_days_request_for_a_past_month_covers_the_whole_month():
    api = FakeTuyaApi({DAYS: {"days": ["11-02", "11-30"], "total": "5.50", "values": ["2.5", "3.00"]}})
    days = fetcher_for(api).fetch_month_days(2026, 11)
    assert days == {date(2026, 11, 2): 2.5, date(2026, 11, 30): 3.0}
    assert api.calls[0][1] == {"devId": "dev123", "dpId": 17, "type": "sum", "startDay": "20261101", "endDay": "20261130"}


def test_current_month_is_capped_at_today():
    api = FakeTuyaApi({DAYS: {"days": ["12-20"], "total": "0.04", "values": ["0.04"]}})
    days = fetcher_for(api).fetch_month_days(2026, 12)
    assert days == {date(2026, 12, 20): 0.04}
    assert api.calls[0][1]["startDay"] == "20261201" and api.calls[0][1]["endDay"] == "20261220"


def test_future_month_is_not_requested():
    api = FakeTuyaApi({})
    assert fetcher_for(api).fetch_month_days(2027, 1) == {}
    assert api.calls == [] and api.logins == 0


def test_leap_february_end_day():
    api = FakeTuyaApi({DAYS: {"days": [], "total": "0", "values": []}})
    assert fetcher_for(api, today=lambda: date(2026, 12, 20)).fetch_month_days(2024, 2) == {}
    assert api.calls[0][1]["endDay"] == "20240229"


def test_empty_month_is_an_empty_dict():
    api = FakeTuyaApi({DAYS: {"days": [], "total": "0", "values": []}})
    assert fetcher_for(api).fetch_month_days(2026, 11) == {}


def test_zero_value_day_is_kept_as_zero():
    api = FakeTuyaApi({DAYS: {"days": ["11-05"], "total": "0", "values": ["0.00"]}})
    assert fetcher_for(api).fetch_month_days(2026, 11) == {date(2026, 11, 5): 0.0}


def test_days_from_other_months_are_ignored():
    api = FakeTuyaApi({DAYS: {"days": ["10-31", "11-01"], "total": "3", "values": ["1", "2"]}})
    assert fetcher_for(api).fetch_month_days(2026, 11) == {date(2026, 11, 1): 2.0}


@pytest.mark.parametrize(
    "payload",
    [
        {"total": "1"},  # missing lists
        {"days": ["11-01"], "total": "1"},  # missing values
        {"days": ["11-01"], "values": []},  # different lengths
        {"days": ["1101"], "values": ["1"]},  # bad day format
        {"days": ["11-31"], "values": ["1"]},  # non-existent day
        {"days": ["11-01"], "values": ["x"]},  # not a number
        {"days": ["11-01"], "values": ["-2"]},  # negative energy
        {"days": "11-01", "values": ["1"]},  # wrong type
    ],
)
def test_month_days_reject_bad_payloads(payload):
    with pytest.raises(FetchError):
        fetcher_for(FakeTuyaApi({DAYS: payload})).fetch_month_days(2026, 11)


# ---- day hours ---------------------------------------------------------------------


def test_day_hours_request_and_parsing():
    api = FakeTuyaApi({HOURS: {"2026122014": "0.02", "2026122015": "0.03", "2026122000": "0"}})
    hours = fetcher_for(api).fetch_day_hours(date(2026, 12, 20))
    assert hours == {14: 0.02, 15: 0.03, 0: 0.0}
    assert api.calls == [(HOURS, {"devId": "dev123", "dpId": 17, "type": "sum", "date": "20261220", "auto": 1})]


def test_day_hours_empty_reply_is_an_empty_dict():
    api = FakeTuyaApi({HOURS: {}})
    assert fetcher_for(api).fetch_day_hours(date(2026, 12, 20)) == {}


def test_day_hours_ignore_entries_for_other_days():
    api = FakeTuyaApi({HOURS: {"2026121914": "0.09", "2026122014": "0.02"}})
    assert fetcher_for(api).fetch_day_hours(date(2026, 12, 20)) == {14: 0.02}


def test_future_day_is_not_requested():
    api = FakeTuyaApi({})
    assert fetcher_for(api).fetch_day_hours(date(2026, 12, 21)) == {}
    assert api.calls == [] and api.logins == 0


@pytest.mark.parametrize(
    "payload",
    [
        {"2026122024": "0.02"},  # hour 24 does not exist
        {"2026122014": "-1"},  # negative energy
        {"2026122014": "abc"},
        {"bad-key": "0.02"},
        ["not-a-dict"],
    ],
)
def test_day_hours_reject_bad_payloads(payload):
    with pytest.raises(FetchError):
        fetcher_for(FakeTuyaApi({HOURS: payload})).fetch_day_hours(date(2026, 12, 20))


# ---- year months ---------------------------------------------------------------------


def test_year_request_parameters():
    api = FakeTuyaApi({MONTHS: {"min": "202612", "result": {"202612": "0.04"}}})
    fetcher_for(api).fetch_year_months(2026)
    assert api.calls[0][1] == {"devId": "dev123", "dpId": 17, "type": "sum", "startMonth": "202601", "endMonth": "202612", "auto": 1}


def test_months_before_min_are_no_data_but_zero_months_after_min_are_data():
    payload = {"min": "202603", "result": {"202601": "0", "202602": "0", "202603": "0", "202604": "12.5", "202605": "0", "202606": "3.1"}}
    months = fetcher_for(FakeTuyaApi({MONTHS: payload})).fetch_year_months(2026)
    assert months == {3: 0.0, 4: 12.5, 5: 0.0, 6: 3.1}


def test_example_from_readme():
    payload = {"min": "202612", "result": {"202601": "0", "202602": "0", "202612": "0.04"}}
    assert fetcher_for(FakeTuyaApi({MONTHS: payload})).fetch_year_months(2026) == {12: 0.04}


def test_without_min_only_positive_months_count_as_data():
    payload = {"result": {"202601": "0", "202602": "4.2"}}
    assert fetcher_for(FakeTuyaApi({MONTHS: payload})).fetch_year_months(2026) == {2: 4.2}


def test_positive_month_before_min_still_counts_and_other_years_are_ignored():
    payload = {"min": "202606", "result": {"202603": "1.5", "202506": "9", "202607": "2"}}
    assert fetcher_for(FakeTuyaApi({MONTHS: payload})).fetch_year_months(2026) == {3: 1.5, 7: 2.0}


@pytest.mark.parametrize(
    "payload",
    [{"min": "202601"}, {"result": "not-a-dict"}, {"result": {"2026-01": "1"}}, {"result": {"202601": "abc"}}],
)
def test_year_rejects_bad_payloads(payload):
    with pytest.raises(FetchError):
        fetcher_for(FakeTuyaApi({MONTHS: payload})).fetch_year_months(2026)


# ---- login and errors -----------------------------------------------------------------


def test_logs_in_once_for_many_requests():
    api = FakeTuyaApi({TOTAL: {"total": "1"}, DAYS: {"days": [], "values": []}})
    fetcher = fetcher_for(api)
    fetcher.fetch_total()
    fetcher.fetch_month_days(2026, 11)
    fetcher.fetch_total()
    assert api.logins == 1 and len(api.calls) == 3


def test_failed_login_is_retried_on_the_next_request():
    failing = FakeTuyaApi(login_error=RuntimeError("bad email address or password"))
    working = FakeTuyaApi({TOTAL: {"total": "2"}})
    apis = [failing, working]
    fetcher = CloudFetcher(lambda: apis.pop(0), "dev123", today=lambda: TODAY)
    with pytest.raises(FetchError, match="Cloud login failed: bad email"):
        fetcher.fetch_total()
    assert fetcher.fetch_total() == 2.0
    assert working.logins == 1


def test_rate_limit_during_login_is_recognised():
    api = FakeTuyaApi(login_error=RuntimeError("REQUEST_TOO_FREQUENTLY_PLEASE_TRY_AGAIN_LATER"))
    with pytest.raises(RateLimitedError):
        fetcher_for(api).fetch_total()


@pytest.mark.parametrize(
    "text, expected, fragment",
    [
        ("REQUEST_TOO_FREQUENTLY_PLEASE_TRY_AGAIN_LATER", RateLimitedError, "TOO_FREQUENTLY"),
        ("request_too_frequently", RateLimitedError, ""),
        ("API_NOT_FOUND", FetchError, "docs/TUYA_API.md §12"),
        ("ILLEGAL_ACCESS", FetchError, "docs/TUYA_API.md §12"),
        ("USER_PASSWD_WRONG", FetchError, "set-password"),
        ("something else", FetchError, "something else"),
    ],
)
def test_classify_error(text, expected, fragment):
    error = classify_error(text, prefix="X: ")
    assert type(error) is expected and fragment in str(error) and str(error).startswith("X: ")


def test_auth_error_resets_session_so_next_call_rebuilds_api():
    apis = [
        FakeTuyaApi({TOTAL: RuntimeError("USER_PASSWD_WRONG")}),
        FakeTuyaApi({TOTAL: {"total": "2.50"}}),
    ]
    index = [0]

    def factory():
        api = apis[index[0]]
        index[0] += 1
        return api

    fetcher = CloudFetcher(factory, "dev123", today=lambda: TODAY)
    with pytest.raises(FetchError, match="set-password"):
        fetcher.fetch_total()
    assert fetcher.fetch_total() == 2.5
    assert apis[0].logins == 1 and apis[1].logins == 1


def test_exception_from_api_call_is_classified():
    api = FakeTuyaApi({TOTAL: RuntimeError("REQUEST_TOO_FREQUENTLY_PLEASE_TRY_AGAIN_LATER")})
    with pytest.raises(RateLimitedError, match=TOTAL):
        fetcher_for(api).fetch_total()
    api = FakeTuyaApi({TOTAL: ConnectionError("no network")})
    with pytest.raises(FetchError, match="no network") as info:
        fetcher_for(api).fetch_total()
    assert type(info.value) is FetchError


@pytest.mark.parametrize(
    "payload, expected",
    [
        ({"success": False, "errorCode": "REQUEST_TOO_FREQUENTLY", "errorMsg": "x"}, RateLimitedError),
        ({"errorCode": "API_NOT_FOUND", "errorMsg": "missing"}, FetchError),
        ({"success": False}, FetchError),
        ("text", FetchError),
        (None, FetchError),
    ],
)
def test_error_payloads(payload, expected):
    with pytest.raises(FetchError) as info:
        fetcher_for(FakeTuyaApi({TOTAL: payload})).fetch_total()
    assert type(info.value) is expected


def test_on_response_hook_sees_raw_replies():
    seen = []
    api = FakeTuyaApi({TOTAL: {"total": "1"}})
    fetcher_for(api, on_response=lambda action, params, result: seen.append((action, result))).fetch_total()
    assert seen == [(TOTAL, {"total": "1"})]


# ---- TuyaAPI factory -------------------------------------------------------------------


def test_factory_reports_missing_tuya_module(monkeypatch):
    monkeypatch.setitem(sys.modules, "energy_backend.tuya.api", None)
    factory = tuya_api_factory("u", lambda: "password", 48)
    with pytest.raises(FetchError, match="tuya/README.md"):
        factory()


def test_factory_builds_tuya_api_with_country_code(monkeypatch):
    created = []

    class TuyaAPI:
        def __init__(self, username, password, country_code):
            created.append((username, password, country_code))

    module = types.ModuleType("energy_backend.tuya.api")
    module.TuyaAPI = TuyaAPI
    monkeypatch.setitem(sys.modules, "energy_backend.tuya.api", module)
    api = tuya_api_factory("me@example.com", lambda: "secret", 48)()
    assert isinstance(api, TuyaAPI) and created == [("me@example.com", "secret", 48)]


def test_factory_turns_missing_password_into_fetch_error(monkeypatch):
    module = types.ModuleType("energy_backend.tuya.api")
    module.TuyaAPI = object
    monkeypatch.setitem(sys.modules, "energy_backend.tuya.api", module)

    def no_password():
        raise ConfigError("Password not found.")

    with pytest.raises(FetchError, match="Password not found"):
        tuya_api_factory("u", no_password, 48)()


# ---- together with the HistoryService and cache ------------------------------------------------------


def test_end_to_end_with_history_service_and_rate_limit():
    tz = timezone(timedelta(hours=1))
    now = [datetime(2026, 12, 20, 12, 0, tzinfo=tz).timestamp()]
    api = FakeTuyaApi(
        {
            DAYS: [
                RuntimeError("REQUEST_TOO_FREQUENTLY_PLEASE_TRY_AGAIN_LATER"),
                {"days": ["12-18", "12-20"], "total": "4.19", "values": ["3.12", "1.07"]},
            ]
        }
    )
    with Store(tz=tz, clock=lambda: now[0]) as store:
        service = HistoryService(store, fetcher_for(api), clock=lambda: now[0], rate_limit_backoff=60)
        waits = []

        def wait(delay):
            waits.append(delay)
            now[0] += delay

        assert service.month(2026, 12)["status"] == "loading"
        service.process_one(wait=wait)  # the cloud rejects the request (rate limit)
        assert service.month(2026, 12)["status"] == "loading"
        service.process_one(wait=wait)  # after a minute the retry succeeds
        month = service.month(2026, 12)
        validate("/history/month", month)
        assert waits == [60.0] and month["status"] == "ok"
        assert [d["kwh"] for d in month["days"]] == [3.12, 1.07] and month["total_kwh"] == 4.19
        assert api.logins == 1  # the rate limit did not force a re-login


# ---- probe --------------------------------------------------------------------------------


def run_probe(api):
    lines = []
    code = probe(
        lambda hook: CloudFetcher(factory_for(api), "dev123", today=lambda: TODAY, on_response=hook),
        today=TODAY,
        out=lines.append,
        sleep=lambda s: None,
    )
    return code, "\n".join(lines)


def test_probe_shows_raw_replies_and_results():
    api = FakeTuyaApi(
        {
            TOTAL: {"time": 1, "total": "0.04"},
            DAYS: {"days": ["12-20"], "total": "0.04", "values": ["0.04"]},
            MONTHS: {"min": "202612", "result": {"202601": "0", "202612": "0.04"}},
        }
    )
    code, text = run_probe(api)
    assert code == 0
    assert "'total': '0.04'" in text and "result: 0.04 kWh" in text
    assert "days with data, 0.04 kWh in total" in text and "months with data: 12=0.04" in text
    assert "LEDVANCE" in text


def test_probe_continues_after_an_error_and_reports_failure():
    api = FakeTuyaApi(
        {
            TOTAL: RuntimeError("API_NOT_FOUND"),
            DAYS: {"days": [], "total": "0", "values": []},
            MONTHS: {"result": {}},
        }
    )
    code, text = run_probe(api)
    assert code == 1 and "ERROR" in text and "API_NOT_FOUND" in text
    assert "0 days with data" in text  # the following steps still ran
    assert "LEDVANCE" not in text
