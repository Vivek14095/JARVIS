# JARVIS Desktop Assistant

Windows desktop voice assistant with a reactive particle orb, live captions, typed chat, local wake standby, and optional phone reminders. The interface is built with React, Three.js, and Framer Motion. The Python backend uses FastAPI.

## Run on Windows

Use Python 3.13 and a Node.js version supported by the frontend's Vite release. From the repository root in PowerShell:

```powershell
cd frontend
npm ci
npm run build
cd ..\backend
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Fill in `GEMINI_API_KEY` in `backend/.env` for general AI chat. Then run the controller from `backend`:

```powershell
.\.venv\Scripts\pythonw.exe desktop_launcher.py
```

The controller starts the local API on port 8000 and serves the desktop frontend on port 5173. Use the JARVIS tray icon to enable wake standby. Text input is also available in the desktop window.

## Local speech assets

The desktop expects the following assets below `D:\JARVIS-Desktop-data`. Install them separately if you want local speech support.

- Wake standby and native capture need the [Vosk small English model](https://alphacephei.com/vosk/models) extracted to `vosk-model-small-en-us-0.15`. The `vosk-model-en-us-0.22-lgraph` model is an optional higher-accuracy Vosk model for conversation.
- Local transcription uses Faster-Whisper dependencies under `whisper-deps`. Place the converted [Small](https://huggingface.co/Systran/faster-whisper-small) and optional [Medium](https://huggingface.co/Systran/faster-whisper-medium) assets under `whisper-small` and `whisper-medium` respectively.
- The default local voice uses `piper-tts==1.9.0` under `piper-deps` and the [Northern English voice](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_GB/northern_english_male/medium) in `piper-voices/en/en_GB/northern_english_male/medium`, including its ONNX metadata file and model card. Browser speech is the fallback if local playback cannot start.

Phone reminders are opt-in. See [phone setup](backend/PHONE_REMINDERS.md) if you want to configure them.

This repository contains the application source. The Windows microphone, wake listener, and desktop actions require the local backend.
