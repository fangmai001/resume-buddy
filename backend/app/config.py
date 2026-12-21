"""Settings read from environment variables (see .env.example)."""

import os

# Which Claude model answers, and how hard it thinks. A chat reply is a fairly
# easy task, so the default effort is "medium"; raise it if the questions feel shallow.
MODEL = os.getenv("RB_MODEL", "claude-opus-5-5")
EFFORT = os.getenv("RB_EFFORT", "medium")
# Writing resume sentences is harder than chatting and happens far less often,
# so it thinks harder by default.
WRITER_EFFORT = os.getenv("RB_WRITER_EFFORT", "high")

# Conversations (the messages themselves) live only in memory. One that is idle
# for this long is deleted.
SESSION_TTL_SECONDS = int(os.getenv("RB_SESSION_TTL_SECONDS", "3600"))

# Longest message a user may send, to keep one request from getting huge.
MAX_MESSAGE_CHARS = int(os.getenv("RB_MAX_MESSAGE_CHARS", "4000"))

# Where notes are stored (SQLite). A relative path is relative to the working
# directory: backend/data/ in development, /app/data/ in Docker.
DB_PATH = os.getenv("RB_DB_PATH", "data/resume-buddy.db")

# Delete a visitor's notes after this many seconds without a visit. 0 = keep forever,
# right for running it on your own computer; the public demo sets e.g. 86400 (a day).
NOTES_TTL_SECONDS = int(os.getenv("RB_NOTES_TTL_SECONDS", "0"))

# Daily limits on AI use, for a public demo paid for by its owner. 0 = unlimited, right
# for your own computer. A chat message costs 1, writing resume sentences 3 (see
# core/usage.py). Visitors who enter their own API key are not limited.
DAILY_LIMIT_PER_PERSON = int(os.getenv("RB_DAILY_LIMIT_PER_PERSON", "0"))
DAILY_LIMIT_SITE = int(os.getenv("RB_DAILY_LIMIT_SITE", "0"))

# Behind a hosting platform's proxy every request seems to come from the proxy; the
# visitor's address is in a header the platform sets (Fly.io: "Fly-Client-IP"). Set this
# only to a header the proxy overwrites, or visitors could fake it to dodge the limit.
CLIENT_IP_HEADER = os.getenv("RB_CLIENT_IP_HEADER", "")
