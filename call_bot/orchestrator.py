"""
Orchestrator: generates test scenarios, triggers calls via the Call Bot
(server.py + gemini_bridge.py), collects transcripts and recordings, sends
each transcript to the Analysis Bot, and compiles a final bug report.
"""

from __future__ import annotations

import json
import os
import time
import urllib.parse
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import requests
from dotenv import load_dotenv
from google import genai
from twilio.rest import Client

from analyzer import analyze_transcript

load_dotenv(override=True)

BASE_DIR = Path(__file__).parent
TRANSCRIPTS_DIR = BASE_DIR / "transcripts"
RECORDINGS_DIR = BASE_DIR / "recordings"
REPORTS_DIR = BASE_DIR / "reports"

TEST_PLAN = """
Cover a variety of realistic patient scenarios for a healthcare voice agent:
- Simple appointment scheduling
- Rescheduling or canceling an existing appointment
- Medication refill requests
- Questions about office hours, locations, and insurance
- Edge cases: interruptions, unclear or ambiguous requests, unusual scenarios
"""
NUM_SCENARIOS = int(os.environ.get("NUM_SCENARIOS", "10"))


def generate_scenarios(test_plan: str, num_scenarios: int, max_retries: int = 4) -> list[dict]:
    client = genai.Client(
        api_key=os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    )

    prompt = f"""
You are designing test scenarios for a QA voice bot that will call a healthcare
AI agent and act as a realistic patient. Based on the test plan below, generate
{num_scenarios} distinct, concrete scenarios. Decide the distribution across
categories yourself based on what's most useful to test.

Test plan:
{test_plan}

Return ONLY a JSON array, no markdown formatting, where each item has:
- "id": short slug, lowercase, underscores only (e.g. "reschedule_conflict")
- "category": one of scheduling, reschedule_cancel, refill, questions, edge_case
- "description": one sentence describing the scenario for internal tracking
- "persona_instruction": a detailed instruction for the AI caller describing
  exactly what it wants, how it should phrase things, and any quirks like
  interrupting or being vague. Make it sound like a real patient, not a script.
"""

    last_exc = None
    for attempt in range(max_retries):
        try:
            response = client.models.generate_content(
                model=os.environ.get("GEMINI_TEXT_MODEL", "gemini-2.5-flash"),
                contents=prompt,
            )
            text = response.text.strip()
            if text.startswith("```"):
                text = text.split("```")[1]
                if text.startswith("json"):
                    text = text[4:]
            return json.loads(text)
        except Exception as exc:
            last_exc = exc
            wait = 2 ** attempt * 5
            print(f"[orchestrator] generate_scenarios failed (attempt {attempt+1}/{max_retries}): {exc}")
            print(f"[orchestrator] Retrying in {wait}s...")
            time.sleep(wait)

    raise last_exc


def place_call(scenario: dict, base_url: str, timestamp: str) -> str:
    client = Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"])

    persona_encoded = urllib.parse.quote(scenario["persona_instruction"])
    twiml_url = (
        f"{base_url}/twiml?scenario_id={scenario['id']}"
        f"&persona={persona_encoded}"
        f"&ts={timestamp}"
    )

    call = client.calls.create(
        url=twiml_url,
        to=os.environ["TEST_TARGET_NUMBER"],
        from_=os.environ["TWILIO_PHONE_NUMBER"],
        record=True,
        status_callback=f"{base_url}/call-status",
    )
    return call.sid


def wait_for_call_completion(call_sid: str, timeout: int = 360) -> dict:
    """
    Polls Twilio for call status until it reaches a terminal state or times out.
    Wraps each fetch in try/except so a transient network blip doesn't crash
    the whole orchestrator -- it just retries on the next loop iteration.
    Logs in-progress status and consecutive failures so it's obvious whether
    a timeout was a real long call or a sustained network/API outage.
    """
    client = Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"])
    start = time.time()
    consecutive_failures = 0

    while time.time() - start < timeout:
        try:
            call = client.calls(call_sid).fetch()
            consecutive_failures = 0
            if call.status in ("completed", "failed", "busy", "no-answer", "canceled"):
                return {"status": call.status, "duration": call.duration}
        except Exception as exc:
            consecutive_failures += 1
            print(f"[orchestrator] calls.fetch() failed ({consecutive_failures} in a row): {exc}")
        time.sleep(5)

    print(f"[orchestrator] Gave up waiting on call {call_sid} after {timeout}s ({consecutive_failures} consecutive fetch failures at end)")
    return {"status": "timeout", "duration": None}


