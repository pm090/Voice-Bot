# Project: Pretty Good AI Voice Bot Challenge

## Architecture
Three-agent system using Gemini API:
1. Orchestrator (gemini-2.5-pro) - generates test scenarios, coordinates other agents, compiles bug report
2. Call Bot (Gemini Live API) - places calls via Twilio, conducts live voice conversation
3. Transcription Analyzer (gemini-2.5-flash) - analyzes transcripts, returns structured bug list

## Key constraints
- Test calls only go to +1-805-439-8008
- Language: Python
- Twilio Media Streams bridges to Gemini Live over WebSocket
- Audio conversion: Twilio 8kHz mu-law <-> Gemini 16kHz/24kHz PCM via audioop
- Structured output via Pydantic schemas for Scenario and Bug objects

## File structure
orchestrator.py, call_bot/ (main.py, server.py, gemini_bridge.py, audio_utils.py),
analyzer.py, test_plan.md, scenarios.json, recordings/, transcripts/, bug_report.md

## Conventions
- Keep code clean and readable, no over-engineering
- Never commit API keys - use .env and .env.example