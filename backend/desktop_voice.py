"""Local Piper synthesis for desktop playback and browser audio."""
from io import BytesIO
from functools import lru_cache
from itertools import chain
from pathlib import Path
import sys
import threading
import wave

from offline_recognition import audio_meter_level, rms

DATA = Path(r'D:\JARVIS-Desktop-data')
VOICE_PATH = DATA / 'piper-voices/en/en_GB/northern_english_male/medium/en_GB-northern_english_male-medium.onnx'
_speaker_lock = threading.Lock()
_synthesis_lock = threading.Lock()
_voice = None


def piper_chunks(text):
    """Yield 16-bit mono Piper audio while owning the shared synthesizer."""
    global _voice
    if not _synthesis_lock.acquire(timeout=3):
        raise RuntimeError('Piper is busy')
    try:
        if _voice is None:
            if not VOICE_PATH.is_file():
                raise FileNotFoundError('Local Piper voice is missing')
            for dependency in (DATA / 'piper-deps', DATA / 'whisper-deps'):
                if str(dependency) not in sys.path:
                    sys.path.append(str(dependency))
            from piper_tts import PiperVoice
            _voice = PiperVoice.load(str(VOICE_PATH))
        from piper_tts import SynthesisConfig
        config = SynthesisConfig(length_scale=1.02, noise_scale=.47, noise_w_scale=.31, volume=.88)
        yield from _voice.synthesize(text, syn_config=config)
    finally:
        _synthesis_lock.release()


def render_piper_wav(text):
    result = BytesIO()
    chunks = piper_chunks(text)
    try:
        first = next(chunks)
        with wave.open(result, 'wb') as output:
            output.setparams((first.sample_channels, first.sample_width, first.sample_rate, 0, 'NONE', 'not compressed'))
            for index, chunk in enumerate(chain((first,), chunks)):
                if index:
                    output.writeframes(b'\0\0' * round(first.sample_rate * .16))
                output.writeframes(chunk.audio_int16_bytes)
        return result.getvalue()
    finally:
        chunks.close()


@lru_cache(maxsize=1)
def wake_greeting_chunks():
    return tuple(piper_chunks('Yes, sir?'))


def warm_piper():
    try:
        wake_greeting_chunks()
    except Exception:
        # A missing engine is handled by the browser fallback on playback.
        pass


def speak_native(text, local_only, cancel, on_level=None):
    """Play Piper locally, including private replies, until the audio device drains."""
    if not _speaker_lock.acquire(timeout=2):
        return {'status': 'busy'}
    chunks = None
    started = False
    try:
        if cancel.is_set():
            return {'status': 'cancelled'}
        import sounddevice as sd
        if text == 'Yes, sir?':
            stream_chunks = iter(wake_greeting_chunks())
        else:
            chunks = piper_chunks(text)
            stream_chunks = chunks
        first = next(stream_chunks)
        if cancel.is_set():
            return {'status': 'cancelled'}
        with sd.RawOutputStream(samplerate=first.sample_rate, channels=1, dtype='int16') as stream:
            for index, chunk in enumerate(chain((first,), stream_chunks)):
                if cancel.is_set():
                    stream.abort()
                    return {'status': 'cancelled'}
                data = chunk.audio_int16_bytes
                if index:
                    data = b'\0\0' * round(first.sample_rate * .16) + data
                block_size = max(2, first.sample_rate // 20 * 2)
                for start in range(0, len(data), block_size):
                    if cancel.is_set():
                        stream.abort()
                        return {'status': 'cancelled'}
                    block = data[start:start + block_size]
                    if on_level is not None:
                        on_level(audio_meter_level(rms(block)))
                    stream.write(block)
                    started = True
            if cancel.is_set():
                stream.abort()
                return {'status': 'cancelled'}
            stream.stop()
        return {'status': 'complete', 'voice': 'piper'} if started else {'status': 'fallback'}
    except Exception:
        if cancel.is_set():
            return {'status': 'cancelled'}
        return {'status': 'error' if started else 'fallback'}
    finally:
        if chunks is not None:
            chunks.close()
        if on_level is not None:
            on_level(0.0)
        _speaker_lock.release()
