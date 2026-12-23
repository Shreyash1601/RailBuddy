import time

from twilio.rest import Client

from config import (
    TWILIO_ACCOUNT_SID,
    TWILIO_AUTH_TOKEN,
    TWILIO_WHATSAPP_NUMBER
)


# Initialize Twilio client
client = Client(
    TWILIO_ACCOUNT_SID,
    TWILIO_AUTH_TOKEN
)


def send_whatsapp_to(phone_number: str, message: str):
    """
    Send a WhatsApp message to the specified passenger.
    """

    try:
        result = client.messages.create(
            from_=TWILIO_WHATSAPP_NUMBER,
            to=phone_number,
            body=message
        )

        print(f"WhatsApp message submitted successfully: {result.sid}")

        return result.sid

    except Exception as error:
        print(f"WhatsApp sending failed: {error}")
        raise


def delete_media(message_sid: str, media_url: str) -> bool:
    """Delete a received file from Twilio. Twilio may need a moment before it allows this."""
    media_sid = media_url.rstrip("/").split("/")[-1]

    for attempt in range(4):
        try:
            client.messages(message_sid).media(media_sid).delete()
            return True
        except Exception as error:
            print(f"Could not delete media (try {attempt + 1}): {error}")
            time.sleep(3)

    return False
