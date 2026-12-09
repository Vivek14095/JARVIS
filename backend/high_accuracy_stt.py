"""CPU Whisper final transcription, local model and RAM-only audio."""
from pathlib import Path
import sys
import threading
import time

ROOT = Path(r'D:\JARVIS-Desktop-data')
DEPS = ROOT / 'whisper-deps'
MODEL = ROOT / 'whisper-small'
FINAL_MODEL = ROOT / 'whisper-medium'
_models = {}
_medium_retry_at = 0.0
_lock = threading.Lock()
_inference_lock = threading.Lock()


def get_whisper(draft=False):
    global _medium_retry_at
    if not DEPS.is_dir():
        return None
    with _lock:
        if str(DEPS) not in sys.path:
            sys.path.append(str(DEPS))
        from faster_whisper import WhisperModel
        paths = (MODEL,) if draft or time.monotonic() < _medium_retry_at else (FINAL_MODEL, MODEL)
        for path in paths:
            if not (path / 'model.bin').is_file():
                continue
            if path not in _models:
                try:
                    _models[path] = WhisperModel(str(path), device='cpu', compute_type='int8',
                                                cpu_threads=4, local_files_only=True)
                except (RuntimeError, OSError, MemoryError):
                    if path == MODEL:
                        raise
                    # Let the laptop recover from memory pressure before retrying Medium.
                    _medium_retry_at = time.monotonic() + 90
                    continue
            return _models[path]
        return None


def transcribe_local(pcm, rate, cancel, hints, *, draft=False, fast=False, strict=False):
    """None means unavailable; empty means no reliable speech. Never invent a command."""
    if cancel.is_set() or not pcm:
        return None
    try:
        model = get_whisper(draft=draft or fast)
        if model is None or cancel.is_set() or not _inference_lock.acquire(timeout=0 if draft else 4):
            return None
        try:
            import av
            import numpy as np
            # Pass normalized 16 kHz audio directly. This avoids container
            # decoding compatibility issues and uses a proper audio resampler.
            samples = np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype='<i2')
            if rate == 16000:
                audio = samples.astype(np.float32) / 32768.0
            else:
                frame = av.AudioFrame.from_ndarray(samples.reshape(1, -1), format='s16', layout='mono')
                frame.sample_rate = rate
                resampler = av.AudioResampler(format='fltp', layout='mono', rate=16000)
                frames = resampler.resample(frame) + resampler.resample(None)
                if not frames:
                    return ''
                audio = np.concatenate([part.to_ndarray().reshape(-1) for part in frames]).astype(np.float32, copy=False)
            language = 'en' if draft or len(audio) < 48000 else None
            segments, _ = model.transcribe(audio, language=language, beam_size=1 if draft else 3 if fast else 5,
                temperature=0.0, condition_on_previous_text=False, vad_filter=True,
                vad_parameters={'min_silence_duration_ms': 450, 'speech_pad_ms': 300},
                hotwords=', '.join(hints), word_timestamps=False)
            result = []
            for segment in segments:
                if cancel.is_set():
                    return None
                # The quick final pass commits only when every speech segment is clear.
                if strict and (segment.no_speech_prob > .35 or segment.avg_logprob < -.52):
                    return ''
                if segment.no_speech_prob > .65 or segment.avg_logprob < -1.15:
                    continue
                if segment.text.strip():
                    result.append(segment.text.strip())
            return ' '.join(result).strip()
        finally:
            _inference_lock.release()
    except Exception:
        return None


class DraftTranscript:
    """Decode occasional in-memory snapshots without blocking microphone capture."""

    def __init__(self, rate, hints, publish):
        self.rate = rate
        self.hints = hints
        self.publish = publish
        self.cancel = threading.Event()
        self.running = threading.Event()
        self.next_at = 0.0
        self.enabled = publish is not None and (MODEL / 'model.bin').is_file() and DEPS.is_dir()

    def update(self, pcm):
        now = time.monotonic()
        if not self.enabled or self.running.is_set() or now < self.next_at or len(pcm) < self.rate * 3:
            return
        self.running.set()
        self.next_at = now + 2.4
        threading.Thread(target=self._decode, args=(bytes(pcm),), daemon=True).start()

    def _decode(self, pcm):
        try:
            result = transcribe_local(pcm, self.rate, self.cancel, self.hints, draft=True)
            if result and not self.cancel.is_set():
                self.publish(result)
        finally:
            self.running.clear()
