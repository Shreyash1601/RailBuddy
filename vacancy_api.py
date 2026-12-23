"""Client for the chart vacancy microservice, the bot's only source of vacancy data."""
import time

import requests

from config import VACANCY_API_KEY, VACANCY_API_URL

SEARCH_TIMEOUT = 180  # the service allows itself 120s per search
WAKE_TIMEOUT = 90     # a sleeping server can take about a minute to start
BUSY_RETRIES = 3
BUSY_WAIT = 20


class VacancyAPIError(Exception):
    """No result. status is the HTTP code (None if unreachable); the message is the service's."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def _wake():
    """Give a sleeping server time to start before the real request."""
    deadline = time.monotonic() + WAKE_TIMEOUT
    while time.monotonic() < deadline:
        try:
            if requests.get(f"{VACANCY_API_URL}/health", timeout=60).ok:
                return
        except requests.RequestException:
            pass
        time.sleep(5)


def fetch_vacancy(train_number, journey_date, station_code, berth_class="ALL"):
    """Return the service's JSON for one search."""
    _wake()
    payload = {
        "train_number": train_number,
        "date": journey_date,
        "station_code": station_code,
        "berth_class": berth_class,
    }
    headers = {"X-API-Key": VACANCY_API_KEY} if VACANCY_API_KEY else {}

    for attempt in range(BUSY_RETRIES + 1):
        try:
            response = requests.post(f"{VACANCY_API_URL}/vacancy", json=payload,
                                     headers=headers, timeout=SEARCH_TIMEOUT)
        except requests.RequestException as error:
            raise VacancyAPIError(f"Could not reach the vacancy service: {error}") from error

        if response.status_code != 429 or attempt == BUSY_RETRIES:
            break
        time.sleep(BUSY_WAIT)  # another search is running

    try:
        data = response.json()
    except ValueError:
        data = None

    if response.ok and isinstance(data, dict) and "coaches" in data:
        return data

    detail = data.get("detail") if isinstance(data, dict) else None
    raise VacancyAPIError(str(detail or f"HTTP {response.status_code}"), response.status_code)
