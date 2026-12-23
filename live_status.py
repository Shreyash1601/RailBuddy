"""Live running status of a train from api.irctc.dev, formatted for WhatsApp.

    python live_status.py 12557 [YYYY-MM-DD]
    python live_status.py 12557 GKP [YYYY-MM-DD]
"""
import re
import sys
from datetime import datetime, timedelta, timezone

import requests

from config import IRCTC_API_KEY

API_URL = "https://api.irctc.dev/api/v1/live"
SCHEDULE_URL = "https://api.irctc.dev/api/v1/trains"
IST = timezone(timedelta(hours=5, minutes=30))
UPCOMING_SHOWN = 5
_routes = {}


class LiveStatusError(Exception):
    """The message is safe to send to a passenger."""


def _get(url, params, not_found):
    """Call the API and return its "data" part."""
    if not IRCTC_API_KEY:
        print("IRCTC_API_KEY is missing from .env")
        raise LiveStatusError("Live status is not set up yet.")

    try:
        response = requests.get(
            url, params=params, timeout=20,
            headers={"x-api-key": IRCTC_API_KEY, "accept": "application/json"},
        )
        body = response.json()
    except (requests.RequestException, ValueError) as error:
        print("Live status request failed:", type(error).__name__)
        raise LiveStatusError("Live status is unavailable right now. Please try again.") from error

    if response.ok and isinstance(body, dict) and body.get("success") and body.get("data"):
        return body["data"]

    print("Live status error:", response.status_code, body)
    if response.status_code == 404:
        raise LiveStatusError(not_found)
    if response.status_code == 429:
        raise LiveStatusError("Too many requests. Please try again in a minute.")
    raise LiveStatusError("Live status is unavailable right now. Please try again later.")


def fetch_live_status(train_number, date=None):
    """Running status of a train. date is YYYY-MM-DD and defaults to today (IST)."""
    date = date or datetime.now(IST).date().isoformat()
    return _get(f"{API_URL}/{train_number}", {"date": date},
                "No running status found for that train and date.")


def fetch_route(train_number):
    """The timetable's stations (code, name, arrival...). Kept in memory, as it rarely changes."""
    if train_number not in _routes:
        data = _get(f"{SCHEDULE_URL}/{train_number}", None, "No timetable found for that train.")
        _routes[train_number] = data.get("stations") or []
    return _routes[train_number]


def _plain(name):
    """Station name without the differences in how the two sources write it."""
    words = re.sub(r"[^A-Z0-9 ]", " ", (name or "").upper()).split()
    return "".join(w for w in words if w not in ("JN", "JUNCTION"))


def _find_stop(stops, station):
    """The live data has no station codes, so match the timetable entry by name, then distance."""
    for stop in stops:
        if _plain(stop.get("stationName")) == _plain(station.get("name")):
            return stop
    km = station.get("distanceKm")
    if km is None:
        return None
    close = [s for s in stops if s.get("distanceKm") is not None and abs(s["distanceKm"] - km) <= 1]
    return close[0] if len(close) == 1 else None


def _expected(scheduled, delay):
    """Timetable time plus the delay, or None if the timetable gives no time."""
    found = re.match(r"\s*(\d{1,2}):(\d{2})", str(scheduled or ""))
    if not found:
        return None
    total = int(found[1]) * 60 + int(found[2]) + int(delay or 0)
    days, minutes = divmod(total, 24 * 60)
    note = {1: " (next day)", -1: " (previous day)"}.get(days, "")
    return f"{minutes // 60:02d}:{minutes % 60:02d}{note}"


def station_eta(train_number, station_code, date=None):
    """A WhatsApp reply saying when the train is expected at the station."""
    code = station_code.strip().upper()
    station = next((s for s in fetch_route(train_number) if str(s.get("code", "")).upper() == code), None)
    if not station:
        raise LiveStatusError(f"Train {train_number} does not stop at {code}.")
    data = fetch_live_status(train_number, date)
    stop = _find_stop(data.get("stops") or [], station)
    if not stop:
        raise LiveStatusError(f"There is no live information for {code} on this train.")

    title = f"🚉 *{stop.get('stationName') or station.get('name')} ({code})*"
    lines = [title, f"🚆 *Train:* {train_number} {data.get('trainName') or ''}".rstrip()]
    state = stop.get("status")

    if state in ("passed", "current"):
        verb = "has already passed" if state == "passed" else "is at or has just left"
        lines.append(f"✅ The train {verb} this station.")
        if stop.get("departs"):
            lines.append(f"🕒 *Departure listed:* {stop['departs']} ({stop.get('date', '')})")
    else:
        # The live "arrives" time already includes the delay; the timetable is only a fallback.
        expected = stop.get("arrives") or _expected(station.get("arrival"), stop.get("delayMin"))
        if expected:
            lines.append(f"⏰ *Expected arrival:* {expected} ({stop.get('date', '')})".replace(" ()", ""))
        else:
            lines.append("⏰ *Expected arrival:* not available")
        if stop.get("delayStr"):
            lines.append(f"⏱️ *Delay expected there:* {stop['delayStr']}")

    place, status = data.get("currentLocation"), data.get("locationStatus")
    if place and status:
        lines.append(f"📍 *Now:* {status[0].upper()}{status[1:]} {place}")
    if data.get("lastUpdated"):
        lines.append(f"🔄 *Last updated:* {data['lastUpdated']}")
    return "\n".join(lines)


def _stop_line(stop):
    times = []
    if stop.get("arrives"):
        times.append(f"arr {stop['arrives']}")
    if stop.get("departs"):
        times.append(f"dep {stop['departs']}")
    line = f"• {stop.get('stationName', '?')} ({stop.get('date', '')})".replace(" ()", "")
    if times:
        line += ": " + ", ".join(times)
    if stop.get("delayStr"):
        line += f" [{stop['delayStr']}]"
    return line


def format_live_status(data):
    name = data.get("trainName") or ""
    lines = [f"🚆 *{' '.join(filter(None, [str(data.get('trainNumber', '')), name]))}*"]

    # The API sends the status as a phrase such as "departed from", to be read with the station.
    place, status = data.get("currentLocation"), (data.get("locationStatus") or "").strip()
    if place and status:
        lines.append(f"📍 *Current status:* {status[0].upper()}{status[1:]} {place}")
    else:
        lines.append(f"📍 *Current location:* {place or 'not available'}")
    if data.get("currentDelayStr"):
        lines.append(f"⏱️ *Delay:* {data['currentDelayStr']}")

    upcoming = [s for s in data.get("stops") or [] if s.get("status") == "upcoming"]
    if upcoming:
        lines += ["", "🔜 *Next stations:*"]
        lines += [_stop_line(stop) for stop in upcoming[:UPCOMING_SHOWN]]
        if len(upcoming) > UPCOMING_SHOWN:
            hidden = len(upcoming) - UPCOMING_SHOWN - 1
            if hidden:
                lines.append(f"…{hidden} more station{'s' if hidden > 1 else ''}")
            lines += ["", "🏁 *Destination:*", _stop_line(upcoming[-1])]

    if data.get("lastUpdated"):
        lines += ["", f"🕒 *Last updated:* {data['lastUpdated']}"]
    return "\n".join(lines)


if __name__ == "__main__":
    args = sys.argv[1:]
    if not 1 <= len(args) <= 3:
        sys.exit("Usage: python live_status.py <train_number> [station_code] [YYYY-MM-DD]")
    try:
        if len(args) > 1 and args[1].isalpha():
            print(station_eta(*args))
        else:
            print(format_live_status(fetch_live_status(*args)))
    except LiveStatusError as error:
        sys.exit(str(error))