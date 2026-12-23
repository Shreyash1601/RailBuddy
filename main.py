import threading
import time
from datetime import datetime, timedelta, timezone

from fastapi import BackgroundTasks, FastAPI, Form, Request

import station_alarm
from formatter import format_vacancy
from live_status import LiveStatusError, fetch_live_status, format_live_status, station_eta
from ticket_handler import process_ticket
from vacancy_api import VacancyAPIError, fetch_vacancy
from whatsapp import send_whatsapp_to

app = FastAPI(title="RailBuddy")
station_alarm.start()                   # watches saved alarms in the background

# Temporary conversation state for each WhatsApp user
user_states = {}
eta_trains = {}                         # user -> (train number, start date) for ETA questions

active_searches = set()                 # users with a search in progress
search_slot = threading.Semaphore(1)    # the service runs one search at a time

IST = timezone(timedelta(hours=5, minutes=30))

MENU = (
    "🚆 Welcome to RailBuddy!\n"
    "Your travel-on-rails assistant.\n\n"
    "Please select an option:\n\n"
    "1️⃣ Get list of available berths\n"
    "2️⃣ Station Alarm\n"
    "3️⃣ Read my ticket\n"
    "4️⃣ Live train running status\n\n"
    "Reply with 1, 2, 3 or 4."
)

def details_prompt():
    today = datetime.now(IST).date().isoformat()
    return (
        "Please enter your journey details in this format:\n\n"
        "Train number\n"
        "Boarding station code\n"
        "Train start date (YYYY-MM-DD): yesterday, today or tomorrow\n"
        "Preferred class (ALL, 1A, 2A, 3A, 3E, SL, CC)\n\n"
        "Example:\n"
        "12182\n"
        "SGO\n"
        f"{today}\n"
        "ALL"
    )


VALID_CLASSES = {"ALL", "1A", "2A", "3A", "3E", "SL", "CC"}


def send_menu(phone):
    send_whatsapp_to(phone, MENU)


def failure_reply(error, station):
    """Turn a lookup error into a message that is safe to show a passenger."""
    status = getattr(error, "status", None)
    text = str(error)
    if status == 404 and "station list" in text:
        return f"Sorry! {station} is not a boarding station for this train."
    if status == 404 and "class" in text:
        return "Sorry! That class is not on this train's chart. Try ALL."
    if status == 422:
        return "Sorry! Please check your details. The date must be yesterday, today or tomorrow."
    if status == 429:
        return "Sorry! The service is busy. Please try again in a few minutes."
    return (
        "Sorry! We couldn't get the vacancy details.\n"
        "The chart may not be prepared yet. Please try again later."
    )


LIVE_PROMPT = (
    "🛰️ Send the train number.\n"
    "If the train started on another day, add its start date on a new line (YYYY-MM-DD).\n\n"
    "Example:\n"
    "12557"
)


ETA_PROMPT = "⏰ Send a station code (for example GKP) to get the expected arrival there, or 0 for the menu."


def run_eta(phone, train_no, station, start_date):
    """Fetch and send the expected arrival at one station. Runs in a worker thread."""
    try:
        reply = station_eta(train_no, station, start_date)
    except LiveStatusError as error:
        reply = f"Sorry! {error}"
    except Exception as error:
        print("Live status error:", str(error))
        reply = "Sorry! Something went wrong. Please try again."

    try:
        send_whatsapp_to(phone, reply)
        send_whatsapp_to(phone, ETA_PROMPT)
    except Exception as send_error:
        print("WhatsApp sending error:", str(send_error))


ALARM_PROMPT = (
    "⏰ Send your train number and destination station code, each on a new line.\n"
    "If the train started on another day, add its start date (YYYY-MM-DD).\n\n"
    "Example:\n"
    "12557\n"
    "GKP"
)


def run_alarm_setup(phone, train_no, station, start_date):
    """Set a station alarm. Runs in a worker thread."""
    try:
        reply = station_alarm.create(phone, train_no, station, start_date)
    except LiveStatusError as error:
        reply = f"Sorry! {error}"
    except Exception as error:
        print("Alarm error:", str(error))
        reply = "Sorry! I couldn't set the alarm. Please try again."

    try:
        send_whatsapp_to(phone, reply)
        send_menu(phone)
    except Exception as send_error:
        print("WhatsApp sending error:", str(send_error))


