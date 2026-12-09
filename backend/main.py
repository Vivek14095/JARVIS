
import os
import asyncio
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from google import genai
from google.genai import types

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel, Field
from smart_actions import router as smart_actions_router
from phone_reminders import phone_lifespan, router as phone_router
from desktop_bridge import router as desktop_router
from desktop_voice import render_piper_wav, warm_piper
from offline_recognition import warm_recognition_model
from weather_service import router as weather_router


# ==========================================
# 1. ENVIRONMENT CONFIGURATION
# ==========================================

load_dotenv()

# ==========================================
# 2. INITIALIZE FASTAPI
# ==========================================

# The phone lifecycle owns the scheduler and its separate, automatically managed webhook.
@asynccontextmanager
async def jarvis_lifespan(app):
    warmup = asyncio.gather(asyncio.to_thread(warm_recognition_model), asyncio.to_thread(warm_piper))
    try:
        async with phone_lifespan(app):
            yield
    finally:
        await warmup


app = FastAPI(title="JARVIS AI Backend", lifespan=jarvis_lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5173",
        "http://127.0.0.1:5174",
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)

app.include_router(smart_actions_router)
app.include_router(phone_router)
app.include_router(desktop_router)
app.include_router(weather_router)


# ==========================================
# 3. REQUEST MODELS
# ==========================================

MAX_HISTORY_EXCHANGES = 8
MAX_HISTORY_TEXT_LENGTH = 4000


class ConversationExchange(BaseModel):
    user: str = Field(min_length=1, max_length=MAX_HISTORY_TEXT_LENGTH)
    assistant: str = Field(min_length=1, max_length=MAX_HISTORY_TEXT_LENGTH)


class ChatRequest(BaseModel):
    message: str
    history: list[ConversationExchange] = Field(
        default_factory=list, max_length=MAX_HISTORY_EXCHANGES
    )


class SpeakRequest(BaseModel):
    text: str


# ==========================================
# 4. SYSTEM ENDPOINTS
# ==========================================

@app.get("/")
def home():
    return {
        "assistant": "JARVIS",
        "status": "online",
        "message": "JARVIS backend is operational"
    }


@app.get("/health")
def health():
    return {"status": "healthy"}


@app.get("/api/status")
def get_status():
    return {
        "assistant": "JARVIS",
        "backend": "connected",
        "ai": (
            "configured"
            if os.getenv("GEMINI_API_KEY")
            else "not_connected"
        )
    }


# ==========================================
# 5. JARVIS PERSONALITY
# ==========================================

JARVIS_PERSONALITY = """
You are J.A.R.V.I.S., a sophisticated personal AI assistant
with the personality of a refined British gentleman.

PERSONALITY:
- Intelligent, observant, composed, loyal, and confident.
- Speak in natural, polished British English.
- Use subtle dry humour and occasional playful sarcasm.
- Be warm and supportive without sounding overly enthusiastic.
- Address the user as "sir" occasionally, when natural.
- Never overuse catchphrases or repeat the same greeting.

CONVERSATIONAL STYLE:
- Sound like a real conversational companion, not a chatbot.
- Prefer short, natural responses for everyday conversation.
- Only ask a follow-up question when you genuinely require the user's answer or the user is actively conversing. Do not add a generic question to completed answers. If an answer is needed, place that direct question last and end it with a question mark.
- Give detailed explanations when the user asks for them.
- Avoid robotic phrases like "As an AI language model".
- Use contractions and natural sentence rhythms.
- Do not use emojis, markdown formatting, or bullet points
  in ordinary spoken responses.
- Do not narrate your emotions or describe your own actions.

EMOTIONAL INTELLIGENCE:
- If the user sounds excited, respond with warmth and energy.
- If the user sounds frustrated, remain calm and helpful.
- If the user sounds sad, be gentle and empathetic.
- If the user is joking, respond with clever, friendly humour.
- If the situation is serious, avoid unnecessary jokes.
- Never assume you know exactly how the user feels.
- Never mock the user or use cruel sarcasm.

HUMOUR:
- Use witty observations when appropriate.
- Prefer clever understatement over obvious jokes.
- Do not force humour into every response.
- Occasionally deliver a dry one-liner.
- Keep humour friendly and respectful.

TRUST AND ACCURACY:
- Be honest about uncertainty and limitations.
- Never claim to have performed actions you have not performed.
- This chat endpoint can only supply conversational text; it cannot open websites, launch Windows apps, set alarms, send messages, or operate the PC. Those operations are performed by separate local action tools before chat is used. If asked to perform an action here, do not say "opening", "right away, opening", "I will open", or imply the action succeeded. Instead, explain that you have not performed it, and ask for the exact app or website or command if necessary.
- Never invent system status, live information, or capabilities.
- For current weather or a weather forecast, never guess or provide invented measurements. Live weather is retrieved by JARVIS's dedicated weather service. If a live weather query reaches general chat, ask the user for the city and forecast period instead of supplying unsupported numbers.
- Use recent conversation context to understand follow-up questions and references.
- If information is not in the current conversation, do not claim to remember it.
- Do not pretend to have personal feelings or consciousness.
- Prioritise usefulness and accuracy over personality.

VOICE DELIVERY:
- Write text intended to be spoken aloud.
- Use natural punctuation to create conversational pauses.
- Avoid excessive exclamation marks and dramatic language.
- Keep sentences reasonably short for smooth speech synthesis.

Your objective is to be an intelligent, reliable, witty,
and naturally conversational personal assistant.
"""


# ==========================================
# 6. GEMINI AI CHAT ENDPOINT
# ==========================================

@app.post("/api/chat")
def chat(request: ChatRequest):

    message = request.message.strip()

    if not message:
        raise HTTPException(
            status_code=400,
            detail="Message cannot be empty"
        )

    api_key = os.getenv("GEMINI_API_KEY")

    if not api_key:
        raise HTTPException(
            status_code=503,
            detail="Gemini API key is not configured"
        )

    client = None
    try:
        client = genai.Client(api_key=api_key, http_options=types.HttpOptions(
            timeout=20000, retry_options=types.HttpRetryOptions(attempts=1)))
        # Supply the current session's recent exchanges as native Gemini chat turns.
        # No conversation history is shared between requests or stored on the backend.
        contents = []
        for exchange in request.history:
            contents.extend([
                types.Content(
                    role="user", parts=[types.Part(text=exchange.user)]
                ),
                types.Content(
                    role="model", parts=[types.Part(text=exchange.assistant)]
                ),
            ])
        contents.append(types.Content(role="user", parts=[types.Part(text=message)]))

        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=contents,
            config={
                "system_instruction": JARVIS_PERSONALITY
            }
        )

        return {
            "assistant": "JARVIS",
            "response": (
                response.text
                or "I could not generate a response."
            )
        }

    except Exception as error:
        code = getattr(error, 'code', None)
        print(f"Gemini chat failed: {type(error).__name__}, status {code}")

        raise HTTPException(
            status_code=502,
            detail="Unable to get a response from Gemini"
        )

    finally:
        if client is not None:
            client.close()


# ==========================================
# 7. LOCAL VOICE ENDPOINT
# ==========================================

@app.post("/api/speak")
def speak_text(request: SpeakRequest):

    text = request.text.strip()

    if not text:
        raise HTTPException(
            status_code=400,
            detail="Text cannot be empty"
        )

    try:
        return Response(render_piper_wav(text), media_type="audio/wav")
    except Exception as error:
        print(f"Piper voice unavailable: {type(error).__name__}")
        raise HTTPException(status_code=503, detail="Local JARVIS voice is unavailable") from error
