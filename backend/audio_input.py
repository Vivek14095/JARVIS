"""Match the Windows headset microphone to the active headphones."""
import re
from contextlib import ExitStack, contextmanager


def headset_identity(name):
    match = re.match(r'^(?:headset|headphones|earphones|earbuds)\s*\((.+)\)', name.strip(), re.I)
    return match.group(1).strip().casefold() if match else ''


def choose_input(sd):
    """Prefer the paired headset even when Bluetooth briefly changes output."""
    default = sd.query_devices(kind='input')
    try:
        identity = headset_identity(sd.query_devices(kind='output').get('name', ''))
    except Exception:
        identity = ''
    devices = list(sd.query_devices()) if identity or 'microphone array' in default.get('name', '').casefold() else []
    if not identity and devices:
        inputs = {headset_identity(info['name']) for info in devices if info['max_input_channels']}
        outputs = {headset_identity(info['name']) for info in devices if info['max_output_channels']}
        pairs = (inputs & outputs) - {''}
        if len(pairs) == 1:
            identity = pairs.pop()
    if identity:
        candidates = []
        for index, info in enumerate(devices):
            if not info['max_input_channels'] or headset_identity(info['name']) != identity:
                continue
            host = sd.query_hostapis(info['hostapi'])['name']
            candidates.append(('WASAPI' not in host, index, info))
        for _, index, info in sorted(candidates):
            rate = int(info['default_samplerate'])
            try:
                sd.check_input_settings(device=index, samplerate=rate, channels=1, dtype='int16')
                return index, rate, info['name'], True
            except (ValueError, sd.PortAudioError):
                continue
        if candidates:
            raise RuntimeError('The connected headset microphone is unavailable')
    return None, int(default['default_samplerate']), default.get('name', 'Default microphone'), False


class MicrophoneUnavailable(RuntimeError):
    pass


@contextmanager
def open_turn_input(sd, cancel, **settings):
    """Allow a Bluetooth input time to come free after the standby stream closes."""
    with ExitStack() as stack:
        for attempt in range(4):
            if cancel.is_set():
                yield False
                return
            stream = None
            try:
                stream = sd.RawInputStream(**settings)
                stream.__enter__()
                stack.callback(stream.__exit__, None, None, None)
                break
            except sd.PortAudioError as error:
                if stream is not None:
                    try:
                        stream.close()
                    except sd.PortAudioError:
                        pass
                if attempt == 3:
                    raise MicrophoneUnavailable('The input stream could not be opened') from error
                cancel.wait(.22 * (attempt + 1))
        yield True
