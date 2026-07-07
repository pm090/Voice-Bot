"""
Transcription Analysis Bot: reviews a single call transcript and identifies
bugs/quality issues AND positive observations in the TARGET AGENT's
responses only (the "User" lines, i.e. the healthcare AI voice agent being
tested). "Call Bot" lines are our own simulated patient and must never be
treated as a source of bugs.
"""

from __future__ import annotations

import json
import os

from google import genai


ANALYSIS_PROMPT_TEMPLATE = """
You are a QA analyst reviewing a phone call transcript. This transcript has
two speakers, labeled clearly:

- "User": the healthcare AI voice agent under test. This is the ONLY
  speaker you are evaluating for bugs. All bugs, issues, and highlights
  must be about what "User" said or did.
- "Call Bot": our own simulated patient caller (a testing tool we built).
  This is NOT the system under test. Do not report bugs, quality issues,
  or observations about "Call Bot"'s behavior, phrasing, timing, or
  content under any circumstances, even if it sounds unnatural, repeats
  itself, talks after the call ended, or says something odd. That is a
  known limitation of our own test harness, not the target system.

The scenario being tested was: {category} — {description}

Review ONLY the "User" turns in the transcript below and identify:

1. Bugs or quality issues in the AI agent's ("User") responses. Look for:
   - Incorrect information (e.g. confirming impossible appointments)
   - Failing to answer the patient's actual question
   - Awkward, robotic, or unnatural responses
   - ASR/speech-recognition errors (nonsensical phrases, misheard words) -- IMPORTANT: if a
     "User" line looks grammatically broken or garbled but the surrounding context suggests
     it was likely just mis-transcribed (not actually mis-spoken), label it as a possible
     transcription artifact rather than a confirmed agent bug. Set "severity" to "Low" and
     prefix the "details" field with "[Possible ASR artifact -- verify against recording] "
     for these cases, since the transcript alone cannot fully confirm what was actually said.
   - Inconsistent facts (e.g. practice name changes mid-call, or the practice type/specialty
     does not match what the calling scenario describes)
   - Missing important checks (e.g. not verifying identity, insurance, hours)
   - Failure to handle interruptions or unclear requests gracefully
   - Dead-end escalations/transfers (e.g. transferring to a stub, or to
     nowhere, when the agent said it would connect the patient to someone)
2. Positive observations: things the AI agent ("User") did well (e.g.
   correctly verified identity, handled an edge case gracefully, gave
   accurate information, escalated appropriately).

Transcript:
{transcript}

Return ONLY a JSON object (no markdown formatting) with this exact shape:
{{
  "bugs": [
    {{
      "title": "short bug title",
      "severity": "High" | "Medium" | "Low",
      "location": "approximate quote from a User line where the issue occurs",
      "details": "clear explanation of what happened and why it's a problem"
    }}
  ],
  "highlights": [
    "short sentence describing something the agent (User) did well"
  ]
}}

If there are no bugs, return an empty array for "bugs". If there is nothing
notably positive, return an empty array for "highlights". Remember: only
"User" lines can be the subject of a bug or highlight. Never reference
"Call Bot" behavior as a bug.
"""


def analyze_transcript(transcript_text: str, scenario: dict, transcript_filename: str | None = None) -> dict:
    """
    Analyze a single transcript for bugs/quality issues and positive highlights
    in the TARGET AGENT's ("User") responses only.

    Returns a dict: {"bugs": [...], "highlights": [...]}
    Each bug dict includes a "transcript_file" key pointing to the real filename.
    """
    empty_result = {"bugs": [], "highlights": []}

    if not transcript_text or not transcript_text.strip():
        print(f"[analyzer] Empty transcript for scenario {scenario.get('id')}, skipping analysis.")
        return empty_result

    if transcript_text.strip() == "[no transcript lines captured]":
        print(f"[analyzer] Transcript placeholder (no lines captured) for scenario {scenario.get('id')}, skipping analysis.")
        return empty_result

    client = genai.Client(
        api_key=os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    )

    prompt = ANALYSIS_PROMPT_TEMPLATE.format(
        category=scenario["category"],
        description=scenario["description"],
        transcript=transcript_text,
    )

    max_retries = 3
    last_exc = None
    response = None
    for attempt in range(max_retries):
        try:
            response = client.models.generate_content(
                model=os.environ.get("GEMINI_TEXT_MODEL", "gemini-2.5-flash"),
                contents=prompt,
            )
            break
        except Exception as exc:
            last_exc = exc
            print(f"[analyzer] Gemini call failed (attempt {attempt+1}/{max_retries}) for {scenario.get('id')}: {exc}")
            import time
            time.sleep(2 ** attempt * 3)

    if response is None:
        print(f"[analyzer] Giving up on scenario {scenario.get('id')} after {max_retries} attempts: {last_exc}")
        return empty_result

    text = response.text.strip()
    if text.startswith("```"):
        parts = text.split("```")
        text = parts[1] if len(parts) > 1 else text
        if text.startswith("json"):
            text = text[4:]
    text = text.strip()

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        print(f"[analyzer] Failed to parse response for scenario {scenario.get('id')}: {text[:200]}")
        return empty_result

    if not isinstance(parsed, dict):
        print(f"[analyzer] Unexpected response shape for scenario {scenario.get('id')}: {text[:200]}")
        return empty_result

    bugs = parsed.get("bugs", [])
    highlights = parsed.get("highlights", [])

    if not isinstance(bugs, list):
        bugs = []
    if not isinstance(highlights, list):
        highlights = []

    resolved_filename = transcript_filename or f"{scenario['id']}.txt"
    for bug in bugs:
        bug["transcript_file"] = resolved_filename
        bug["scenario_id"] = scenario["id"]
        bug["category"] = scenario["category"]

    return {"bugs": bugs, "highlights": highlights}
