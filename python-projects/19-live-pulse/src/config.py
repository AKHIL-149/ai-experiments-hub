"""Settings, each overridable by an environment variable."""
import os

REDIS_URL = os.getenv("LIVE_PULSE_REDIS", "redis://localhost:6379/0")
DATABASE_URL = os.getenv("LIVE_PULSE_DB", "dbname=live_pulse")
STREAM = os.getenv("LIVE_PULSE_STREAM", "lp:events")
STREAM_MAXLEN = 200_000          # about the last half hour at 100 events a second; older entries are dropped
NEWS_EVERY_S = float(os.getenv("LIVE_PULSE_NEWS_EVERY", "60"))
WEBHOOK_PORT = int(os.getenv("LIVE_PULSE_WEBHOOK_PORT", "8019"))
WEBHOOK_TOKEN = os.getenv("LIVE_PULSE_WEBHOOK_TOKEN", "")
OLLAMA_URL = os.getenv("LIVE_PULSE_OLLAMA", "http://localhost:11434")
MODEL = os.getenv("LIVE_PULSE_MODEL", "llama3.1:8b")     # set to nothing to have alerts without the model's line
USER_AGENT = "live-pulse/0.1 (local research tool)"     # no personal details are sent to the feeds
