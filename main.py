
from fastapi import FastAPI, Form
from datetime import datetime

from irctc import get_vacancy
from whatsapp import send_whatsapp_to

app = FastAPI(title="RailBuddy")

# Temporary conversation state for each WhatsApp user
user_states = {}

MENU = (
    "🚆 Welcome to RailBuddy!\n"
    "Your travel-on-rails assistant.\n\n"
    "Please select an option:\n\n"
    "1️⃣ Get list of available berths\n"
    "2️⃣ Station Alarm\n\n"
    "Reply with 1 or 2."
)

DETAILS_PROMPT = (
    "Please enter your journey details in this format:\n\n"
    "Train number\n"
    "Boarding station code\n"
    "Boarding date (YYYY-MM-DD)\n"
    "Preferred class (ALL, 1A, 2A, 3A, SL, CC)\n\n"
    "Example:\n"
    "12182\n"
    "SGO\n"
    "2026-12-22\n"
    "ALL"
)

VALID_CLASSES = {"ALL", "1A", "2A", "3A", "SL", "CC"}


def format_vacancy_result(data):

    train_name = data.get("trainName", "Unknown")
    train_no = data.get("trainNumber", data.get("trainNo", "Unknown"))
    boarding = data.get("boardingStation", "Unknown")

    if data.get("code") == "TRAIN_JOURNEY_COMPLETED":
        return (
            "🚆 RAILBUDDY UPDATE\n\n"
            f"Train: {train_name}\n"
            f"Train No: {train_no}\n\n"
            "This train journey has already completed."
        )

    chart = data.get("chartStatus") or {}

    chart_prepared = chart.get(
        "isChartPrepared",
        data.get("isChartPrepared", False)
    )

    if not chart_prepared:
        return (
            "🚆 RAILBUDDY UPDATE\n\n"
            f"Train: {train_name}\n"
            f"Train No: {train_no}\n"
            f"Boarding Station: {boarding}\n\n"
            "The chart has not been prepared yet."
        )

    count = data.get("totalVacantBerths", 0)
    vacancies = data.get("vacantBerths") or []

    message = (
        "🚆 RAILBUDDY VACANCY REPORT\n\n"
        f"Train: {train_name}\n"
        f"Train No: {train_no}\n"
        f"Boarding Station: {boarding}\n"
        "Chart Status: Prepared\n\n"
        f"Total Vacant Berths: {count}\n\n"
    )

    if vacancies:
        message += "Available berth details:\n\n"

        for berth in vacancies:
            coach = berth.get(
                "coachName",
                berth.get("coach", "N/A")
            )

            berth_number = berth.get(
                "berthNumber",
                berth.get("seatNumber", "N/A")
            )

            message += (
                f"Coach: {coach}\n"
                f"Berth Number: {berth_number}\n\n"
            )

    elif count > 0:
        message += (
            "The API reports vacant berths, "
            "but individual berth details are unavailable."
        )

    else:
        message += "No vacant berths reported currently."

    return message


def send_menu(phone):
    send_whatsapp_to(phone, MENU)


@app.get("/")
async def home():
    return {
        "application": "RailBuddy",
        "status": "running"
    }


@app.post("/whatsapp")
async def whatsapp_webhook(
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
            send_whatsapp_to(phone, DETAILS_PROMPT)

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
                send_whatsapp_to(phone, DETAILS_PROMPT)
                return {"status": "invalid_format"}

            train_no, station, journey_date, travel_class = details

            travel_class = travel_class.upper()
            station = station.upper()

            if not train_no.isdigit():
                send_whatsapp_to(
                    phone,
                    "Invalid train number. Please try again."
                )
                return {"status": "invalid_train"}

            if travel_class not in VALID_CLASSES:
                send_whatsapp_to(
                    phone,
                    "Invalid class. Choose ALL, 1A, 2A, 3A, SL or CC."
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

            send_whatsapp_to(
                phone,
                "🔍 Fetching vacancy information...\n"
                "Please wait."
            )

            data = get_vacancy(
                train_no=train_no,
                boarding_station=station,
                journey_date=journey_date,
                travel_class=travel_class
            )

            if not data.get("success") and data.get("code") != "TRAIN_JOURNEY_COMPLETED":
                raise Exception(
                    data.get("message", "Vacancy API request failed")
                )

            result = format_vacancy_result(data)

            send_whatsapp_to(phone, result)

            # Return passenger to main menu
            user_states[phone] = "menu"
            send_menu(phone)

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
