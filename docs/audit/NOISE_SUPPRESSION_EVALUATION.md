# Noise Suppression Evaluation Report

- **Base Commit SHA:** `d2befe87b26dabd0868189157f8b5a49a5e7ae8d`
- **Branch:** `feature/agent-reliability-cmms-recovery`

## 1. Implementation & Honest Naming Audit
- **Module:** `shiftvoice/backend/app/audio/noise.py` (`NoiseSuppressor`, 16 kHz mono 16-bit PCM).
- **Native Library Availability Check (`.venv`):** `pyrnnoise`: NOT INSTALLED, `df` (DeepFilterNet): NOT INSTALLED, `noisereduce`: NOT INSTALLED.
- **Active Backend:** 1st-order high-pass filter (<120 Hz attenuation) + NumPy FFT soft spectral gate, truthfully reported as `"spectral-gate"` (`"off"` when disabled).
- **Naming Fixes:** Updated `shiftvoice/deploy.sh` (`NOISE_FILTER=spectral-gate`), `shiftvoice/eval/run_eval.py` (`Spectral Gate ON`), `shiftvoice/eval/field_benchmark.py`, and `README.md` so the spectral gate is never labeled `RNNoise`.

## 2. Measured SNR Sweep (0 dB, 5 dB, 10 dB Synthetic Plant Noise, 16 kHz Mono PCM)
Command: `GOOGLE_GENAI_USE_VERTEXAI=false PYTHONPATH=. .venv/bin/python -m eval.field_benchmark --offline`

| Condition | RMS Before | RMS After (`spectral-gate`) | Per-1s-Chunk Latency (ms) |
|---|---:|---:|---:|
| **0 dB SNR** | `0.2531` | `0.2069` | `12.572` |
| **5 dB SNR** | `0.1779` | `0.1461` | `3.845` |
| **10 dB SNR** | `0.1118` | `0.1171` | `4.040` |

## 3. Assessment & Limitations
- At **0 dB** and **5 dB** SNR, `spectral-gate` reduces RMS error (`0.2531 -> 0.2069` and `0.1779 -> 0.1461`) at `3.8–12.6 ms` per 1-second chunk.
- At **10 dB** SNR, soft FFT attenuation slightly increases RMS error (`0.1118 -> 0.1171`) due to spectral artifacts on cleaner signals.
- **Limitation:** Native RNNoise / DeepFilterNet and licensed real factory recordings were not integrated in this environment; production speech intelligibility relies primarily on browser WebRTC `noiseSuppression: true` and Gemini Live's native audio model.
