"""The writer: turns one experience's notes into resume sentences.

Unlike the interviewer this is a single request, not a conversation. We ask for
*structured output*: `output_config.format` carries a JSON schema, and the API
guarantees the reply is JSON matching it. So instead of parsing free text we get
points with their note ids, ready to store.

Every point must name the notes it rests on (`note_ids`). That is what makes a
sentence traceable, and what the checks in step 2 will verify.
"""

import json

import anthropic

from app import config
from app.core.notes import NoteStore
from app.core.prompts import WRITER_PROMPT, writer_input

POINTS_SCHEMA = {
    "type": "object",
    "properties": {
        "points": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "description": "這個重點在講什麼（10 字左右）"},
                    "note_ids": {"type": "array", "items": {"type": "integer"}},
                    "technical": {"type": "string"},
                    "impact": {"type": "string"},
                    "concise": {"type": "string"},
                },
                "required": ["topic", "note_ids", "technical", "impact", "concise"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["points"],
    "additionalProperties": False,
}


class NothingToWrite(Exception):
    """The experience has no notes yet."""


class WriteFailed(Exception):
    """The model did not return usable sentences (refused, or cut off)."""


class Writer:
    def __init__(self, store: NoteStore, client: anthropic.AsyncAnthropic | None = None):
        self.client = client or anthropic.AsyncAnthropic()
        self.store = store

    async def _request(self, user_text: str, client: anthropic.AsyncAnthropic):
        """One request to Claude, returning the final message. Tests replace this method."""
        # Streaming, then waiting for the whole message: with a large max_tokens a
        # plain request could hit the HTTP timeout.
        async with client.beta.messages.stream(
            model=config.MODEL,
            max_tokens=32000,
            system=WRITER_PROMPT,
            messages=[{"role": "user", "content": user_text}],
            output_config={
                "effort": config.WRITER_EFFORT,
                "format": {"type": "json_schema", "schema": POINTS_SCHEMA},
            },
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        ) as stream:
            return await stream.get_final_message()

    async def write(
        self, owner_id: str, experience_id: int, client: anthropic.AsyncAnthropic | None = None
    ) -> list[dict]:
        """Write the points of one experience, store them, and return them.

        `client` is for a visitor who uses their own API key; without it, ours is used.
        """
        self.store.touch(owner_id, config.NOTES_TTL_SECONDS)
        [exp] = self.store.list_experiences(owner_id, experience_id)  # raises NotFound
        if not exp["notes"]:
            raise NothingToWrite()

        final = await self._request(writer_input(exp["title"], exp["notes"]), client or self.client)
        if final.stop_reason != "end_turn":
            # "refusal", or "max_tokens" (the JSON would be cut off).
            raise WriteFailed(f"stopped with {final.stop_reason}")
        text = next(b.text for b in final.content if b.type == "text")
        points = json.loads(text)["points"]

        # A note id from outside this experience is never a valid source: drop it,
        # so the page can't show (or link to) a note that isn't this owner's.
        known = {n["id"] for n in exp["notes"]}
        for p in points:
            p["note_ids"] = sorted({i for i in p["note_ids"] if i in known})

        return self.store.replace_drafts(owner_id, experience_id, points)
