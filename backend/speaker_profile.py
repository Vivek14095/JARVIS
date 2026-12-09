"""Local, opt-in speaker verification. Only embeddings are retained, never audio."""
import json
import math
import os
from pathlib import Path
import threading

DATA = Path(r'D:\JARVIS-Desktop-data')
SPK_MODEL = DATA / 'vosk-model-spk-0.4'
PROFILE = DATA / 'owner-voice.json'
_model = None
_lock = threading.Lock()
MIN_FRAMES = 30
MATCH_THRESHOLD = .57


def profile_enabled():
    return PROFILE.is_file()


def normalize(values):
    if not isinstance(values, list) or len(values) != 128:
        return None
    try:
        vector = [float(v) for v in values]
        norm = math.sqrt(sum(v * v for v in vector))
        if not math.isfinite(norm) or norm <= 0:
            return None
        return [v / norm for v in vector]
    except (TypeError, ValueError, OverflowError):
        return None


def embedding(pcm, rate, speech_model):
    global _model
    from vosk import KaldiRecognizer, SpkModel
    with _lock:
        if _model is None:
            _model = SpkModel(str(SPK_MODEL))
    recognizer = KaldiRecognizer(speech_model, rate, _model)
    # Feed the entire turn, accumulating evidence from every completed segment.
    samples = []
    def collect(result):
        result = json.loads(result)
        frames = int(result.get('spk_frames', 0))
        vector = normalize(result.get('spk'))
        if vector and frames >= MIN_FRAMES:
            samples.append((vector, frames))
    block = max(800, rate // 5) * 2
    for offset in range(0, len(pcm), block):
        if recognizer.AcceptWaveform(pcm[offset:offset + block]):
            collect(recognizer.Result())
    collect(recognizer.FinalResult())
    if not samples:
        return None
    return normalize([sum(vector[i] * frames for vector, frames in samples) for i in range(128)])


def matches(candidate, references):
    candidate = normalize(candidate)
    valid = [vector for item in references if (vector := normalize(item)) is not None]
    if candidate is None or len(valid) < 3:
        return False
    scores = sorted((sum(a * b for a, b in zip(candidate, ref)) for ref in valid), reverse=True)
    return scores[0] >= .62 and scores[1] >= MATCH_THRESHOLD


def is_owner(pcm, rate, speech_model):
    if not profile_enabled():
        return True
    try:
        references = json.loads(PROFILE.read_text(encoding='utf-8'))['embeddings']
        return matches(embedding(pcm, rate, speech_model), references)
    except Exception:
        # Once enrolled, do not silently accept strangers if the profile/model fails.
        return False


def enroll():
    from offline_recognition import get_model
    import sounddevice as sd
    if not SPK_MODEL.is_dir():
        raise SystemExit('Speaker model missing. Install the Vosk speaker model before enrolling.')
    print('Turn off JARVIS wake standby and end any active conversation first.')
    print('Three local voice samples will be captured. No recording will be saved or sent online.')
    if input('Type ENROLL to consent, or press Enter to cancel: ').strip() != 'ENROLL':
        return
    if PROFILE.exists() and input('Type REPLACE to replace your current profile: ').strip() != 'REPLACE':
        return
    model = get_model()
    rate = int(sd.query_devices(kind='input')['default_samplerate'])
    samples = []
    prompts = ('Hello Jarvis, please open my browser and tell me the weather today.',
               'Jarvis, remember my upcoming tasks and remind me this evening.',
               'Good morning Jarvis, I am speaking naturally from my laptop.')
    for prompt in prompts:
        while True:
            input(f'Press Enter, then say: {prompt}')
            print('Speak now, for up to seven seconds.', flush=True)
            with sd.RawInputStream(samplerate=rate, dtype='int16', channels=1) as stream:
                audio, overflow = stream.read(rate * 7)
            vector = None if overflow else embedding(bytes(audio), rate, model)
            if vector is not None:
                samples.append(vector)
                print('Sample accepted.')
                break
            print('Not enough clear speech. Please retry in a quiet room.')
    # Reject inconsistent samples rather than enrolling multiple people/noise.
    for i in range(3):
        for j in range(i):
            if sum(a*b for a,b in zip(samples[i], samples[j])) < .45:
                raise SystemExit('Samples are inconsistent. Please try again in a quieter room.')
    tmp = PROFILE.with_suffix('.tmp')
    tmp.write_text(json.dumps({'version': 1, 'embeddings': samples}), encoding='utf-8')
    os.replace(tmp, PROFILE)
    print('Owner voice enrolled. Re-enable JARVIS wake standby.')


if __name__ == '__main__':
    if '--reset' in __import__('sys').argv:
        if input('Type RESET to remove the local owner voice profile: ').strip() == 'RESET':
            PROFILE.unlink(missing_ok=True)
            print('Voice profile removed.')
    else:
        enroll()
