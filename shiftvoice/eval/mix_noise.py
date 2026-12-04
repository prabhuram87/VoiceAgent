"""Mix synthetic or recorded plant-noise WAV into clean test audio at SNR 0, 5, 10 dB."""

from __future__ import annotations

import argparse
import wave
from pathlib import Path

import numpy as np


def generate_plant_noise(num_samples: int, sample_rate: int = 16000, seed: int = 42) -> np.ndarray:
    """Generate synthetic packaging-line noise (motor hum + pneumatic hiss)."""
    rng = np.random.default_rng(seed)
    t = np.arange(num_samples, dtype=np.float32) / sample_rate
    hum = 0.4 * np.sin(2 * np.pi * 100.0 * t) + 0.25 * np.sin(2 * np.pi * 200.0 * t)
    hiss = 0.35 * rng.normal(0.0, 1.0, size=num_samples).astype(np.float32)
    noise = hum + hiss
    noise /= np.max(np.abs(noise)) + 1e-8
    return noise


def mix_at_snr(clean: np.ndarray, noise: np.ndarray, snr_db: float) -> np.ndarray:
    """Mix clean signal and noise at target SNR (dB)."""
    if len(noise) < len(clean):
        reps = int(np.ceil(len(clean) / len(noise)))
        noise = np.tile(noise, reps)
    noise = noise[: len(clean)]

    sig_power = float(np.mean(clean ** 2)) + 1e-12
    noise_power = float(np.mean(noise ** 2)) + 1e-12
    target_noise_power = sig_power / (10.0 ** (snr_db / 10.0))
    scale = np.sqrt(target_noise_power / noise_power)
    mixed = clean + scale * noise
    peak = float(np.max(np.abs(mixed)))
    if peak > 0.99:
        mixed = mixed / peak * 0.99
    return mixed.astype(np.float32)


def read_wav_mono(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        frames = wf.readframes(wf.getnframes())
        arr = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
        if wf.getnchannels() > 1:
            arr = arr[:: wf.getnchannels()]
        return arr, sr


def write_wav_mono(path: Path, samples: np.ndarray, sample_rate: int = 16000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm16 = np.clip(samples * 32768.0, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())


def main() -> None:
    parser = argparse.ArgumentParser(description="Mix plant noise into WAV at 0, 5, 10 dB SNR.")
    parser.add_argument("--clean", type=Path, required=True, help="Input clean 16kHz mono WAV.")
    parser.add_argument("--noise", type=Path, default=None, help="Optional plant-noise WAV.")
    parser.add_argument("--out-dir", type=Path, default=Path("eval/noisy_audio"))
    parser.add_argument("--snrs", type=float, nargs="+", default=[0.0, 5.0, 10.0])
    args = parser.parse_args()

    clean, sr = read_wav_mono(args.clean)
    if args.noise and args.noise.exists():
        noise, _ = read_wav_mono(args.noise)
    else:
        noise = generate_plant_noise(len(clean), sample_rate=sr)

    for snr in args.snrs:
        mixed = mix_at_snr(clean, noise, snr)
        out_path = args.out_dir / f"{args.clean.stem}_snr{int(snr)}db.wav"
        write_wav_mono(out_path, mixed, sample_rate=sr)
        print(f"Wrote {out_path} (SNR={snr} dB)")


if __name__ == "__main__":
    main()
