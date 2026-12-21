"""Shared test helpers. Claude is replaced by a fake, so tests need no API key and cost nothing."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.interviewer import Interviewer
from app.core.notes import NoteStore
from app.core.usage import UsageLimiter
from app.main import app, get_interviewer, get_limiter, get_store

OWNER = "owner-aaaaaaaa"
OTHER_OWNER = "owner-bbbbbbbb"
CONV = "conversation-1"


class FakeStream:
    """Mimics the SDK's stream: `text_stream` pieces, then `get_final_message()`.

    Pass `tool_calls=[("save_note", {...}), ...]` to end this round asking for tools.
    """

    def __init__(self, pieces=(), stop_reason=None, tool_calls=()):
        self.pieces = list(pieces)
        self.tool_calls = list(tool_calls)
        self.stop_reason = stop_reason or ("tool_use" if tool_calls else "end_turn")

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    @property
    async def text_stream(self):
        for p in self.pieces:
            yield p

    async def get_final_message(self):
        content = [SimpleNamespace(type="text", text="".join(self.pieces))]
        content += [
            SimpleNamespace(type="tool_use", id=f"toolu_{i}", name=name, input=args)
            for i, (name, args) in enumerate(self.tool_calls)
        ]
        return SimpleNamespace(stop_reason=self.stop_reason, content=content)


class FakeInterviewer(Interviewer):
    def __init__(self, replies, store):
        super().__init__(store, client=object())  # the client is never used
        self.replies = list(replies)
        self.clients = []  # the API client each request used
        self.sent = []  # what each request would have sent to Claude

    def _open_stream(self, messages, greeting, client):
        self.clients.append(client)
        self.sent.append([dict(m) for m in messages])
        return self.replies.pop(0)


@pytest.fixture
def store(tmp_path):
    # A fresh database file per test. (":memory:" won't do: NoteStore opens a new
    # connection per operation, and each one would see its own empty database.)
    return NoteStore(str(tmp_path / "test.db"))


@pytest.fixture
def limiter(tmp_path):
    """Unlimited unless a test sets limiter.per_person / per_site."""
    return UsageLimiter(str(tmp_path / "test.db"))


@pytest.fixture
def make_client(store, limiter):
    """make_client(*replies) -> (TestClient, fake interviewer), sending X-Owner-Id: OWNER."""

    def make(*replies):
        fake = FakeInterviewer(replies, store)
        app.dependency_overrides[get_interviewer] = lambda: fake
        app.dependency_overrides[get_store] = lambda: store
        app.dependency_overrides[get_limiter] = lambda: limiter
        return TestClient(app, headers={"X-Owner-Id": OWNER}), fake

    yield make
    app.dependency_overrides.clear()


def read_events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def note_args(**overrides):
    """A valid save_note input, as the model would send it."""
    args = {
        "experience_id": None,
        "new_experience_title": "訂單匯入流程重構",
        "kind": "成果",
        "content": "每日人工對帳從 2 小時降到 10 分鐘",
        "quote": "變成十分鐘就好",
        "status": "確認",
    }
    return {**args, **overrides}
