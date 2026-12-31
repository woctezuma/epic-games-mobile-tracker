import json
import os
import time
from typing import Protocol

import cloudscraper
import requests
from curl_cffi import requests as curl_requests
from curl_cffi.requests.errors import CurlError

from src.constants import BASE_URL, DEFAULT_COUNTRY, PLATFORMS, START_INDEX
from src.disk_utils import get_save_name, save_data_to_disk
from src.trim_utils import remove_noisy_values

REQUEST_TIMEOUT_IN_SECONDS = 30
MAX_ATTEMPTS = 3
RETRY_DELAY_IN_SECONDS = 5
CURL_IMPERSONATE_TARGET = "chrome"


class FetchResponse(Protocol):
    @property
    def content(self) -> bytes: ...

    def raise_for_status(self) -> None: ...


class Scraper(Protocol):
    def get(
        self,
        url: str,
        params: dict[str, str],
        timeout: int,
    ) -> FetchResponse: ...


class CurlCffiScraper:
    def __init__(self) -> None:
        self._session = curl_requests.Session(impersonate=CURL_IMPERSONATE_TARGET)

    def get(
        self,
        url: str,
        params: dict[str, str],
        timeout: int,
    ) -> FetchResponse:
        return self._session.get(url=url, params=params, timeout=timeout)


class FallbackScraper:
    def __init__(self, scrapers: list[Scraper]) -> None:
        self._scrapers = scrapers

    def get(
        self,
        url: str,
        params: dict[str, str],
        timeout: int,
    ) -> FetchResponse:
        last_error: Exception | None = None
        for scraper in self._scrapers:
            try:
                response = scraper.get(url=url, params=params, timeout=timeout)
                response.raise_for_status()
            except (requests.RequestException, CurlError) as e:
                last_error = e
            else:
                return response
        msg = f"All {len(self._scrapers)} scrapers failed for {url}"
        raise RuntimeError(msg) from last_error


def create_scraper() -> Scraper:
    return FallbackScraper([CurlCffiScraper(), cloudscraper.create_scraper()])


def get_default_params(platform: str, start_index: int = START_INDEX) -> dict[str, str]:
    return {
        "count": "10",
        "country": os.getenv("COUNTRY", DEFAULT_COUNTRY),
        "locale": "en",
        "platform": platform,
        "start": str(start_index),
        "store": "EGS",
    }


def fetch_data_once(
    params: dict[str, str],
    scraper: Scraper,
) -> tuple[list, dict]:
    try:
        response = scraper.get(
            url=BASE_URL,
            params=params,
            timeout=REQUEST_TIMEOUT_IN_SECONDS,
        )
        response.raise_for_status()
        text = response.content.decode("utf-8")
        parsed_response = json.loads(text)
        data = parsed_response["data"]
        paging = parsed_response["paging"]
    except (requests.RequestException, CurlError, ValueError, KeyError) as e:
        msg = f"Request to {BASE_URL} with params {params} failed: {e}"
        raise RuntimeError(msg) from e
    else:
        return data, paging


def fetch_data_for_platform_and_start_index(
    platform: str,
    start_index: int,
    scraper: Scraper | None = None,
) -> tuple[list, dict]:
    if scraper is None:
        scraper = create_scraper()

    params = get_default_params(platform, start_index)

    last_error: RuntimeError | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return fetch_data_once(params, scraper)
        except RuntimeError as e:
            last_error = e
            print(
                f"Attempt {attempt}/{MAX_ATTEMPTS} failed for {platform} "
                f"at index {start_index}: {e}",
            )
            if attempt < MAX_ATTEMPTS:
                time.sleep(RETRY_DELAY_IN_SECONDS * attempt)

    msg = (
        f"Failed to fetch data for {platform} at index {start_index} "
        f"after {MAX_ATTEMPTS} attempts"
    )
    raise RuntimeError(msg) from last_error


def fetch_data_for_platform(
    platform: str,
    scraper: Scraper | None = None,
    *,
    save_to_disk: bool = True,
) -> list:
    if scraper is None:
        scraper = create_scraper()

    start_index = START_INDEX
    print(f"Fetching data for {platform} starting at index {start_index}")
    data, paging = fetch_data_for_platform_and_start_index(
        platform,
        start_index=start_index,
        scraper=scraper,
    )

    page_count = paging.get("count")
    if (
        not isinstance(page_count, int)
        or isinstance(page_count, bool)
        or page_count <= 0
    ):
        msg = f"Invalid pagination count for {platform}: {page_count!r}"
        raise RuntimeError(msg)

    for start_index in range(
        paging["start"] + page_count,
        paging["total"],
        page_count,
    ):
        print(f"Fetching data for {platform} starting at index {start_index}")
        new_data, _ = fetch_data_for_platform_and_start_index(
            platform,
            start_index=start_index,
            scraper=scraper,
        )
        data.extend(new_data)

    if save_to_disk:
        data = remove_noisy_values(data)
        print(f"Saving data for {platform} to disk. Total items: {len(data)}")
        save_data_to_disk(data, get_save_name(platform))

    return data


def fetch_data_for_every_platform() -> list:
    scraper = create_scraper()
    all_data = []
    for platform in PLATFORMS:
        new_data = fetch_data_for_platform(platform, scraper)
        all_data.extend(new_data)

    return all_data