def run_live_status(phone, train_no, start_date):
    """Fetch and send the running status. Runs in a worker thread."""
    found = False
    try:
        reply = format_live_status(fetch_live_status(train_no, start_date))
        found = True
    except LiveStatusError as error:
        reply = f"Sorry! {error}"
    except Exception as error:
        print("Live status error:", str(error))
        reply = "Sorry! Something went wrong. Please try again."

    try:
        send_whatsapp_to(phone, reply)
        if found:
            eta_trains[phone] = (train_no, start_date)
            user_states[phone] = "awaiting_station"
            send_whatsapp_to(phone, ETA_PROMPT)
        else:
            send_menu(phone)
    except Exception as send_error:
        print("WhatsApp sending error:", str(send_error))


def run_lookup(phone, train_no, station, journey_date, travel_class):
    """Ask the vacancy service and send the answer on WhatsApp. Runs in a worker thread."""
    try:
        with search_slot:
            data = fetch_vacancy(train_no, journey_date, station, travel_class)

        for number, message in enumerate(format_vacancy(data)):
            if number:
                time.sleep(3)  # keeps the parts in order and within Twilio's sandbox rate
            send_whatsapp_to(phone, message)

    except Exception as error:
        print("RailBuddy error:", str(error))

        try:
            reply = failure_reply(error, station) if isinstance(error, VacancyAPIError) else (
                "Sorry! Something went wrong. Please try again."
            )
            send_whatsapp_to(phone, reply)
        except Exception as send_error:
            print("WhatsApp sending error:", str(send_error))

    finally:
        active_searches.discard(phone)

        try:
            send_menu(phone)
        except Exception as send_error:
            print("WhatsApp sending error:", str(send_error))


@app.get("/")
async def home():
    return {
        "application": "RailBuddy",
        "status": "running"
    }


