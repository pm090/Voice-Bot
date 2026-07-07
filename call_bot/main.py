"""
Places an outbound Twilio call for a given scenario.
Usage: python main.py --scenario scheduling
"""
import argparse
import os
from dotenv import load_dotenv
from twilio.rest import Client
from twilio.base.exceptions import TwilioRestException

load_dotenv()

ALLOWED_TARGET_NUMBER = "+14705058154"


def _normalize_phone_number(phone_number: str) -> str:
    return "+" + "".join(char for char in phone_number if char.isdigit())


def place_call(scenario: str):
    client = Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"])
    base_url = os.environ["SERVER_BASE_URL"].rstrip("/")
    target = _normalize_phone_number(os.environ.get("TARGET_NUMBER", ALLOWED_TARGET_NUMBER))

    if target != ALLOWED_TARGET_NUMBER:
        raise ValueError(
            f"Refusing to call {target}. Challenge calls are restricted to "
            f"{ALLOWED_TARGET_NUMBER}."
        )

    try:
        call = client.calls.create(
            to=target,
            from_=os.environ["TWILIO_PHONE_NUMBER"],
            url=f"{base_url}/twiml?scenario={scenario}",
        )
    except TwilioRestException as exc:
        if exc.code == 573002:
            raise RuntimeError(
                "Twilio refused the call because this appears to be a trial "
                "account calling an unverified recipient. Upgrade the Twilio "
                "account, or use an account allowed to place voice calls to "
                f"{ALLOWED_TARGET_NUMBER}."
            ) from exc
        raise

    print(f"Call started. SID={call.sid} scenario={scenario}")
    return call.sid

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", default="scheduling", help="Scenario name (matches personas/<name>.txt)")
    args = parser.parse_args()
    place_call(args.scenario)
