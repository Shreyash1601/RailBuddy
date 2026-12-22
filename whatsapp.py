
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
