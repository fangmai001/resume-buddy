"""The interviewer: keeps each conversation and streams Claude's replies.

This module knows nothing about HTTP. The API layer (app/main.py) calls
`Interviewer.reply()` and forwards the text pieces to the browser.

Key idea: the Claude API is stateless. Every request must send the whole
conversation so far, so we keep the history per session and send it each time.
"""

import asyncio
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import anthropic

from app import config
from app.core.prompts import SYSTEM_PROMPT


class ReplyRefused(Exception):
    """Claude declined to answer this message."""


@dataclass
class Session:
    # The conversation in the API's own format: alternating user / assistant turns.
    messages: list = field(default_factory=list)
    last_used: float = field(default_factory=time.monotonic)
    # One reply at a time per session, so two quick sends can't mix up the history.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class Interviewer:
    def __init__(self, client: anthropic.AsyncAnthropic | None = None):
        # With no arguments the client finds credentials on its own:
        # ANTHROPIC_API_KEY, or a profile from `ant auth login`.
        self.client = client or anthropic.AsyncAnthropic()
        self.sessions: dict[str, Session] = {}

    def _session(self, session_id: str) -> Session:
        self._forget_idle_sessions()
        session = self.sessions.setdefault(session_id, Session())
        session.last_used = time.monotonic()
        return session

    def _forget_idle_sessions(self) -> None:
        cutoff = time.monotonic() - config.SESSION_TTL_SECONDS
        for sid in [s for s, sess in self.sessions.items() if sess.last_used < cutoff]:
            del self.sessions[sid]

    def reset(self, session_id: str) -> None:
        self.sessions.pop(session_id, None)

    def _open_stream(self, messages: list):
        """Start one streaming request to Claude. Tests replace this method."""
        return self.client.beta.messages.stream(
            model=config.MODEL,
            max_tokens=64000,
            system=SYSTEM_PROMPT,
            messages=messages,
            output_config={"effort": config.EFFORT},
            # Cache the unchanging prefix (system prompt + earlier turns), so a long
            # conversation doesn't pay full price for the same tokens every turn.
            cache_control={"type": "ephemeral"},
            # If a safety check declines a message by mistake, the API retries it on
            # another model inside the same request instead of failing.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )

    async def reply(self, session_id: str, user_text: str) -> AsyncIterator[str]:
        """Add the user's message and yield Claude's answer piece by piece."""
        session = self._session(session_id)
        async with session.lock:
            messages = session.messages + [{"role": "user", "content": user_text}]

            async with self._open_stream(messages) as stream:
                async for text in stream.text_stream:
                    yield text
                final = await stream.get_final_message()

            if final.stop_reason == "refusal":
                # Leave the history unchanged, so the user can rephrase and go on.
                raise ReplyRefused()

            # Save the turn only once it finished. Keep the assistant content exactly
            # as returned (including thinking blocks): the API expects it back unchanged.
            session.messages = messages + [
                {"role": "assistant", "content": final.content}
            ]
