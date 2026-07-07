"""
server.py - FastAPI server that handles Twilio Media Stream WebSocket connections
and bridges audio to Gemini Live API for the AI call-bot testing harness.
"""

import os
import time
import datetime
import json
import base64
import urllib.parse
import asyncio
from pathlib import Path

from fastapi import FastAPI, WebSocket, Request
from fastapi.responses import Response
from dotenv import load_dotenv

from gemini_bridge import run_gemini_bridge

load_dotenv()

app = FastAPI()

TRANSCRIPTS_DIR = str(Path(__file__).parent / "transcripts")
SERVER_BASE_URL = os.environ.get("SERVER_BASE_URL", "")


def _esc(s: str) -> str:
    return (
        s.replace("&", "&amp;")
        .replace('"', "&quot;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


@app.post("/twiml")
async def twiml(request: Request):
    """
    Twilio calls this endpoint to get instructions for the call.
    We tell it to open a bidirectional media stream to our /media-stream websocket.

    IMPORTANT: Twilio does NOT reliably forward query-string params on the
    <Stream url="..."> attribute. Custom data must be passed via <Parameter>
    child tags instead, which arrive in the "start" event's customParameters
    field once the websocket connects.
    """
    scenario_id = request.query_params.get("scenario_id", request.query_params.get("scenario", "scheduling"))
    persona = request.query_params.get("persona", scenario_id)
    ts = request.query_params.get("ts", "")

    ws_url = SERVER_BASE_URL.replace("https://", "wss://").replace("http://", "ws://")
    stream_url = f"{ws_url}/media-stream"

    twiml_response = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
    <Connect>
        <Stream url="{stream_url}">
            <Parameter name="scenario_id" value="{_esc(scenario_id)}" />
            <Parameter name="persona" value="{_esc(persona)}" />
            <Parameter name="ts" value="{_esc(ts)}" />
        </Stream>
    </Connect>
</Response>"""

    return Response(content=twiml_response, media_type="text/xml")


@app.post("/call-status")
async def call_status(request: Request):
    """
    Twilio calls this endpoint with call status updates (completed, failed, etc).
    Requires python-multipart installed (pip install python-multipart).
    """
    form = await request.form()
    call_sid = form.get("CallSid")
    call_status = form.get("CallStatus")
    call_duration = form.get("CallDuration")
    print(f"[server] call-status update: sid={call_sid} status={call_status} duration={call_duration}")
    return Response(content="", media_type="text/xml")


@app.websocket("/media-stream")
async def media_stream(websocket: WebSocket):
    """
    Handles the live bidirectional audio stream from Twilio.
    Bridges audio to/from Gemini Live API and records the transcript.

    Twilio sends a "connected" event BEFORE the "start" event, and
    scenario_id/persona/ts arrive as customParameters inside "start" (NOT
    on the connection URL, which Twilio does not reliably forward). So we
    loop, discarding "connected" and any other non-start events, until we
    see "start" or give up after a few tries / timeout.

    Wrapped in try/finally so the transcript is ALWAYS written, even if
    run_gemini_bridge throws an exception mid-call.
    """
    await websocket.accept()
    print("[server] WebSocket connected, waiting for start event...")

    scenario_id = "scheduling"
    persona = "scheduling"
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

    transcript_lines = []
    stream_sid_holder = {}

    first_message = None
    try:
        for _ in range(5):
            raw = await asyncio.wait_for(websocket.receive_text(), timeout=10)
            msg = json.loads(raw)
            event = msg.get("event")
            print(f"[server] Pre-bridge event received: {event}")

            if event == "start":
                first_message = msg
                custom_params = msg.get("start", {}).get("customParameters", {})
                scenario_id = custom_params.get("scenario_id", scenario_id)
                persona = urllib.parse.unquote(custom_params.get("persona", persona))
                ts = custom_params.get("ts") or ts

                stream_sid = msg.get("start", {}).get("streamSid")
                if stream_sid:
                    stream_sid_holder["streamSid"] = stream_sid
                break
            # else: e.g. "connected" -- not useful for params, keep waiting
    except Exception as exc:
        print(f"[server] Failed to read start event / customParameters: {exc!r}")

    print(f"[server] scenario_id={scenario_id}")
    print(f"[server] persona={persona}")
    print(f"[server] ts={ts}")

    try:
        await run_gemini_bridge(
            websocket,
            persona,
            transcript_lines,
            stream_sid_holder,
            pending_first_message=first_message,
        )
    except Exception as exc:
        import traceback
        print(f"[server] ERROR in run_gemini_bridge: {exc!r}")
        traceback.print_exc()
    finally:
        os.makedirs(TRANSCRIPTS_DIR, exist_ok=True)
        filename = f"{scenario_id}_{ts}.txt"
        filepath = os.path.join(TRANSCRIPTS_DIR, filename)

        try:
            with open(filepath, "w") as f:
                if transcript_lines:
                    f.write("\n".join(transcript_lines))
                else:
                    f.write("[no transcript lines captured]")
            print(f"[server] Transcript saved: {filepath} ({len(transcript_lines)} lines)")
        except Exception as write_exc:
            print(f"[server] FAILED to write transcript: {write_exc!r}")

        try:
            await websocket.close()
        except Exception:
            pass


@app.get("/health")
async def health():
    return {"status": "ok"}
