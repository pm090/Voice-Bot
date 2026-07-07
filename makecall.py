'''
    FOR MANUAL TESTING PURPOSES ONLY
'''
import os
from dotenv import load_dotenv
from twilio.rest import Client


load_dotenv()

client = Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"])

call = client.calls.create(
    url="https://provoking-expire-degree.ngrok-free.dev/twiml?scenario=scheduling",
    to=os.environ["TARGET_NUMBER"],
    from_=os.environ["TWILIO_PHONE_NUMBER"]
)

print("Call SID:", call.sid)
