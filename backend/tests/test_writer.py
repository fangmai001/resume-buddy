"""Stage 3: writing resume sentences from notes. Claude is faked, so this costs nothing."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.prompts import writer_input
from app.core.writer import Writer
from app.main import app, get_limiter, get_store, get_writer
from tests.conftest import OTHER_OWNER, OWNER


class FakeWriter(Writer):
    """Returns prepared JSON instead of calling Claude, and records the input."""

    def __init__(self, store, reply: dict | None = None, stop_reason="end_turn"):
        super().__init__(store, client=object())
        self.reply, self.stop_reason, self.sent = reply, stop_reason, []

    async def _request(self, user_text, client):
        self.sent.append(user_text)
        text = json.dumps(self.reply, ensure_ascii=False)
        return SimpleNamespace(stop_reason=self.stop_reason, content=[SimpleNamespace(type="text", text=text)])


def point(note_ids, topic="對帳自動化"):
    return {
        "topic": topic,
        "note_ids": note_ids,
        "technical": "重構訂單匯入流程，每日對帳從 2 小時降到 10 分鐘",
        "impact": "讓財務每日對帳從 2 小時降到 10 分鐘",
        "concise": "對帳時間從 2 小時降到 10 分鐘",
    }


@pytest.fixture
def notes(store):
    """One experience with two notes; returns (experience id, [note ids])."""
    store.touch(OWNER)
    exp = store.add_experience(OWNER, "訂單匯入流程重構")["id"]
    a = store.add_note(OWNER, exp, kind="困難", content="財務每天手動對帳 2 小時", quote="每天兩小時左右吧", status="確認")
    b = store.add_note(OWNER, exp, kind="成果", content="客服單減少", quote="少很多", status="待補")
    return exp, [a["id"], b["id"]]


@pytest.fixture
def make_client(store, limiter):
    def make(writer):
        app.dependency_overrides[get_writer] = lambda: writer
        app.dependency_overrides[get_store] = lambda: store
        app.dependency_overrides[get_limiter] = lambda: limiter
        return TestClient(app, headers={"X-Owner-Id": OWNER})

    yield make
    app.dependency_overrides.clear()


def test_writer_input_shows_ids_status_and_quotes(notes, store):
    exp, (a, b) = notes
    [e] = store.list_experiences(OWNER, exp)
    text = writer_input(e["title"], e["notes"])
    assert f"#{a}［困難／確認］財務每天手動對帳 2 小時（原話：「每天兩小時左右吧」）" in text
    assert f"#{b}［成果／待補］" in text


def test_write_stores_points_with_sources(make_client, store, notes):
    exp, ids = notes
    client = make_client(FakeWriter(store, {"points": [point(ids), point([ids[0]], "第二點")]}))
    r = client.post(f"/api/experiences/{exp}/drafts")
    assert r.status_code == 200
    assert [p["topic"] for p in r.json()["points"]] == ["對帳自動化", "第二點"]
    assert r.json()["points"][0]["note_ids"] == ids
    # Stored: reading them back gives the same thing.
    assert client.get(f"/api/experiences/{exp}/drafts").json() == r.json()


def test_rewriting_replaces_old_points(make_client, store, notes):
    exp, ids = notes
    make_client(FakeWriter(store, {"points": [point(ids), point(ids)]})).post(f"/api/experiences/{exp}/drafts")
    client = make_client(FakeWriter(store, {"points": [point(ids, "新的")]}))
    client.post(f"/api/experiences/{exp}/drafts")
    assert [p["topic"] for p in client.get(f"/api/experiences/{exp}/drafts").json()["points"]] == ["新的"]


def test_note_ids_from_elsewhere_are_dropped(make_client, store, notes):
    exp, ids = notes
    store.touch(OTHER_OWNER)
    other_exp = store.add_experience(OTHER_OWNER, "別人的")["id"]
    other = store.add_note(OTHER_OWNER, other_exp, kind="成果", content="x", quote="", status="確認")
    client = make_client(FakeWriter(store, {"points": [point([ids[0], other["id"], 9999])]}))
    assert client.post(f"/api/experiences/{exp}/drafts").json()["points"][0]["note_ids"] == [ids[0]]


def test_experience_without_notes_is_refused(make_client, store):
    store.touch(OWNER)
    exp = store.add_experience(OWNER, "還沒聊")["id"]
    writer = FakeWriter(store, {"points": []})
    assert make_client(writer).post(f"/api/experiences/{exp}/drafts").status_code == 409
    assert writer.sent == []  # no request was made


def test_cannot_write_or_read_other_owners_experience(make_client, store, notes):
    exp, ids = notes
    client = make_client(FakeWriter(store, {"points": [point(ids)]}))
    client.post(f"/api/experiences/{exp}/drafts")
    other = {"X-Owner-Id": OTHER_OWNER}
    assert client.post(f"/api/experiences/{exp}/drafts", headers=other).status_code == 404
    assert client.get(f"/api/experiences/{exp}/drafts", headers=other).json() == {"points": []}


def test_cut_off_reply_is_an_error(make_client, store, notes):
    exp, ids = notes
    client = make_client(FakeWriter(store, {"points": [point(ids)]}, stop_reason="max_tokens"))
    assert client.post(f"/api/experiences/{exp}/drafts").status_code == 502
    assert client.get(f"/api/experiences/{exp}/drafts").json() == {"points": []}


def test_deleting_the_experience_deletes_its_points(make_client, store, notes):
    exp, ids = notes
    client = make_client(FakeWriter(store, {"points": [point(ids)]}))
    client.post(f"/api/experiences/{exp}/drafts")
    store.delete_experience(OWNER, exp)
    assert store.list_drafts(OWNER, exp) == []
