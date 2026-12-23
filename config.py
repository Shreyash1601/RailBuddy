import os
from dotenv import load_dotenv

load_dotenv()

# The only source of vacancy data
VACANCY_API_URL = (os.getenv("VACANCY_API_URL")
                   or "https://railway-chart-vacancy-microservice.onrender.com").rstrip("/")
# Needed only if the service was deployed with SERVICE_API_KEY set
VACANCY_API_KEY = os.getenv("VACANCY_API_KEY")

TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID")
TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN")

TWILIO_WHATSAPP_NUMBER = os.getenv("TWILIO_WHATSAPP_NUMBER")
MY_WHATSAPP_NUMBER = os.getenv("MY_WHATSAPP_NUMBER")

# Live running status (api.irctc.dev). Keep the key in .env only, never in the code.
IRCTC_API_KEY = os.getenv("IRCTC_API_KEY")
