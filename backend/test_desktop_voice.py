from io import BytesIO
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
import wave

import desktop_voice as voice


def sample_chunks(_text):
    yield SimpleNamespace(sample_channels=1, sample_width=2, sample_rate=22050,
                          audio_int16_bytes=b'\x00\x10' * 40)


class DesktopVoiceTests(unittest.TestCase):
    def test_native_stream_uses_piper_waits_for_drain_and_updates_meter(self):
        sd = MagicMock()
        levels = []
        with patch.dict(sys.modules, {'sounddevice': sd}), patch.object(voice, 'piper_chunks', side_effect=sample_chunks):
            self.assertEqual(voice.speak_native('Private task', True, threading.Event(), levels.append),
                             {'status': 'complete', 'voice': 'piper'})
        sd.RawOutputStream.assert_called_once_with(samplerate=22050, channels=1, dtype='int16')
        stream = sd.RawOutputStream.return_value.__enter__.return_value
        stream.write.assert_called_once_with(b'\x00\x10' * 40)
        stream.stop.assert_called_once()
        self.assertGreater(levels[0], 0)
        self.assertEqual(levels[-1], 0)

    def test_failure_before_audio_enables_browser_fallback(self):
        with patch.object(voice, 'piper_chunks', side_effect=FileNotFoundError):
            self.assertEqual(voice.speak_native('Hello', False, threading.Event()), {'status': 'fallback'})

    def test_browser_endpoint_audio_is_a_valid_wav(self):
        with patch.object(voice, 'piper_chunks', side_effect=sample_chunks):
            with wave.open(BytesIO(voice.render_piper_wav('Hello')), 'rb') as audio:
                self.assertEqual(audio.getframerate(), 22050)
                self.assertEqual(audio.readframes(40), b'\x00\x10' * 40)

    def test_cancel_does_not_play_or_repeat(self):
        cancelled = threading.Event()
        cancelled.set()
        with patch.object(voice, 'piper_chunks') as piper:
            self.assertEqual(voice.speak_native('Hello', False, cancelled), {'status': 'cancelled'})
            piper.assert_not_called()
        self.assertFalse(voice._speaker_lock.locked())
