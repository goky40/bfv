from __future__ import annotations

import io
import struct
import threading
import time
import wave

import numpy as np

try:
    import winsound
except ImportError:  # pragma: no cover
    winsound = None  # type: ignore


def _synth_soft_tone_wav(
    notes: list[tuple[float, float, float]],
    sample_rate: int = 24000,
) -> bytes:
    """
    Synthesize an ultra-clean, whisper-soft PCM WAV in memory:
      `notes` = list of `(freq_hz, duration_sec, peak_gain_0_to_1)`
    Uses pure warm sine + soft octave overtone (15%) + smooth raised-cosine attack &
    exponential decay so there is ZERO click, ZERO buzz, and ZERO ear fatigue!
    """
    segments: list[np.ndarray] = []
    for freq, dur, gain in notes:
        n = max(1, int(round(sample_rate * dur)))
        if freq <= 0.0 or gain <= 0.0:
            segments.append(np.zeros(n, dtype=np.float32))
            continue
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
        # Warm fundamental + subtle 2nd harmonic for gentle wooden/glass marimba warmth
        wave_sig = 0.86 * np.sin(2.0 * np.pi * freq * t) + 0.14 * np.sin(4.0 * np.pi * freq * t)
        # Smooth 8ms cosine fade-in + natural exponential decay + 10ms fade-out
        attack_n = min(n // 3, max(1, int(0.008 * sample_rate)))
        release_n = min(n // 3, max(1, int(0.010 * sample_rate)))
        env = np.exp(-t * (6.5 / max(0.05, dur))).astype(np.float32)
        if attack_n > 1:
            env[:attack_n] *= 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, attack_n, dtype=np.float32)))
        if release_n > 1:
            env[-release_n:] *= np.linspace(1.0, 0.0, release_n, dtype=np.float32)
        segments.append(wave_sig * env * float(gain))

    full = np.concatenate(segments) if segments else np.zeros(64, dtype=np.float32)
    pcm16 = np.clip(full * 32767.0, -32767.0, 32767.0).astype("<i2")

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())
    return buf.getvalue()


class SmartAudioCue:
    """
    Whisper-soft, context-aware Micro-Audio Cue engine:
      - Never loud, never spammy (default ~11% soft gain, warm marimba-like envelope).
      - Fires ONLY on 3 meaningful events with strict per-event deduplication & cooldowns:
          1) `win_ready`  : Opponent clicked Ready! on a verified WIN for you (once per offer!)
          2) `no_space`   : Opponent had No Space & Ctrl+V auto-swapped to next fruit
          3) `scam_alert` : Opponent clicked Ready! on a >=25% scam loss (once per 9s max)
    """

    def __init__(self, enabled: bool = True, volume_scale: float = 1.0) -> None:
        self.enabled = bool(enabled)
        self._lock = threading.Lock()
        vol = max(0.15, min(2.0, float(volume_scale)))

        # Pre-synthesize tiny in-memory WAVs (< 16 KB total, 0ms runtime CPU!)
        self._wav_win_ready = _synth_soft_tone_wav(
            [
                (587.33, 0.065, 0.10 * vol),  # Soft D5
                (0.0, 0.015, 0.0),
                (880.00, 0.110, 0.12 * vol),  # Warm A5
            ]
        )
        self._wav_no_space = _synth_soft_tone_wav(
            [
                (370.00, 0.055, 0.11 * vol),  # Gentle F#4 tap
                (0.0, 0.025, 0.0),
                (311.13, 0.070, 0.11 * vol),  # Gentle D#4 tap (signals "switched!")
            ]
        )
        self._wav_scam = _synth_soft_tone_wav(
            [
                (330.00, 0.080, 0.16 * vol),
                (0.0, 0.035, 0.0),
                (261.63, 0.110, 0.17 * vol),
            ]
        )

        self._last_play_mono: dict[str, float] = {}
        self._last_win_ready_sig: tuple | None = None

    def reset_trade(self) -> None:
        with self._lock:
            self._last_win_ready_sig = None

    def _play_async(self, key: str, wav_bytes: bytes, cooldown_sec: float) -> bool:
        if not self.enabled or winsound is None:
            return False
        now = time.monotonic()
        with self._lock:
            prev = self._last_play_mono.get(key, 0.0)
            if (now - prev) < cooldown_sec:
                return False
            self._last_play_mono[key] = now
        try:
            winsound.PlaySound(
                wav_bytes,
                winsound.SND_MEMORY | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
            )
            return True
        except Exception:
            return False

    def notify_opponent_ready_on_win(self, offer_sig: tuple) -> bool:
        """Play soft positive 2-note chime ONCE when opponent clicks Ready! on a WIN trade."""
        with self._lock:
            if offer_sig == self._last_win_ready_sig:
                return False
            self._last_win_ready_sig = offer_sig
        return self._play_async("win_ready", self._wav_win_ready, cooldown_sec=4.0)

    def notify_no_space_swapped(self) -> bool:
        """Play subtle wooden double-tap when Ctrl+V auto-swaps due to opponent No Space."""
        return self._play_async("no_space", self._wav_no_space, cooldown_sec=2.0)

    def notify_scam_shield(self) -> bool:
        """Play calm low 2-tone caution pulse when Scam Shield triggers."""
        return self._play_async("scam", self._wav_scam, cooldown_sec=9.0)