def download_recording(call_sid: str, scenario_id: str, timestamp: str, retries: int = 8, delay: float = 3.0) -> str | None:
    """
    Downloads the Twilio recording using the SAME timestamp used for the
    transcript filename, so filenames pair up exactly. Waits for the
    recording's status to actually be "completed" (not just present in the
    list) before attempting the mp3 download, since Twilio recordings go
    through a processing lifecycle and the mp3 file 404s until it's ready.
    Wraps both the Twilio API call and the HTTP download in try/except with
    retries so a transient network timeout doesn't crash the orchestrator.
    """
    client = Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"])

    recording = None
    for attempt in range(retries):
        try:
            recordings = client.recordings.list(call_sid=call_sid)
            if recordings:
                candidate = recordings[0]
                print(f"[orchestrator] Recording {candidate.sid} status={candidate.status} (attempt {attempt+1}/{retries})")
                if candidate.status == "completed":
                    recording = candidate
                    break
        except Exception as exc:
            print(f"[orchestrator] recordings.list() failed (attempt {attempt+1}/{retries}): {exc}")
        time.sleep(delay)

    if not recording:
        print(f"[orchestrator] Recording never reached completed status for {scenario_id}")
        return None

    mp3_url = f"https://api.twilio.com{recording.uri.replace('.json', '.mp3')}"

    resp = None
    for attempt in range(3):
        try:
            resp = requests.get(
                mp3_url,
                auth=(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"]),
                timeout=30,
            )
            if resp.status_code == 200:
                break
            print(f"[orchestrator] mp3 download returned {resp.status_code}, retrying...")
        except Exception as exc:
            print(f"[orchestrator] Failed to download recording mp3 for {scenario_id}: {exc}")
            resp = None
        time.sleep(3)

    if resp is None or resp.status_code != 200:
        return None

    RECORDINGS_DIR.mkdir(exist_ok=True)
    out_path = RECORDINGS_DIR / f"{scenario_id}_{timestamp}.mp3"
    out_path.write_bytes(resp.content)
    return str(out_path)


def find_transcript_file(scenario_id: str, timestamp: str, retries: int = 8, delay: float = 1.5) -> Path | None:
    exact_path = TRANSCRIPTS_DIR / f"{scenario_id}_{timestamp}.txt"

    for attempt in range(retries):
        if exact_path.exists():
            return exact_path
        time.sleep(delay)

    matches = sorted(
        TRANSCRIPTS_DIR.glob(f"{scenario_id}_*.txt"), key=os.path.getmtime
    )
    return matches[-1] if matches else None


def transcribe_recording(recording_path: str, retries: int = 3) -> str | None:
    """
    Re-transcribes the downloaded call recording using Gemini's file API in a
    non-realtime pass. This is significantly more accurate than the live
    input/output_audio_transcription used during the call, which is tuned for
    low latency, not accuracy, and was the main source of "transcript error"
    bugs (garbled numbers, mangled phrasing) showing up in analysis.

    Returns a speaker-labeled transcript string, or None if transcription
    fails after retries (caller should fall back to the live transcript).
    """
    client = genai.Client(
        api_key=os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    )

    prompt = (
        "Transcribe this phone call recording verbatim, word for word, exactly as "
        "spoken. There are two speakers: the healthcare office's AI voice agent, "
        "and a patient caller. Label every line clearly as either 'User:' (the "
        "healthcare office agent) or 'Call Bot:' (the patient caller), one line "
        "per utterance, in the order spoken. Do not summarize, paraphrase, or "
        "correct anything -- if something is unclear or garbled, transcribe your "
        "best literal guess rather than skipping it. Do not add commentary."
    )

    last_exc = None
    for attempt in range(retries):
        try:
            uploaded = client.files.upload(file=recording_path)
            response = client.models.generate_content(
                model=os.environ.get("GEMINI_TRANSCRIBE_MODEL", "gemini-2.5-flash"),
                contents=[uploaded, prompt],
            )
            text = response.text.strip()
            if text:
                return text
        except Exception as exc:
            last_exc = exc
            print(f"[orchestrator] transcribe_recording failed (attempt {attempt+1}/{retries}): {exc}")
            time.sleep(2 ** attempt * 3)

    print(f"[orchestrator] Giving up re-transcribing {recording_path}: {last_exc}")
    return None


def run_scenario(scenario: dict, base_url: str) -> dict:
    """
    Runs a single scenario end-to-end: place call, wait for completion,
    find transcript, download recording, re-transcribe the recording for
    accuracy, and analyze. Any exception here is caught by the caller so
    one bad scenario never kills the whole batch.
    """
    print(f"\n=== Running scenario: {scenario['id']} ({scenario['category']}) ===")
    print(f"Description: {scenario['description']}")

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    call_sid = place_call(scenario, base_url, timestamp)
    print(f"Call placed: {call_sid}")

    result = wait_for_call_completion(call_sid)
    print(f"Call finished: {result['status']}, duration={result['duration']}s")

    live_transcript_path = find_transcript_file(scenario["id"], timestamp)
    if not live_transcript_path:
        print(f"WARNING: No live transcript found for scenario {scenario['id']}")

    recording_path = download_recording(call_sid, scenario["id"], timestamp)
    if not recording_path:
        print(f"WARNING: No recording found for scenario {scenario['id']}")

    # Prefer a high-accuracy re-transcription of the actual recording over
    # the live low-latency transcript captured during the call. Falls back
    # to the live transcript if re-transcription fails or no recording
    # was downloaded (e.g. Twilio recording never completed).
    final_transcript_text = None
    final_transcript_source = None

    if recording_path:
        retranscribed = transcribe_recording(recording_path)
        if retranscribed:
            final_transcript_text = retranscribed
            final_transcript_source = "retranscribed"

    if final_transcript_text is None and live_transcript_path:
        final_transcript_text = live_transcript_path.read_text()
        final_transcript_source = "live"

    transcript_path_for_report = live_transcript_path

    # Persist the higher-accuracy transcript to disk too, so the report's
    # linked transcript file actually matches what was analyzed.
    if final_transcript_source == "retranscribed":
        accurate_path = TRANSCRIPTS_DIR / f"{scenario['id']}_{timestamp}_accurate.txt"
        accurate_path.write_text(final_transcript_text)
        transcript_path_for_report = accurate_path

    entry = {
        "scenario": scenario,
        "call_sid": call_sid,
        "status": result["status"],
        "duration": result["duration"],
        "transcript_path": str(transcript_path_for_report) if transcript_path_for_report else None,
        "transcript_source": final_transcript_source,
        "recording_path": recording_path,
        "timestamp": timestamp,
        "bugs": [],
        "highlights": [],
    }

    if final_transcript_text:
        analysis = analyze_transcript(
            final_transcript_text,
            scenario,
            transcript_filename=transcript_path_for_report.name if transcript_path_for_report else f"{scenario['id']}.txt",
        )
        entry["bugs"] = analysis["bugs"]
        entry["highlights"] = analysis["highlights"]

    return entry


def run_orchestration() -> None:
    TRANSCRIPTS_DIR.mkdir(exist_ok=True)
    RECORDINGS_DIR.mkdir(exist_ok=True)
    REPORTS_DIR.mkdir(exist_ok=True)

    base_url = os.environ["SERVER_BASE_URL"].rstrip("/")
    scenarios = generate_scenarios(TEST_PLAN, NUM_SCENARIOS)

    all_bugs = []
    call_log = []

    for scenario in scenarios:
        try:
            entry = run_scenario(scenario, base_url)
        except Exception as exc:
            print(f"[orchestrator] Scenario {scenario['id']} failed unexpectedly: {exc}")
            entry = {
                "scenario": scenario,
                "call_sid": None,
                "status": f"error: {exc}",
                "duration": None,
                "transcript_path": None,
                "recording_path": None,
                "timestamp": datetime.now().strftime("%Y%m%d_%H%M%S"),
                "bugs": [],
                "highlights": [],
            }

        call_log.append(entry)
        all_bugs.extend(entry["bugs"])

    write_report(call_log, all_bugs)


def write_report(call_log: list[dict], all_bugs: list[dict]) -> None:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path = REPORTS_DIR / f"bug_report_{timestamp}.md"

    severity_counts = defaultdict(int)
    for bug in all_bugs:
        severity_counts[bug.get("severity", "Unknown")] += 1

    total_calls = len(call_log)
    completed_calls = sum(1 for e in call_log if e["status"] == "completed")
    calls_with_bugs = sum(1 for e in call_log if e["bugs"])

    lines = ["# Bug Report\n"]

    lines.append("## Summary\n")
    lines.append(f"- **Total calls run:** {total_calls}")
    lines.append(f"- **Calls completed successfully:** {completed_calls}/{total_calls}")
    lines.append(f"- **Calls with at least one bug:** {calls_with_bugs}/{total_calls}")
    lines.append(f"- **Total bugs found:** {len(all_bugs)}")
    lines.append(
        f"  - High: {severity_counts.get('High', 0)}, "
        f"Medium: {severity_counts.get('Medium', 0)}, "
        f"Low: {severity_counts.get('Low', 0)}"
    )
    lines.append("")

    lines.append("## Coverage by Category\n")
    lines.append("| Category | Calls | Bugs Found | Statuses |")
    lines.append("|---|---|---|---|")
    by_category = defaultdict(list)
    for entry in call_log:
        by_category[entry["scenario"]["category"]].append(entry)
    for category, entries in sorted(by_category.items()):
        bug_count = sum(len(e["bugs"]) for e in entries)
        statuses = ", ".join(sorted({e["status"] for e in entries}))
        lines.append(f"| {category} | {len(entries)} | {bug_count} | {statuses} |")
    lines.append("")

    lines.append("## Bugs Found\n")
    if not all_bugs:
        lines.append("_No bugs identified across analyzed calls._\n")
    else:
        for entry in call_log:
            if not entry["bugs"]:
                continue
            scenario = entry["scenario"]
            lines.append(f"### {scenario['id']} ({scenario['category']})")
            lines.append(f"_{scenario['description']}_\n")
            for bug in entry["bugs"]:
                lines.append(f"**Bug: {bug.get('title', 'Untitled')}**")
                lines.append(f"- Severity: {bug.get('severity', 'Unknown')}")
                lines.append(f"- Location: {bug.get('location', 'N/A')}")
                lines.append(f"- Details: {bug.get('details', 'N/A')}")
                lines.append(f"- Transcript: {bug.get('transcript_file', 'N/A')}")
                lines.append("")

    lines.append("## What Worked Well\n")
    any_highlights = any(entry["highlights"] for entry in call_log)
    if not any_highlights:
        lines.append("_No specific highlights recorded._\n")
    else:
        for entry in call_log:
            if not entry["highlights"]:
                continue
            scenario = entry["scenario"]
            lines.append(f"**{scenario['id']}** ({scenario['category']}):")
            for h in entry["highlights"]:
                lines.append(f"- {h}")
            lines.append("")

    lines.append("## Call Log\n")
    lines.append("| Scenario | Category | Status | Duration | Bugs | Transcript | Recording |")
    lines.append("|---|---|---|---|---|---|---|")
    for entry in call_log:
        scenario = entry["scenario"]
        transcript_name = Path(entry["transcript_path"]).name if entry["transcript_path"] else "MISSING"
        recording_name = Path(entry["recording_path"]).name if entry["recording_path"] else "MISSING"
        lines.append(
            f"| {scenario['id']} | {scenario['category']} | {entry['status']} | "
            f"{entry['duration']}s | {len(entry['bugs'])} | {transcript_name} | {recording_name} |"
        )

    report_path.write_text("\n".join(lines))
    print(f"\nReport written to {report_path}")


if __name__ == "__main__":
    run_orchestration()
