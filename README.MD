ZENTR Pulse Worker—automated video processing project

### Optional offline quota fallback (staged; off by default)

Puck (Gemini) remains the preferred narrator. An offline Kokoro voice is an
alternative to the existing Andrew (Edge) fallback **only after the owner
auditions and approves an exact voice**. It has no per-request provider API or
credits. No voice switch within a candidate: a typed Gemini quota error restarts
the entire candidate in the selected backup; if the backup fails, hold it.
Production is not re-enabled by this change.

For a separate review environment:
```bash
python -m pip install -r requirements-offline-voice.txt
python scripts/provision_offline_voice.py /path/to/model-cache
# Set PULSE_OFFLINE_TTS_MODEL_DIR to the verified cache and
# PULSE_OFFLINE_TTS_VOICE to the owner-approved exact voice.
```

The pinned Kokoro v1.0 int8 and voice files are from
[the official kokoro-onnx release](https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.1)
(Apache 2.0 model/voices); no model downloading occurs during synthesis.
Supported audition choices: am_michael, am_puck (not the Gemini voice), am_fenrir.
Unset `PULSE_OFFLINE_TTS_VOICE` preserves the current Andrew backup.
Separate model/voice hash and cache keys, bounded CPU subprocess timeout and
attempt caps, padded protected WAV and unchanged speech-integrity verification.
Do not enable on GitHub production until the user approves the voice, the
review workflow provisions the verified files, and the quality gate passes.
