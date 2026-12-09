import sys
from io import BytesIO
import wave
import threading
import unittest
from unittest.mock import MagicMock, patch

import offline_recognition as offline
from audio_input import choose_input, open_turn_input


class OfflineRecognitionTests(unittest.TestCase):
    def test_headphones_select_matching_headset_mic_over_the_laptop_array(self):
        sd = MagicMock()
        array = {'name': 'Microphone Array', 'default_samplerate': 44100, 'max_input_channels': 2, 'hostapi': 0}
        headset = {'name': 'Headset (realme Buds Air7)', 'default_samplerate': 16000, 'max_input_channels': 1, 'hostapi': 1}
        output = {'name': 'Headphones (realme Buds Air7)'}
        sd.query_devices.side_effect = lambda kind=None: {'input': array, 'output': output, None: [array, headset]}[kind]
        sd.query_hostapis.return_value = {'name': 'Windows WASAPI'}
        self.assertEqual(choose_input(sd), (1, 16000, headset['name'], True))
        sd.check_input_settings.assert_called_once_with(device=1, samplerate=16000, channels=1, dtype='int16')

        # The active output can briefly report laptop speakers during a profile switch.
        headphones = {'name': 'Headphones (realme Buds Air7)', 'max_input_channels': 0, 'max_output_channels': 2}
        for device in (array, headset):
            device['max_output_channels'] = 0
        sd.query_devices.side_effect = lambda kind=None: {'input': array, 'output': {'name': 'Speakers'}, None: [array, headset, headphones]}[kind]
        self.assertEqual(choose_input(sd), (1, 16000, headset['name'], True))

    def test_input_retries_a_transient_portaudio_error(self):
        class AudioError(Exception):
            pass

        sd = MagicMock()
        sd.PortAudioError = AudioError
        sd.RawInputStream.side_effect = [AudioError('device busy'), MagicMock()]
        with open_turn_input(sd, threading.Event(), device=15, samplerate=16000) as opened:
            self.assertTrue(opened)
        self.assertEqual(sd.RawInputStream.call_count, 2)

    def test_normalizes_only_recognizable_jarvis_greetings(self):
        self.assertEqual(offline.clean_transcript('hello jar base'), 'hello Jarvis.')
        self.assertEqual(offline.clean_transcript('the'), 'the')
        self.assertEqual(offline.clean_transcript('hello James'), 'hello James')

    def setUp(self):
        # Installed models must not affect the synthetic audio tests.
        drafts = patch.object(offline, 'DraftTranscript')
        drafts.start().return_value.enabled = False
        self.addCleanup(drafts.stop)
        for name, options in [('get_live_model', {'side_effect': offline.get_model}),
                              ('transcribe_local', {'return_value': None})]:
            mocked = patch.object(offline, name, **options)
            mocked.start()
            self.addCleanup(mocked.stop)

    def test_accurate_local_transcript_has_priority(self):
        with patch.object(offline, 'transcribe_local', return_value='Open YouTube.'), patch.object(offline, 'transcribe_online') as cloud:
            self.assertEqual(offline.transcribe_best(b'\0\0', 16000, threading.Event(), 'open your two'), 'Open YouTube.')
            cloud.assert_not_called()

    def test_unreliable_local_speech_does_not_execute_guessed_text(self):
        with patch.object(offline, 'transcribe_local', return_value=''), patch.object(offline, 'transcribe_online', return_value=None):
            self.assertEqual(offline.transcribe_best(b'\0\0', 16000, threading.Event(), 'open calculator'), '')

    def test_slow_cloud_transcript_returns_offline_text_by_deadline(self):
        def slow(_audio, _rate, cancel):
            cancel.wait(2)
            return None
        with patch.object(offline, 'transcribe_online', side_effect=slow), patch.object(offline, 'ONLINE_RESPONSE_BUDGET', .08):
            self.assertEqual(offline.transcribe_with_deadline(b'\0\0', 16000, threading.Event(), 'hello jarvis'), 'hello jarvis')

    def test_audio_meter_reflects_actual_pcm_amplitude(self):
        quiet = offline.audio_meter_level(offline.rms(b'\x00\x00' * 80))
        soft = offline.audio_meter_level(offline.rms(b'\x00\x02' * 80))
        loud = offline.audio_meter_level(offline.rms(b'\x00\x10' * 80))
        self.assertEqual(quiet, 0)
        self.assertGreater(soft, quiet)
        self.assertGreater(loud, soft)
        self.assertLessEqual(loud, 1)

    def test_cancelled_before_capture(self):
        cancelled = threading.Event()
        cancelled.set()
        self.assertEqual(offline.recognize_turn(cancelled)['status'], 'cancelled')

    def test_stable_partial_does_not_execute_without_final_text(self):
        sd, vosk = MagicMock(), MagicMock()
        sd.query_devices.return_value = {'default_samplerate': 16000}
        recognizer = vosk.KaldiRecognizer.return_value
        recognizer.AcceptWaveform.return_value = False
        recognizer.PartialResult.return_value = '{"partial":"hello jarvis"}'
        recognizer.FinalResult.return_value = '{"text":""}'

        def make_stream(**kwargs):
            stream = MagicMock()
            stream.__enter__.side_effect = lambda: kwargs['callback'](b'\x00\x10' * 800, 800, None, None)
            return stream

        sd.RawInputStream.side_effect = make_stream
        with patch.dict(sys.modules, {'sounddevice': sd, 'vosk': vosk}), patch.object(offline, '_model', None), patch.object(offline, 'STABLE_TEXT_TIMEOUT', .05), patch.object(offline, 'SILENCE_AFTER_SPEECH', 20), patch.object(offline, 'transcribe_online', return_value=''):
            self.assertEqual(offline.recognize_turn(threading.Event()), {'status': 'unclear', 'text': ''})

    def test_recognizes_complete_turn_without_browser_or_cloud(self):
        sd = MagicMock()
        vosk = MagicMock()
        sd.query_devices.return_value = {'default_samplerate': 16000}
        recognizer = vosk.KaldiRecognizer.return_value
        recognizer.AcceptWaveform.return_value = True
        recognizer.Result.return_value = '{"text":"open calculator"}'
        recognizer.FinalResult.return_value = '{"text":""}'

        def make_stream(**kwargs):
            stream = MagicMock()
            stream.__enter__.side_effect = lambda: kwargs['callback'](b'\x00\x00', 1, None, None)
            return stream

        sd.RawInputStream.side_effect = make_stream
        partials = []
        with patch.dict(sys.modules, {'sounddevice': sd, 'vosk': vosk}), patch.object(offline, '_model', None), patch.object(offline, 'SILENCE_AFTER_SPEECH', 0.05), patch.object(offline, 'transcribe_online', return_value=None):
            result = offline.recognize_turn(threading.Event(), partials.append)
        self.assertEqual(result, {'status': 'complete', 'text': 'open calculator'})
        self.assertIn('open calculator', partials)

    def test_capture_failure_is_recoverable(self):
        sd = MagicMock()
        vosk = MagicMock()
        sd.query_devices.side_effect = RuntimeError('no default input')
        with patch.dict(sys.modules, {'sounddevice': sd, 'vosk': vosk}), patch.object(offline, '_model', None):
            self.assertEqual(offline.recognize_turn(threading.Event())['status'], 'error')
        self.assertFalse(offline._capture_lock.locked())

    def test_online_transcription_uses_bounded_wav_and_prefers_cloud_result(self):
        from google import genai
        from google.genai import types
        with patch.object(genai, 'Client') as client, patch.object(types.Part, 'from_bytes', wraps=types.Part.from_bytes) as part, patch.dict('os.environ', {'GEMINI_API_KEY': 'test-key'}):
            client.return_value.interactions.create.return_value.output_text = ''
            client.return_value.models.generate_content.return_value.text = 'Goodbye, Jarvis.'
            self.assertEqual(offline.transcribe_online(b'\x01\x00' * 1600, 16000, threading.Event()), 'Goodbye, Jarvis.')
        kwargs = client.return_value.models.generate_content.call_args.kwargs
        self.assertEqual(kwargs['model'], 'gemini-3.5-flash-lite')
        with wave.open(BytesIO(part.call_args.kwargs['data']), 'rb') as wav:
            self.assertEqual(wav.getnframes(), 1600)
            self.assertEqual(wav.getframerate(), 16000)

    def test_dedicated_verbatim_model_is_preferred(self):
        from google import genai
        import base64
        with patch.object(genai, 'Client') as client, patch.dict('os.environ', {'GEMINI_API_KEY':'test-key'}):
            client.return_value.interactions.create.return_value.output_text = 'Jarvis, open YouTube.'
            self.assertEqual(offline.transcribe_online(b'\x01\x00' * 1600, 16000, threading.Event()), 'Jarvis, open YouTube.')
            client.return_value.models.generate_content.assert_not_called()
            kwargs = client.return_value.interactions.create.call_args.kwargs
            self.assertEqual(kwargs['model'], 'gemini-3.5-transcribe')
            self.assertEqual(kwargs['generation_config']['transcription_config']['language_codes'], ['en-IN'])
            self.assertEqual(kwargs['generation_config']['transcription_config']['mode']['type'], 'verbatim')
            self.assertIn('Jarvis', kwargs['generation_config']['transcription_config']['custom_vocabulary'])
            self.assertFalse(kwargs['store'])
            with wave.open(BytesIO(base64.b64decode(kwargs['input'][0]['data'])), 'rb') as wav:
                self.assertEqual(wav.getnframes(), 1600)
