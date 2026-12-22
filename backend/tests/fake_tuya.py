"""Fake of the TuyaAPI layer for tests (docs/TUYA_API.md §5): login() and _api(action, data)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


class FakeTuyaApi:
    def __init__(self, responses: dict[str, Any] | None = None, *, login_error: Exception | None = None):
        # action -> response | exception | list of those (successive calls) | function(data)
        self.responses = dict(responses or {})
        self.login_error = login_error
        self.logins = 0
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def login(self) -> None:
        self.logins += 1
        if self.login_error is not None:
            raise self.login_error

    def _api(self, spec: dict[str, str], data: dict[str, Any]) -> Any:
        action = spec["action"]
        self.calls.append((action, dict(data)))
        response: Any = self.responses[action]
        if isinstance(response, list):
            response = response.pop(0)
        if callable(response):
            response = response(data)
        if isinstance(response, Exception):
            raise response
        return response


def factory_for(api: FakeTuyaApi) -> Callable[[], FakeTuyaApi]:
    return lambda: api
