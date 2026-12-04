"""Pluggable noise suppression for 16kHz 16-bit mono PCM chunks."""

from __future__ import annotations

import logging
import time
from typing import Callable

import numpy as np

logger = logging.getLogger("shiftvoice.audio.noise")


class NoiseSuppressor:
    """Noise suppressor supporting 'off' and 'spectral-gate' (alias 'rnnoise'/'deepfilter').

    Applies a real-time 1st-order high-pass filter + FFT spectral gate.
    Reports the active implementation truthfully ('off' or 'spectral-gate')
    without claiming native RNNoise or DeepFilterNet when those C/ML libraries
    are not wired.
    """

    def __init__(self, mode: str = "off", sample_rate: int = 16000) -> None:
        self.mode = mode.lower()
        self.sample_rate = sample_rate

    @property
    def active_backend_name(self) -> str:
        """Return the actual active noise-processing implementation name."""
        if self.mode == "off":
            return "off"
        return "spectral-gate"

    def process(self, pcm_bytes: bytes, mode_override: str | None = None) -> tuple[bytes, float]:
        """Process 16-bit PCM bytes and return (filtered_bytes, latency_ms)."""
        active_mode = (mode_override or self.mode).lower()
        if active_mode == "off" or not pcm_bytes:
            return pcm_bytes, 0.0

        t0 = time.perf_counter()
        samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
        strength = 0.65 if active_mode == "deepfilter" else 0.45
        out = self._spectral_gate(samples, strength=strength)

        out_int16 = np.clip(out * 32768.0, -32768, 32767).astype(np.int16)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return out_int16.tobytes(), round(elapsed_ms, 3)

    @staticmethod
    def _spectral_gate(samples: np.ndarray, strength: float = 0.5) -> np.ndarray:
        if len(samples) < 64:
            return samples
        # Simple 1st-order high-pass to attenuate <120Hz plant motor hum
        hp = np.empty_like(samples)
        hp[0] = samples[0]
        alpha = 0.95
        for i in range(1, len(samples)):
            hp[i] = alpha * (hp[i - 1] + samples[i] - samples[i - 1])

        # Soft spectral attenuation in FFT domain
        spec = np.fft.rfft(hp)
        mag = np.abs(spec)
        noise_floor = np.percentile(mag, 25) * (1.0 + strength)
        gain = np.maximum(0.15, (mag - noise_floor) / (mag + 1e-8))
        cleaned = np.fft.irfft(spec * gain, n=len(samples))
        return cleaned.astype(np.float32)


def get_noise_backend_name(mode: str = "off", sample_rate: int = 16000) -> str:
    """Return the actual backend implementation name for a given noise mode."""
    return NoiseSuppressor(mode=mode, sample_rate=sample_rate).active_backend_name


def make_noise_filter(mode: str = "off", sample_rate: int = 16000) -> Callable[[bytes, str | None], tuple[bytes, float]]:
    suppressor = NoiseSuppressor(mode=mode, sample_rate=sample_rate)
    return suppressor.process
