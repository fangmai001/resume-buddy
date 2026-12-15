"""Chat API tests. Claude is replaced by a fake, so they need no API key and cost nothing."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.interviewer import Interviewer
from app.main import app, get_interviewer


class FakeStream:
    """Mimics the SDK's stream: `text_stream` pieces, then `get_final_message()`."""

    def __init__(self, pieces, stop_reason="end_turn"):
        self.pieces = pieces
        self.stop_reason = stop_reason

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    @property
    async def text_stream(self):
        for p in self.pieces:
            yield p

    async def get_final_message(self):
        content = [{"type": "text", "text": "".join(self.pieces)}]
        return SimpleNamespace(stop_reason=self.stop_reason, content=content)


class FakeInterviewer(Interviewer):
    def __init__(self, replies):
        super().__init__(client=object())  # never used
        self.replies = list(replies)
        self.sent = []  # what each request would have sent to Claude

    def _open_stream(self, messages):
        self.sent.append([dict(m) for m in messages])
        return self.replies.pop(0)


@pytest.fixture
def make_client():
    def make(*replies):
        fake = FakeInterviewer(replies)
        app.dependency_overrides[get_interviewer] = lambda: fake
        return TestClient(app), fake

    yield make
    app.dependency_overrides.clear()


def read_events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


SID = "session-123"


def test_reply_streams_in_pieces(make_client):
    client, _ = make_client(FakeStream(["你好", "，", "最近在忙什麼？"]))
    r = client.post("/api/chat", json={"session_id": SID, "message": "嗨"})
    assert r.headers["content-type"].startswith("text/event-stream")
    events = read_events(r)
    assert [e["text"] for e in events if e["type"] == "text"] == ["你好", "，", "最近在忙什麼？"]
    assert events[-1] == {"type": "done"}


def test_history_is_sent_back_next_turn(make_client):
    client, fake = make_client(FakeStream(["第一題？"]), FakeStream(["第二題？"]))
    client.post("/api/chat", json={"session_id": SID, "message": "我是工程師"})
    client.post("/api/chat", json={"session_id": SID, "message": "做後端"})
    roles = [m["role"] for m in fake.sent[1]]
    assert roles == ["user", "assistant", "user"]
    assert fake.sent[1][2]["content"] == "做後端"


def test_sessions_are_separate(make_client):
    client, fake = make_client(FakeStream(["a"]), FakeStream(["b"]))
    client.post("/api/chat", json={"session_id": SID, "message": "一"})
    client.post("/api/chat", json={"session_id": "another-session", "message": "二"})
    assert len(fake.sent[1]) == 1


def test_refusal_reports_error_and_keeps_history_clean(make_client):
    client, fake = make_client(FakeStream([], stop_reason="refusal"), FakeStream(["好"]))
    events = read_events(client.post("/api/chat", json={"session_id": SID, "message": "x"}))
    assert events[-1]["type"] == "error"
    client.post("/api/chat", json={"session_id": SID, "message": "換個說法"})
    assert [m["role"] for m in fake.sent[1]] == ["user"]


def test_reset_forgets_the_conversation(make_client):
    client, fake = make_client(FakeStream(["a"]), FakeStream(["b"]))
    client.post("/api/chat", json={"session_id": SID, "message": "一"})
    client.post("/api/reset", json={"session_id": SID})
    client.post("/api/chat", json={"session_id": SID, "message": "重來"})
    assert len(fake.sent[1]) == 1


def test_rejects_empty_message(make_client):
    client, _ = make_client()
    assert client.post("/api/chat", json={"session_id": SID, "message": ""}).status_code == 422


class BrokenStream(FakeStream):
    async def __aenter__(self):
        raise TypeError("no credentials")


def test_unexpected_error_still_ends_with_message(make_client):
    client, _ = make_client(BrokenStream([]))
    events = read_events(client.post("/api/chat", json={"session_id": SID, "message": "嗨"}))
    assert events == [{"type": "error", "message": "伺服器發生錯誤，請稍後再試。"}]
