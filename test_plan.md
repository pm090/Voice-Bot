# Test Plan

This document outlines the scenario categories used to test the Pretty Good AI
scheduling agent, and the rationale behind each.

## Categories

### 1. Simple Appointment Scheduling
Straightforward booking requests with clear intent (e.g. "I'd like to schedule
a checkup next week"). Tests baseline conversational competence.

### 2. Rescheduling / Canceling
Patient has an existing appointment and wants to move or cancel it. Tests
whether the agent correctly looks up existing bookings and confirms changes
accurately.

### 3. Medication Refill Requests
Patient asks to refill a prescription. Tests whether the agent asks for
necessary details (medication name, pharmacy, prescribing doctor) before
confirming.

### 4. Questions About Hours, Location, Insurance
Patient asks informational questions unrelated to booking. Tests whether the
agent gives accurate, specific answers rather than generic or evasive ones.

### 5. Edge Cases
- Patient interrupts the agent mid-sentence (barge-in handling)
- Patient gives vague or ambiguous requests (e.g. "sometime next week, not sure")
- Patient asks for something outside normal scope (e.g. weekend appointment,
  same-day emergency slot)

## Distribution

Scenarios are generated dynamically by the Orchestrator using an LLM prompt
based on this test plan. The LLM decides the exact distribution per run, but
should aim to cover all five categories at least once across a batch of 10+
calls, with edge cases weighted slightly higher since they're most likely to
reveal bugs.

## Success Criteria

A call is considered a good test if:
- The conversation is natural and at least 1–3 minutes long
- The Call Bot actively steers toward the scenario's intended outcome
- The transcript clearly shows both sides of the conversation
- Any bugs or quality issues in the agent's responses are identifiable from
  the transcript