"""Note store, tools and the notes panel API."""

import json
import time

import pytest

from app.core.notes import NotFound
from app.core.tools import run_tool
from tests.conftest import CONV, OTHER_OWNER, OWNER, FakeStream, note_args


@pytest.fixture
def exp_id(store):
    store.touch(OWNER)
    return store.add_experience(OWNER, "訂單匯入流程重構")["id"]


def add(store, exp_id, **kw):
    fields = {"kind": "成果", "content": "對帳 2 小時降到 10 分鐘", "quote": "十分鐘就好", "status": "確認"}
    return store.add_note(OWNER, exp_id, **{**fields, **kw})


# --- store -------------------------------------------------------------------


def test_notes_are_grouped_by_experience(store, exp_id):
    add(store, exp_id)
    add(store, exp_id, kind="困難", content="匯入常失敗")
    [exp] = store.list_experiences(OWNER)
    assert [n["kind"] for n in exp["notes"]] == ["成果", "困難"]


def test_owners_cannot_see_each_others_notes(store, exp_id):
    note = add(store, exp_id)
    store.touch(OTHER_OWNER)
    assert store.list_experiences(OTHER_OWNER) == []
    with pytest.raises(NotFound):
        store.add_note(OTHER_OWNER, exp_id, kind="成果", content="x", quote="", status="確認")
    with pytest.raises(NotFound):
        store.update_note(OTHER_OWNER, note["id"], by_user=True, content="改掉")
    with pytest.raises(NotFound):
        store.delete_note(OTHER_OWNER, note["id"])


def test_hand_edits_are_marked(store, exp_id):
    note = add(store, exp_id)
    assert store.update_note(OWNER, note["id"], by_user=False, status="待補")["edited"] is False
    assert store.update_note(OWNER, note["id"], by_user=True, content="改過")["edited"] is True


def test_rejects_unknown_kind(store, exp_id):
    with pytest.raises(ValueError):
        add(store, exp_id, kind="心得")


def test_deleting_an_experience_deletes_its_notes(store, exp_id):
    note = add(store, exp_id)
    store.delete_experience(OWNER, exp_id)
    with pytest.raises(NotFound):
        store.delete_note(OWNER, note["id"])


def test_idle_owners_are_deleted(store, exp_id, monkeypatch):
    add(store, exp_id)
    later = time.time() + 2 * 86400
    monkeypatch.setattr(time, "time", lambda: later)
    store.touch(OTHER_OWNER, ttl_seconds=86400)  # any visit cleans up idle owners
    assert store.list_experiences(OWNER) == []


def test_ttl_zero_keeps_everything(store, exp_id, monkeypatch):
    add(store, exp_id)
    later = time.time() + 365 * 86400
    monkeypatch.setattr(time, "time", lambda: later)
    store.touch(OTHER_OWNER, ttl_seconds=0)
    assert len(store.list_experiences(OWNER)) == 1


# --- tools -------------------------------------------------------------------


def test_save_note_into_existing_experience(store, exp_id):
    args = note_args(experience_id=exp_id, new_experience_title=None)
    result = run_tool(store, OWNER, CONV, "save_note", args)
    assert not result.is_error
    assert json.loads(result.content)["experience_id"] == exp_id
    assert len(store.list_experiences(OWNER)) == 1


def test_save_note_needs_exactly_one_experience(store, exp_id):
    both = note_args(experience_id=exp_id)
    assert run_tool(store, OWNER, CONV, "save_note", both).is_error


def test_update_note_tool_leaves_null_fields_alone(store, exp_id):
    note = add(store, exp_id, status="待補")
    args = {"note_id": note["id"], "kind": None, "content": None, "quote": "查到了，是 9 分鐘", "status": "確認"}
    updated = json.loads(run_tool(store, OWNER, CONV, "update_note", args).content)
    assert updated["content"] == note["content"]
    assert (updated["quote"], updated["status"], updated["edited"]) == ("查到了，是 9 分鐘", "確認", False)


def test_list_notes_of_missing_experience_is_an_error(store, exp_id):
    assert run_tool(store, OWNER, CONV, "list_notes", {"experience_id": 999}).is_error


def test_unknown_tool_is_an_error(store):
    assert run_tool(store, OWNER, CONV, "delete_everything", {}).is_error


# --- notes panel API ---------------------------------------------------------


def test_panel_lists_edits_and_deletes(make_client, store, exp_id):
    client, _ = make_client()
    note = add(store, exp_id)

    data = client.get("/api/notes").json()
    assert data["experiences"][0]["notes"][0]["id"] == note["id"]
    assert "成果" in data["kinds"]

    r = client.patch(f"/api/notes/{note['id']}", json={"content": "改成 9 分鐘"})
    assert r.json()["content"] == "改成 9 分鐘" and r.json()["edited"] is True

    assert client.patch(f"/api/notes/{note['id']}", json={"kind": "亂填"}).status_code == 422

    assert client.delete(f"/api/notes/{note['id']}").status_code == 200
    assert client.delete(f"/api/notes/{note['id']}").status_code == 404


def test_panel_renames_and_deletes_experiences(make_client, store, exp_id):
    client, _ = make_client()
    assert client.patch(f"/api/experiences/{exp_id}", json={"title": "新標題"}).status_code == 200
    assert store.experience_titles(OWNER) == ["新標題"]
    assert client.delete(f"/api/experiences/{exp_id}").status_code == 200
    assert client.get("/api/notes").json()["experiences"] == []


def test_panel_cannot_touch_other_owners_notes(make_client, store, exp_id):
    client, _ = make_client()
    note = add(store, exp_id)
    other = {"X-Owner-Id": OTHER_OWNER}
    assert client.get("/api/notes", headers=other).json()["experiences"] == []
    assert client.patch(f"/api/notes/{note['id']}", json={"content": "x"}, headers=other).status_code == 404
    assert client.delete(f"/api/experiences/{exp_id}", headers=other).status_code == 404


def test_forget_me_deletes_notes_and_conversations(make_client, store, exp_id):
    client, fake = make_client(FakeStream(["a"]), FakeStream(["b"]))
    add(store, exp_id)
    client.post("/api/chat", json={"conversation_id": CONV, "message": "一"})
    assert client.delete("/api/me").status_code == 200
    assert store.list_experiences(OWNER) == []
    client.post("/api/chat", json={"conversation_id": CONV, "message": "二"})
    assert len(fake.sent[1]) == 1
