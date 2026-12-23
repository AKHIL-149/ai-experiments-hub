"""Settings, each overridable by an environment variable."""
import os

REDIS_URL = os.getenv("LIVE_PULSE_REDIS", "redis://localhost:6379/0")
DATABASE_URL = os.getenv("LIVE_PULSE_DB", "dbname=live_pulse")
STREAM = os.getenv("LIVE_PULSE_STREAM", "lp:events")
STREAM_MAXLEN = 200_000          # about the last half hour at 100 events a second; older entries are dropped
USER_AGENT = "live-pulse/0.1 (local research tool)"     # no personal details are sent to the feeds
