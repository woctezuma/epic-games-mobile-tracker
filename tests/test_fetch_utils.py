import json
from typing import cast

import pytest
import requests

from src import fetch_utils
from src.fetch_utils import (
    MAX_ATTEMPTS,
    fetch_data_for_every_platform,
    fetch_data_for_platform,
    fetch_data_for_platform_and_start_index,
    get_default_params,
)


class FakeResponse:
    def __init__(self, payload: dict, *, ok: bool = True) -> None:
        self._payload = payload
        self._ok = ok

    def raise_for_status(self) -> None:
        if not self._ok:
            msg = "500 Server Error"
            raise requests.HTTPError(msg)

    @property
    def content(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")


class BrokenResponse(FakeResponse):
    @property
    def content(self) -> bytes:
        return b"not-json"


class FakeScraper:
    def __init__(self, outcomes: list[FakeResponse | Exception]) -> None:
        self._outcomes = list(outcomes)
        self.calls = 0
        self.last_url: str | None = None
        self.last_params: dict[str, str] | None = None
        self.last_timeout: int | None = None

    def get(self, url: str, params: dict[str, str], timeout: int) -> FakeResponse:
        self.calls += 1
        self.last_url = url
        self.last_params = params
        self.last_timeout = timeout
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def no_sleep(_seconds: float) -> None:
    return None


def make_payload() -> dict:
    return {"data": [{"id": 1}], "paging": {"start": 0, "count": 10, "total": 1}}


def as_scraper(fake: FakeScraper) -> fetch_utils.Scraper:
    return cast("fetch_utils.Scraper", fake)


def test_fallback_scraper_returns_first_success() -> None:
    first = FakeScraper([FakeResponse(make_payload())])
    second = FakeScraper([FakeResponse(make_payload())])
    scraper = fetch_utils.FallbackScraper([as_scraper(first), as_scraper(second)])

    response = scraper.get(url="https://example.com", params={}, timeout=1)

    assert response.content == json.dumps(make_payload()).encode("utf-8")
    assert first.calls == 1
    assert second.calls == 0


def test_fallback_scraper_falls_back_on_http_error() -> None:
    first = FakeScraper([FakeResponse({}, ok=False)])
    second = FakeScraper([FakeResponse(make_payload())])
    scraper = fetch_utils.FallbackScraper([as_scraper(first), as_scraper(second)])

    response = scraper.get(url="https://example.com", params={}, timeout=1)

    assert response.content == json.dumps(make_payload()).encode("utf-8")
    assert first.calls == 1
    assert second.calls == 1


def test_fallback_scraper_falls_back_on_connection_error() -> None:
    first = FakeScraper([requests.ConnectionError("boom")])
    second = FakeScraper([FakeResponse(make_payload())])
    scraper = fetch_utils.FallbackScraper([as_scraper(first), as_scraper(second)])

    response = scraper.get(url="https://example.com", params={}, timeout=1)

    assert response.content == json.dumps(make_payload()).encode("utf-8")
    assert first.calls == 1
    assert second.calls == 1


def test_fallback_scraper_raises_when_all_scrapers_fail() -> None:
    first = FakeScraper([requests.ConnectionError("boom")])
    second = FakeScraper([FakeResponse({}, ok=False)])
    scraper = fetch_utils.FallbackScraper([as_scraper(first), as_scraper(second)])

    with pytest.raises(RuntimeError, match="scrapers failed"):
        scraper.get(url="https://example.com", params={}, timeout=1)

    assert first.calls == 1
    assert second.calls == 1


def test_get_default_params_uses_default_country() -> None:
    params = get_default_params("android")
    assert params["country"] == "FR"
    assert params["platform"] == "android"
    assert params["start"] == "0"


def test_get_default_params_country_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COUNTRY", "US")
    assert get_default_params("ios")["country"] == "US"


def test_fetch_succeeds_on_first_attempt() -> None:
    scraper = FakeScraper([FakeResponse(make_payload())])
    data, paging = fetch_data_for_platform_and_start_index(
        "android",
        0,
        scraper=as_scraper(scraper),
    )
    assert data == [{"id": 1}]
    assert paging["total"] == 1
    assert scraper.calls == 1
    assert scraper.last_timeout == fetch_utils.REQUEST_TIMEOUT_IN_SECONDS
    assert scraper.last_params is not None
    assert scraper.last_params["platform"] == "android"


def test_fetch_retries_until_success(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch_utils.time, "sleep", no_sleep)
    scraper = FakeScraper(
        [
            BrokenResponse({}),
            requests.ConnectionError("boom"),
            FakeResponse(make_payload()),
        ],
    )
    data, _ = fetch_data_for_platform_and_start_index(
        "ios",
        0,
        scraper=as_scraper(scraper),
    )
    assert data == [{"id": 1}]
    assert scraper.calls == 3


def test_fetch_raises_after_max_attempts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch_utils.time, "sleep", no_sleep)
    scraper = FakeScraper([requests.Timeout("boom")] * MAX_ATTEMPTS)
    with pytest.raises(RuntimeError, match=f"after {MAX_ATTEMPTS} attempts"):
        fetch_data_for_platform_and_start_index(
            "android",
            0,
            scraper=as_scraper(scraper),
        )
    assert scraper.calls == MAX_ATTEMPTS


@pytest.mark.parametrize("count", [0, -1, 1.5, "10", None, True])
def test_fetch_rejects_invalid_page_count(count: object) -> None:
    payload = make_payload()
    payload["paging"]["count"] = count
    scraper = FakeScraper([FakeResponse(payload)])

    with pytest.raises(RuntimeError, match="Invalid pagination count"):
        fetch_data_for_platform(
            "android",
            scraper=as_scraper(scraper),
            save_to_disk=False,
        )

    assert scraper.calls == 1


def test_fetch_every_platform_propagates_platform_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def fake_fetch(platform: str, _scraper: object) -> list:
        calls.append(platform)
        if platform == "ios":
            msg = "iOS failed"
            raise RuntimeError(msg)
        return [{"platform": platform}]

    monkeypatch.setattr(fetch_utils, "create_scraper", lambda: object())
    monkeypatch.setattr(fetch_utils, "fetch_data_for_platform", fake_fetch)

    with pytest.raises(RuntimeError, match="iOS failed"):
        fetch_data_for_every_platform()

    assert calls == ["android", "ios"]
