
import requests
from config import IRCTC_API_KEY

API_URL = "https://api.irctc.dev/api/v1/trains"


def get_vacancy(
    train_no,
    boarding_station,
    journey_date,
    travel_class="ALL"
):
    if not IRCTC_API_KEY:
        raise ValueError("IRCTC_API_KEY is missing from .env")

    url = f"{API_URL}/{train_no}/chart-vacant"

    headers = {
        "x-api-key": IRCTC_API_KEY,
        "accept": "application/json"
    }

    params = {
        "boardingStation": boarding_station,
        "date": journey_date,
        "class": travel_class
    }

    response = requests.get(
        url,
        headers=headers,
        params=params,
        timeout=30
    )

    response.raise_for_status()

    return response.json()
