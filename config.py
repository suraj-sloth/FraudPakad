"""Settings, read once from the environment / .env."""
import os

from dotenv import load_dotenv

load_dotenv()

PUBLIC_HOST = os.getenv("PUBLIC_HOST", "")  # host[:port] Twilio/Telegram reach, e.g. x.ts.net:8443
FRAUD_SHIELD_NUMBER = os.getenv("FRAUD_SHIELD_NUMBER", "")  # the Twilio number users merge in
DB_PATH = os.getenv("DB_PATH", "fraudshield.db")
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")

# twilio   = Twilio's own <Transcription> posts text to us (works on trial accounts; <Stream> is blocked there)
# sarvam / deepgram = <Stream> raw audio to us and we run STT (needs an upgraded Twilio account)
STT_PROVIDER = os.getenv("STT_PROVIDER", "twilio").lower()
TWILIO_TX_ENGINE = os.getenv("TWILIO_TX_ENGINE", "deepgram")  # deepgram | google
TWILIO_TX_MODEL = os.getenv("TWILIO_TX_MODEL", "nova-3")  # nova-3 / nova-2 (deepgram), telephony / long (google)
TWILIO_TX_LANGUAGE = os.getenv("TWILIO_TX_LANGUAGE", "multi")  # multi = deepgram auto (incl. Hindi); or hi-IN, en-IN
TWILIO_CALLBACK_SECRET = os.getenv("TWILIO_CALLBACK_SECRET", "")
TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID", "")  # for /callme (outbound calls)
TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "")
SARVAM_API_KEY = os.getenv("SARVAM_API_KEY", "")
SARVAM_LANGUAGE = os.getenv("SARVAM_LANGUAGE", "hi-IN")  # or "auto", "en-IN", "ta-IN", ...
SARVAM_MODE = os.getenv("SARVAM_MODE", "codemix")  # transcribe | codemix | translate | translit
DEEPGRAM_API_KEY = os.getenv("DEEPGRAM_API_KEY", "")
DEEPGRAM_MODEL = os.getenv("DEEPGRAM_MODEL", "nova-3")
DEEPGRAM_LANGUAGE = os.getenv("DEEPGRAM_LANGUAGE", "multi")
DEEPGRAM_DIARIZE = os.getenv("DEEPGRAM_DIARIZE", "true")

LLM_PROVIDER = os.getenv("LLM_PROVIDER", "sarvam").lower()  # sarvam | claude
SARVAM_LLM_MODEL = os.getenv("SARVAM_LLM_MODEL", "sarvam-105b")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-opus-5-5")
CLASSIFY_EVERY_SEC = float(os.getenv("CLASSIFY_EVERY_SEC", "8"))

TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_WEBHOOK_SECRET = os.getenv("TELEGRAM_WEBHOOK_SECRET", "")
# Optional static fallbacks, alerted on every call in addition to subscribers
RELATIVE_CHAT_IDS = [c.strip() for c in os.getenv("TELEGRAM_RELATIVE_CHAT_IDS", "").split(",") if c.strip()]
VICTIM_CHAT_ID = os.getenv("TELEGRAM_VICTIM_CHAT_ID", "").strip()

if (STT_PROVIDER == "sarvam" or LLM_PROVIDER == "sarvam") and not SARVAM_API_KEY:
    raise SystemExit("Sarvam is selected but SARVAM_API_KEY is empty")
if STT_PROVIDER == "deepgram" and not DEEPGRAM_API_KEY:
    raise SystemExit("STT_PROVIDER=deepgram needs DEEPGRAM_API_KEY")