@app.post("/whatsapp")
async def whatsapp_webhook(
    background_tasks: BackgroundTasks,
    request: Request,
    From: str = Form(...),
    Body: str = Form(""),          # empty when only a picture is sent
    NumMedia: int = Form(0),
    MessageSid: str = Form("")
):

    phone = From.strip()
    user_message = Body.strip()
    choice = user_message.lower()

    print(f"Message from {phone}: {user_message}")

    try:

        # A picture is treated as a ticket, at any point in the conversation
        if NumMedia > 0:
            form = await request.form()
            urls = [form[f"MediaUrl{i}"] for i in range(NumMedia)]
            user_states[phone] = "menu"
            send_whatsapp_to(phone, "🎫 Reading your ticket. Please wait...")
            background_tasks.add_task(
                process_ticket,
                phone,
                MessageSid,
                urls[0],
                form.get("MediaContentType0", ""),
                urls[1:]
            )

        # Main menu
        elif choice in ["hi", "hello", "hey", "menu", "start", "0"]:
            user_states[phone] = "menu"
            send_menu(phone)

        # Menu option 1
        elif choice == "1":
            user_states[phone] = "awaiting_details"
            send_whatsapp_to(phone, details_prompt())

        # Menu option 2
        elif choice == "2":
            user_states[phone] = "awaiting_alarm"
            send_whatsapp_to(phone, ALARM_PROMPT)

        # Remove the station alarm
        elif choice == "cancel":
            user_states[phone] = "menu"
            send_whatsapp_to(
                phone,
                "Your station alarm is cancelled." if station_alarm.cancel(phone)
                else "You have no station alarm set."
            )
            send_menu(phone)

        # Train number and destination for the alarm
        elif user_states.get(phone) == "awaiting_alarm":

            parts = user_message.upper().split()

            try:
                if not (len(parts) in (2, 3) and len(parts[0]) == 5 and parts[0].isdigit()
                        and parts[1].isalpha() and len(parts[1]) <= 5):
                    raise ValueError
                start_date = parts[2] if len(parts) == 3 else None
                if start_date:
                    datetime.strptime(start_date, "%Y-%m-%d")
            except ValueError:
                send_whatsapp_to(phone, ALARM_PROMPT)
                return {"status": "invalid_format"}

            user_states[phone] = "menu"
            send_whatsapp_to(phone, "⏳ Setting your alarm...")
            background_tasks.add_task(run_alarm_setup, phone, parts[0], parts[1], start_date)

        # Menu option 3
        elif choice == "3":
            user_states[phone] = "menu"
            send_whatsapp_to(
                phone,
                "🎫 Send a clear photo or screenshot of your ticket.\n"
                "The image is deleted after it is read."
            )

        # Menu option 4
        elif choice == "4":
            user_states[phone] = "awaiting_live"
            send_whatsapp_to(phone, LIVE_PROMPT)

        # Train number (and optional start date) for live status
        elif user_states.get(phone) == "awaiting_live":

            parts = user_message.split()

            try:
                if not (1 <= len(parts) <= 2 and parts[0].isdigit() and len(parts[0]) == 5):
                    raise ValueError
                start_date = parts[1] if len(parts) == 2 else None
                if start_date:
                    datetime.strptime(start_date, "%Y-%m-%d")
            except ValueError:
                send_whatsapp_to(phone, LIVE_PROMPT)
                return {"status": "invalid_format"}

            user_states[phone] = "menu"
            send_whatsapp_to(phone, "🔍 Checking live status...")
            background_tasks.add_task(run_live_status, phone, parts[0], start_date)

        # Station code after a live status reply
        elif user_states.get(phone) == "awaiting_station" and phone in eta_trains:

            code = user_message.upper()

            if not (code.isalpha() and code.isascii() and len(code) <= 5):
                send_whatsapp_to(phone, ETA_PROMPT)
                return {"status": "invalid_station"}

            train_no, start_date = eta_trains[phone]
            background_tasks.add_task(run_eta, phone, train_no, code, start_date)

        # Passenger journey details
        elif user_states.get(phone) == "awaiting_details":

            details = [
                line.strip()
                for line in user_message.splitlines()
                if line.strip()
            ]

            if len(details) != 4:
                send_whatsapp_to(phone, details_prompt())
                return {"status": "invalid_format"}

            train_no, station, journey_date, travel_class = details

            travel_class = travel_class.upper()
            station = station.upper()

            if not (train_no.isdigit() and len(train_no) == 5):
                send_whatsapp_to(
                    phone,
                    "Invalid train number. Please try again."
                )
                return {"status": "invalid_train"}

            if travel_class not in VALID_CLASSES:
                send_whatsapp_to(
                    phone,
                    "Invalid class. Choose ALL, 1A, 2A, 3A, 3E, SL or CC."
                )
                return {"status": "invalid_class"}

            try:
                datetime.strptime(journey_date, "%Y-%m-%d")
            except ValueError:
                send_whatsapp_to(
                    phone,
                    "Invalid date. Please use YYYY-MM-DD."
                )
                return {"status": "invalid_date"}

            if phone in active_searches:
                send_whatsapp_to(
                    phone,
                    "Your last search is still running. Please wait."
                )
                return {"status": "busy"}

            send_whatsapp_to(
                phone,
                "🔍 Fetching vacancy information...\n"
                "This can take up to 3 minutes."
            )

            # Reply to Twilio now; the search runs after this response.
            active_searches.add(phone)
            user_states[phone] = "menu"
            background_tasks.add_task(
                run_lookup,
                phone,
                train_no,
                station,
                journey_date,
                travel_class
            )

        # Unknown input
        else:
            user_states[phone] = "menu"

            send_whatsapp_to(
                phone,
                "I didn't understand that command."
            )

            send_menu(phone)

        return {"status": "success"}

    except Exception as error:

        print("RailBuddy error:", str(error))

        user_states[phone] = "menu"

        try:
            send_whatsapp_to(
                phone,
                "Sorry! We couldn't fetch your train details.\n"
                "Please try again."
            )
            send_menu(phone)

        except Exception as send_error:
            print("WhatsApp sending error:", str(send_error))

        return {"status": "error"}