"""Settings read from environment variables (see .env.example)."""

import os

# Which Claude model answers, and how hard it thinks. A chat reply is a fairly
# easy task, so the default effort is "medium"; raise it if the questions feel shallow.
MODEL = os.getenv("RB_MODEL", "claude-opus-5-5")
EFFORT = os.getenv("RB_EFFORT", "medium")

# Conversations live only in memory (stage 1 has no database). A session that is
# idle for this long is deleted, so nothing about a visitor is kept around.
SESSION_TTL_SECONDS = int(os.getenv("RB_SESSION_TTL_SECONDS", "3600"))

# Longest message a user may send, to keep one request from getting huge.
MAX_MESSAGE_CHARS = int(os.getenv("RB_MAX_MESSAGE_CHARS", "4000"))
