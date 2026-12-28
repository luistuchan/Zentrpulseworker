"""One-off, free-tier-only narration comparison. Not used by production."""
from __future__ import annotations

import argparse
import asyncio
import base64
import io
import json
import os
from pathlib import Path
import subprocess
import shutil
import tempfile
import urllib.error
import urllib.request
import wave

MODEL = "gemini-3.8-flash-lite-tts"
URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
TEXT = "Nobody expected this to work. But watch what happens when the driver hits the brakes. The whole crowd goes quiet for a second, and then loses it."
STYLE = "Natural conversational short-form narrator, grounded and engaging. Speak like a real person telling a friend what happened. Subtle tension before the payoff, clear diction, relaxed pacing, no announcer voice."
VOICES = ("Puck", "Charon")
ANDREW = "en-US-AndrewNeural"


def payload(voice):
    if voice not in VOICES:
        raise ValueError("Not an approved audition voice")
    return {
        "model": MODEL,
        "input": [{"type": "user_input", "content": [{
            "type": "text", "text": TEXT,
            "annotations": [{"type": "speech_metadata", "style": STYLE}],
        }]}],
        "response_format": {"type": "audio"},
        "generation_config": {"speech_config": [{"voice": voice}]},
    }


def validate_wav(data):
    with wave.open(io.BytesIO(data), "rb") as f:
        seconds = f.getnframes() / f.getframerate()
        if not 3 <= seconds <= 40 or f.getnchannels() not in (1, 2):
            raise ValueError("Invalid audition WAV duration or channel count")
        if not f.readframes(f.getnframes()).strip(b"\x00"):
            raise ValueError("Silent WAV")
        return round(seconds, 3)


def extract_audio(response):
    audio = [
        item for step in response.get("steps", [])
        if step.get("type") == "model_output"
        for item in step.get("content", []) if item.get("type") == "audio"
    ]
    if not audio:
        raise ValueError("No returned audio")
    return base64.b64decode(audio[-1]["data"], validate=True)


def gemini_audio(voice, key):
    req = urllib.request.Request(
        URL, data=json.dumps(payload(voice)).encode(),
        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
        method="POST",
    )
    # One HTTP request per voice. No retry/fallback, including on quota errors.
    with urllib.request.urlopen(req, timeout=90) as response:
        return extract_audio(json.load(response))


async def andrew_audio():
    import edge_tts
    with tempfile.TemporaryDirectory() as temp:
        raw, wav = Path(temp) / "andrew.mp3", Path(temp) / "andrew.wav"
        # Match the existing worker's voice, rate, and pitch.
        await edge_tts.Communicate(TEXT, ANDREW, rate="+0%", pitch="+0Hz").save(str(raw))
        binary=shutil.which("ffmpeg")
        if not binary:
            import imageio_ffmpeg
            binary=imageio_ffmpeg.get_ffmpeg_exe()
        subprocess.run(
            [binary, "-v", "error", "-nostdin", "-i", str(raw), "-c:a", "pcm_s16le", str(wav)],
            check=True, capture_output=True, timeout=45,
        )
        return wav.read_bytes()


def safe_error(exc):
    # Never disclose provider body, headers, API key, or exception strings.
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}"
    return type(exc).__name__


def run(output):
    output.mkdir(parents=True, exist_ok=True)
    results = []

    def record(name, provider, generate):
        filename = name + ".wav"
        entry = {"voice": name, "provider": provider}
        try:
            data = generate()
            entry["seconds"] = validate_wav(data)
            temporary = output / (filename + ".tmp")
            temporary.write_bytes(data)
            temporary.replace(output / filename)
            entry.update(status="ok", file=filename)
        except Exception as exc:
            entry.update(status="failed", error=safe_error(exc))
        results.append(entry)

    record("Andrew", "Microsoft Edge TTS", lambda: asyncio.run(andrew_audio()))
    key = os.environ.get("GEMINI_API_KEY")
    if os.environ.get("FREE_TIER_CONFIRMED") == "1" and key:
        for voice in VOICES:
            record(voice, MODEL, lambda voice=voice: gemini_audio(voice, key))
    else:
        for voice in VOICES:
            results.append({"voice": voice, "provider": MODEL, "status": "skipped",
                            "error": "Missing key or confirmed free-tier guard"})
    manifest = {"text": TEXT, "gemini_style": STYLE, "results": results}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    for entry in results:
        print(entry["voice"] + ": " + entry["status"] + (" (" + entry["error"] + ")" if "error" in entry else ""))
    return 0 if all(r["status"] == "ok" for r in results) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("voice-audition"))
    raise SystemExit(run(parser.parse_args().output))
