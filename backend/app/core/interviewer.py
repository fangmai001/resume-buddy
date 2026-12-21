"""The interviewer: keeps each conversation, streams Claude's replies, runs its tools.

This module knows nothing about HTTP. The API layer (app/main.py) calls
`Interviewer.reply()` and forwards the events it yields to the browser.

Two kinds of memory, on purpose:
- The *conversation* (every message so far) lives only in this process. The Claude
  API is stateless, so we send the whole conversation with each request.
- The *notes* live in SQLite (app/core/notes.py) and outlast the conversation. The
  model reads and writes them itself through tools, so a new conversation starts
  empty but can look up what was learned before.
"""

import asyncio
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import anthropic

from app import config
from app.core.notes import NoteStore
from app.core.prompts import GREETING, SYSTEM_PROMPT, greeting_context, returning_greeting
from app.core.tools import TOOLS, run_tool

# A safety net: one reply may call tools at most this many rounds, so a model stuck
# in a loop can't run up the bill. A normal reply needs one or two.
MAX_TOOL_ROUNDS = 8


class ReplyRefused(Exception):
    """Claude declined to answer this message."""


class ReplyFailed(Exception):
    """The reply could not be finished (cut off, or too many tool rounds)."""


@dataclass
class Conversation:
    owner_id: str
    greeting: str  # what the frontend showed first; the model is told it said this
    # The conversation in the API's own format: alternating user / assistant turns.
    messages: list = field(default_factory=list)
    last_used: float = field(default_factory=time.monotonic)
    # One reply at a time per conversation, so two quick sends can't mix up the history.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class Interviewer:
    def __init__(self, store: NoteStore, client: anthropic.AsyncAnthropic | None = None):
        # With no client the SDK finds credentials on its own:
        # ANTHROPIC_API_KEY, or a profile from `ant auth login`.
        self.client = client or anthropic.AsyncAnthropic()
        self.store = store
        self.conversations: dict[str, Conversation] = {}

    # --- greeting ---------------------------------------------------------

    def greeting(self, owner_id: str) -> str:
        """First words of a new conversation: different if we already have notes."""
        titles = self.store.experience_titles(owner_id)
        return returning_greeting(titles) if titles else GREETING

    # --- conversations ----------------------------------------------------

    def _conversation(self, owner_id: str, conversation_id: str) -> Conversation:
        self.forget_idle()
        conv = self.conversations.get(conversation_id)
        # Never let one owner continue another owner's conversation.
        if conv is None or conv.owner_id != owner_id:
            conv = Conversation(owner_id=owner_id, greeting=self.greeting(owner_id))
            self.conversations[conversation_id] = conv
        conv.last_used = time.monotonic()
        return conv

    def forget_idle(self) -> None:
        cutoff = time.monotonic() - config.SESSION_TTL_SECONDS
        for cid in [c for c, conv in self.conversations.items() if conv.last_used < cutoff]:
            del self.conversations[cid]

    def reset(self, conversation_id: str) -> None:
        self.conversations.pop(conversation_id, None)

    def forget_owner(self, owner_id: str) -> None:
        """Drop the owner's conversations and notes: everything we hold about them."""
        for cid in [c for c, conv in self.conversations.items() if conv.owner_id == owner_id]:
            del self.conversations[cid]
        self.store.delete_owner(owner_id)

    # --- talking to Claude ------------------------------------------------

    def _open_stream(self, messages: list, greeting: str, client: anthropic.AsyncAnthropic):
        """Start one streaming request to Claude. Tests replace this method."""
        return client.beta.messages.stream(
            model=config.MODEL,
            max_tokens=64000,
            # Two blocks: the fixed instructions, then the greeting of this conversation.
            system=[
                {"type": "text", "text": SYSTEM_PROMPT},
                {"type": "text", "text": greeting_context(greeting)},
            ],
            tools=TOOLS,
            messages=messages,
            output_config={"effort": config.EFFORT},
            # Cache the unchanging prefix (tools + system prompt + earlier turns), so a
            # long conversation doesn't pay full price for the same tokens every turn.
            cache_control={"type": "ephemeral"},
            # If a safety check declines a message by mistake, the API retries it on
            # another model inside the same request instead of failing.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )

    async def reply(
        self,
        owner_id: str,
        conversation_id: str,
        user_text: str,
        client: anthropic.AsyncAnthropic | None = None,
    ) -> AsyncIterator[dict]:
        """Add the user's message and yield events as the answer is produced:

        {"type": "text", "text": ...}   a piece of the reply
        {"type": "note", "text": ...}   a note was saved or changed ("已記下：…")

        `client` is for a visitor who uses their own API key; without it, ours is used.
        """
        self.store.touch(owner_id, config.NOTES_TTL_SECONDS)
        conv = self._conversation(owner_id, conversation_id)
        async with conv.lock:
            messages = conv.messages + [{"role": "user", "content": user_text}]

            # The tool-use loop. Each round streams one response from Claude. If it
            # ends asking for tools, we run them, append the results, and go again;
            # otherwise the reply is complete.
            for _ in range(MAX_TOOL_ROUNDS):
                async with self._open_stream(messages, conv.greeting, client or self.client) as stream:
                    async for text in stream.text_stream:
                        yield {"type": "text", "text": text}
                    final = await stream.get_final_message()

                if final.stop_reason == "refusal":
                    # Leave the history unchanged, so the user can rephrase and go on.
                    raise ReplyRefused()

                tool_calls = [b for b in final.content if b.type == "tool_use"]
                if tool_calls and final.stop_reason != "tool_use":
                    # e.g. "max_tokens": a tool input may be cut off, so don't run it.
                    raise ReplyFailed(f"stopped with {final.stop_reason} inside a tool call")

                # Keep the assistant content exactly as returned (including thinking
                # blocks): the API expects it back unchanged on the next request.
                messages = messages + [{"role": "assistant", "content": final.content}]
                if not tool_calls:
                    conv.messages = messages  # save the turn only once it finished
                    return

                results = []
                for call in tool_calls:
                    result = run_tool(self.store, owner_id, conversation_id, call.name, call.input)
                    if result.notice:
                        yield {"type": "note", "text": result.notice}
                    results.append({
                        "type": "tool_result",
                        "tool_use_id": call.id,
                        "content": result.content,
                        "is_error": result.is_error,
                    })
                # All results of one round go back together, in a single user message.
                messages = messages + [{"role": "user", "content": results}]

            raise ReplyFailed(f"more than {MAX_TOOL_ROUNDS} tool rounds")
