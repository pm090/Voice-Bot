# Pretty Good AI — Voice Bot Challenge

An automated voice bot that calls the Pretty Good AI test line
(+1-805-439-8008), simulates realistic patient scenarios, records and
transcribes the conversation, and analyzes each call for bugs or quality
issues.

## Architecture

The system has three components. The **Orchestrator** (`orchestrator.py`)
generates diverse test scenarios from `test_plan.md` using Gemini, then
places one outbound call per scenario. The **Call Bot** (`server.py` +
`gemini_bridge.py`) is a FastAPI server that receives Twilio's Media Stream
over WebSocket, bridges audio bidirectionally with the Gemini Live API
(handling 8kHz↔16kHz/24kHz audio conversion and real-time turn-taking), and
saves a transcript per call. The **Transcription Analysis Bot**
(`analyzer.py`) reviews each transcript with Gemini to flag bugs or quality
issues, which the Orchestrator compiles into a final bug report.

This design was chosen to separate concerns cleanly: the Call Bot only needs
to worry about real-time audio plumbing, while scenario generation and
analysis are simple, swappable LLM prompt calls that don't need to run in the
same latency-sensitive loop as the live call.

## Setup

1. Clone the repo and install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and fill in your credentials:
   ```bash
   cp .env.example .env
   ```
3. Start an ngrok tunnel (or deploy the server) and set `SERVER_BASE_URL`
   in `.env` to the public HTTPS URL.
4. Configure your Twilio phone number's voice webhook to point to
   `{SERVER_BASE_URL}/twiml`.

## Run

Start the server:
```bash
uvicorn server:app --host 0.0.0.0 --port 8000 --reload
```

In a separate terminal, run the orchestrator to place a full batch of test
calls, collect transcripts/recordings, and generate a bug report:
```bash
python orchestrator.py
```

For a single manual test call during development:
```bash
python make_call.py --scenario scheduling
```

## Outputs

- `transcripts/` — one `.txt` file per call
- `recordings/` — one `.mp3` per call
- `reports/bug_report_<timestamp>.md` — compiled bug report across all calls

## Environment Variables

See `.env.example` for the full list. Key ones:
- `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_PHONE_NUMBER` — Twilio credentials
- `GEMINI_API_KEY` — Gemini API key
- `SERVER_BASE_URL` — public URL of your running server (ngrok or deployed)
- `TEST_TARGET_NUMBER` — the challenge's test line, +18054398008
- `NUM_SCENARIOS` — how many scenarios the Orchestrator generates per run