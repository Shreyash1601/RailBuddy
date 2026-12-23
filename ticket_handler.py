"""Download a ticket sent on WhatsApp, read it, reply, and delete the image."""
import os
import shutil
import tempfile
import threading
from datetime import date
from urllib.parse import urlparse

import requests

from config import TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN
from ticket_reader import ESSENTIAL, read_ticket
from whatsapp import delete_media, send_whatsapp_to

IMAGE_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
MAX_BYTES = 10 * 1024 * 1024
ocr_slot = threading.Semaphore(1)  # OCR is heavy, so one ticket at a time


def _download(url, path):
    # Our Twilio password goes with this request, so never send it anywhere else.
    parts = urlparse(url)
    if parts.scheme != "https" or parts.hostname != "api.twilio.com":
        raise ValueError("Unexpected media address")
    with requests.get(url, auth=(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN), stream=True, timeout=30) as response:
        response.raise_for_status()
        size = 0
        with open(path, "wb") as file:
            for chunk in response.iter_content(65536):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ValueError("Image is too large")
                file.write(chunk)


def _pretty(day):
    return date.fromisoformat(day).strftime("%d %b %Y") if day else "not found"


def _station(station, time):
    if not station:
        return "not found"
    return f"{station['name']} ({station['code']})" + (f" at {time}" if time else "")


def _passengers(passengers):
    if not passengers:
        return ["💺 *Coach and seat:* not found"]
    lines = []
    for number, p in enumerate(passengers, 1):
        label = f"Passenger {number}" if len(passengers) > 1 else "Seat"
        if p["status"] == "CNF":
            text = f"Coach {p['coach'] or 'not found'}, Seat {p['seat'] or 'not found'}"
        else:
            text = f"{p['status']} (not confirmed)"
        lines.append(f"💺 *{label}:* {text}")
    return lines


def format_ticket(details):
    missing = any(not details[key] for key in ESSENTIAL)
    lines = [
        "🎫 *Ticket details*",
        f"🔖 *PNR:* {details['pnr'] or 'not found'}",
        f"🚆 *Train number:* {details['train_number'] or 'not found'}",
        f"📅 *Journey date:* {_pretty(details['journey_date'])}",
        f"🟢 *Boarding:* {_station(details['boarding_station'], details['departure_time'])}",
        f"📍 *Destination:* {_station(details['destination'], details.get('arrival_time'))}",
        *_passengers(details["passengers"]),
        "",
        "Please check these against your ticket.",
    ]
    if missing:
        lines.append("Some details could not be read. Send a sharper, straight, full picture to try again.")
    lines.append("🗑️ The ticket image has been deleted.")
    return "\n".join(lines)


def process_ticket(phone, message_sid, media_url, content_type, extra_media=()):
    """Runs in a worker thread. The image is removed whether or not reading succeeds."""
    folder = tempfile.mkdtemp(prefix="ticket_")
    details, problem = None, None
    try:
        suffix = IMAGE_TYPES.get(content_type)
        if not suffix:
            problem = "Please send the ticket as a photo or screenshot (JPG or PNG), not a PDF or other file."
        else:
            path = os.path.join(folder, "ticket" + suffix)
            _download(media_url, path)
            with ocr_slot:
                details = read_ticket(path)
    except Exception as error:
        print("Ticket error:", type(error).__name__)  # no ticket details in the log
        problem = "Sorry! We couldn't read that ticket. Please try again."
    finally:
        shutil.rmtree(folder, ignore_errors=True)  # our copy
        deleted = True
        for url in (media_url, *extra_media):      # Twilio's copies
            deleted = delete_media(message_sid, url) and deleted

    reply = problem or format_ticket(details)
    if not deleted:
        reply = reply.replace("🗑️ The ticket image has been deleted.",
                              "⚠️ We could not delete the image from our messaging provider.")
    try:
        send_whatsapp_to(phone, reply)
    except Exception as error:
        print("WhatsApp sending error:", str(error))
