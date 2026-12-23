"""
Station alarm: WhatsApp alerts about 5 minutes before the destination, and again on arrival.

A background thread checks each alarm against the live running status. Alarms are saved in
alarms.json, so they survive a restart. Run the bot as a single process, or alerts repeat.
"""
import json
import os
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from live_status import IST, LiveStatusError, _find_stop, fetch_live_status, fetch_route
from whatsapp import send_whatsapp_to

FILE = Path(os.getenv("ALARM_FILE", Path(__file__).with_name("alarms.json")))
LEAD = timedelta(minutes=5)
GIVE_UP = timedelta(hours=3)     # after the expected arrival
WINDOW = timedelta(hours=23)     # WhatsApp allows free messages for 24h after the user's last one
MIN_WAIT, MAX_WAIT = 60, 600     # seconds between checks

_lock = threading.RLock()
_alarms = {}                     # phone -> alarm
_thread = None


def _save():
    temporary = FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(_alarms, indent=2), encoding="utf-8")
    os.replace(temporary, FILE)


def _load():
    try:
        _alarms.update(json.loads(FILE.read_text(encoding="utf-8")))
    except FileNotFoundError:
        pass
    except (ValueError, OSError) as error:
        print("Could not read saved alarms:", error)


def _expected(start_date, station, stop):
    """
    When the train will really arrive, going by the running status.

    The live "arrives" time already includes the delay. The timetable is used only if it is missing.
    """
    delay = int(stop.get("delayMin") or 0)
    for clock, live in ((stop.get("arrives"), True), (station.get("arrival"), False)):
        found = re.match(r"\s*(\d{1,2}):(\d{2})", str(clock or ""))
        if found:
            minutes = int(found[1]) * 60 + int(found[2])
            # "day" is the planned day of the run; a delay can carry the arrival past midnight.
            planned = (minutes - delay) % 1440 if live else minutes
            day = datetime.fromisoformat(start_date).replace(tzinfo=IST)
            return day + timedelta(days=int(stop.get("day") or 1) - 1, minutes=planned + delay)
    return None


def _reached(stop, data):
    if stop.get("status") == "passed":
        return True
    wording = (data.get("locationStatus") or "").lower()
    return stop.get("status") == "current" and not re.search(r"approach|yet to|towards", wording)


def _look_up(train, code, start_date):
    """(stop, expected arrival, reached) from the live data."""
    station = next((s for s in fetch_route(train) if str(s.get("code", "")).upper() == code), None)
    if not station:
        raise LiveStatusError(f"Train {train} does not stop at {code}.")
    data = fetch_live_status(train, start_date)
    stop = _find_stop(data.get("stops") or [], station)
    if not stop:
        raise LiveStatusError(f"There is no live information for {code} on this train.")
    return stop, _expected(start_date, station, stop), _reached(stop, data)


def create(phone, train, code, start_date=None):
    """Set (or replace) the user's alarm and return the confirmation message."""
    code = code.upper()
    start_date = start_date or datetime.now(IST).date().isoformat()
    stop, expected, reached = _look_up(train, code, start_date)
    if reached:
        raise LiveStatusError(f"The train has already reached {code}. If you mean a later run, "
                              "add the train's start date.")
    if not expected:
        raise LiveStatusError(f"No arrival time is available for {code}, so I can't set an alarm.")

    now = datetime.now(IST)
    if now > expected + GIVE_UP:
        raise LiveStatusError("That arrival time is already past. Check the train's start date.")

    name = stop.get("stationName") or code
    with _lock:
        _alarms[phone] = {"train": train, "code": code, "name": name, "start_date": start_date,
                          "expected": expected.isoformat(), "warned": False, "next_check": 0}
        _save()

    reply = (f"⏰ *Station alarm set*\n"
             f"🚆 *Train:* {train}\n"
             f"📍 *Destination:* {name} ({code})\n"
             f"🕒 *Expected arrival:* {expected.strftime('%H:%M, %d %b')}\n\n"
             "I'll message you about 5 minutes before, and again when the train arrives.\n"
             "Send CANCEL to remove the alarm.")
    if expected - now > WINDOW:
        reply += ("\n\n⚠️ This is more than 23 hours away. Please send me any message during "
                  "the last day of your journey, or WhatsApp will block the alert.")
    return reply


def cancel(phone):
    with _lock:
        removed = _alarms.pop(phone, None)
        if removed:
            _save()
    return removed is not None


def _check(phone, alarm):
    """Check one alarm, send whatever is due, and schedule the next check."""
    expected = datetime.fromisoformat(alarm["expected"])
    reached, delay = False, None
    try:
        stop, latest, reached = _look_up(alarm["train"], alarm["code"], alarm["start_date"])
        expected = latest or expected
        delay = stop.get("delayStr")
    except LiveStatusError as error:  # carry on with the last known time
        print("Alarm check failed:", error)

    now = datetime.now(IST)
    place = f"{alarm['name']} ({alarm['code']})"
    message, finished = None, False

    if reached:
        message, finished = f"✅ *Arrived:* train {alarm['train']} has reached {place}.", True
    elif now > expected + GIVE_UP:
        message = (f"⚠️ I couldn't confirm that train {alarm['train']} reached {place}. "
                   "The alarm has been closed.")
        finished = True
    elif not alarm["warned"] and now >= expected - LEAD:
        message = (f"⏰ *Station alarm:* {place} is coming up!\n"
                   f"Train {alarm['train']} is expected at {expected.strftime('%H:%M')}"
                   + (f" ({delay})" if delay else "") + ". Get ready to get down.")

    if message:
        send_whatsapp_to(phone, message)  # if this fails, the next check tries again

    with _lock:
        if _alarms.get(phone) is not alarm:  # cancelled or replaced meanwhile
            return
        if finished:
            del _alarms[phone]
        else:
            alarm["warned"] = alarm["warned"] or bool(message)
            alarm["expected"] = expected.isoformat()
            # Check less often when far away, every minute when close.
            until_warning = (expected - LEAD - now).total_seconds()
            wait = min(MAX_WAIT, max(MIN_WAIT, until_warning / 2))
            if not alarm["warned"] and until_warning > 0:
                wait = min(wait, max(20, until_warning))
            alarm["next_check"] = time.time() + wait
        _save()


def _tick():
    with _lock:
        due = [(phone, alarm) for phone, alarm in _alarms.items() if alarm["next_check"] <= time.time()]
    for phone, alarm in due:
        try:
            _check(phone, alarm)
        except Exception as error:
            print("Alarm error:", type(error).__name__, error)
            alarm["next_check"] = time.time() + MIN_WAIT


def _run():
    while True:
        _tick()
        time.sleep(10)


def start():
    """Load saved alarms and start the checking thread (once)."""
    global _thread
    if _thread is None:
        _load()
        _thread = threading.Thread(target=_run, daemon=True, name="station-alarm")
        _thread.start()