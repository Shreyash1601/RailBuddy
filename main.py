import threading
import time
from datetime import datetime, timedelta, timezone

from fastapi import BackgroundTasks, FastAPI, Form

from formatter import format_vacancy
from vacancy_api import VacancyAPIError, fetch_vacancy
from whatsapp import send_whatsapp_to

app = FastAPI(title="RailBuddy")

# Temporary conversation state for each WhatsApp user
user_states = {}

active_searches = set()                 # users with a search in progress
search_slot = threading.Semaphore(1)    # the service runs one search at a time

IST = timezone(timedelta(hours=5, minutes=30))

MENU = (
    "🚆 Welcome to RailBuddy!\n"
    "Your travel-on-rails assistant.\n\n"
    "Please select an option:\n\n"
    "1️⃣ Get list of available berths\n"
    "2️⃣ Station Alarm\n\n"
    "Reply with 1 or 2."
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
    From: str = Form(...),
    Body: str = Form(...)
):

    phone = From.strip()
    user_message = Body.strip()
    choice = user_message.lower()

    print(f"Message from {phone}: {user_message}")

    try:

        # Main menu
        if choice in ["hi", "hello", "hey", "menu", "start", "0"]:
            user_states[phone] = "menu"
            send_menu(phone)

        # Menu option 1
        elif choice == "1":
            user_states[phone] = "awaiting_details"
            send_whatsapp_to(phone, details_prompt())

        # Menu option 2
        elif choice == "2":
            user_states[phone] = "menu"

            send_whatsapp_to(
                phone,
                "⏰ Station Alarm is coming soon!\n\n"
                "This feature will notify you before "
                "your train reaches a selected station."
            )

            send_menu(phone)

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
