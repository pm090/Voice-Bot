"""Audio format conversion between Twilio (8kHz mu-law) and Gemini Live (16kHz/24kHz PCM).
"""
import audioop
import base64

def twilio_payload_to_pcm16k(payload_b64: str) -> bytes:
    """Decode Twilio's base64 mu-law payload and upsample to 16kHz PCM16 for Gemini input."""
    ulaw_bytes = base64.b64decode(payload_b64)
    pcm_8k = audioop.ulaw2lin(ulaw_bytes, 2)
    pcm_16k, _ = audioop.ratecv(pcm_8k, 2, 1, 8000, 16000, None)
    return pcm_16k

def gemini_pcm24k_to_twilio_payload(pcm_24k: bytes) -> str:
    """Downsample Gemini's 24kHz PCM16 output to 8kHz mu-law and base64-encode for Twilio."""
    pcm_8k, _ = audioop.ratecv(pcm_24k, 2, 1, 24000, 8000, None)
    ulaw = audioop.lin2ulaw(pcm_8k, 2)
    return base64.b64encode(ulaw).decode("utf-8")