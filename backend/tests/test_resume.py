"""Stage 3: choosing versions and putting the resume together (no AI involved)."""

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.core.notes import NoteStore
from app.main import app, get_store
from tests.conftest import OTHER_OWNER, OWNER


def point(note_ids, topic, gap=""):
    return {
        "topic": topic,
        "note_ids": note_ids,
        "technical": f"{topic}（技術）{gap}",
        "impact": f"{topic}（影響）{gap}",
        "concise": f"{topic}（精簡）",
    }


@pytest.fixture
def filled(store):
    """Two experiences; the first has two points, the second has none yet."""
    store.touch(OWNER)
    exp = store.add_experience(OWNER, "訂單匯入流程重構")["id"]
    a = store.add_note(OWNER, exp, kind="成果", content="對帳 2 小時降到 10 分鐘", quote="十分鐘就好", status="確認")
    b = store.add_note(OWNER, exp, kind="成果", content="客服單減少", quote="少很多", status="待補")
    points = store.replace_drafts(OWNER, exp, [
        point([a["id"]], "對帳自動化"),
        point([b["id"]], "客服單減少", gap="【待確認：減少幅度】"),
    ])
    store.add_experience(OWNER, "還沒寫的經驗")
    return exp, points, (a["id"], b["id"])


@pytest.fixture
def client(store):
    app.dependency_overrides[get_store] = lambda: store
    yield TestClient(app, headers={"X-Owner-Id": OWNER})
    app.dependency_overrides.clear()


def resume_of(client):
    return client.get("/api/resume").json()["markdown"]


def test_default_version_is_impact(client, filled):
    md = resume_of(client)
    assert "- 對帳自動化（影響）" in md
    assert "（技術）" not in md.split("---")[0]


def test_resume_part_has_only_chosen_sentences_and_blanks(client, filled):
    exp, points, _ = filled
    client.patch(f"/api/drafts/{points[0]['id']}", json={"chosen": "technical"})
    client.patch(f"/api/drafts/{points[1]['id']}", json={"chosen": None})  # left out
    resume, checklist = resume_of(client).split("\n---\n")
    assert "- 對帳自動化（技術）" in resume
    assert "客服單減少" not in resume
    assert "【待填：公司／職稱／任職期間】" in resume
    assert "## 關鍵成果\n\n- 對帳自動化（精簡）" in resume
    # No notes, ids or quotes in the part that is sent out.
    assert "#" + str(points[0]["note_ids"][0]) not in resume and "十分鐘就好" not in resume
    assert "送出前整段刪除" in checklist


def test_checklist_lists_gaps_sources_and_missing_experiences(client, filled):
    _, _, (a, b) = filled
    checklist = resume_of(client).split("\n---\n")[1]
    assert "【待確認：減少幅度】" in checklist
    assert "「還沒寫的經驗」還沒有產生履歷句" in checklist
    assert f"筆記 #{a}［成果］對帳 2 小時降到 10 分鐘：「十分鐘就好」" in checklist


def test_editing_a_note_marks_points_outdated(client, store, filled, monkeypatch):
    exp, _, (a, _) = filled
    assert not client.get("/api/drafts").json()["experiences"][0]["outdated"]
    monkeypatch.setattr("app.core.notes._now", lambda: "2999-01-01T00:00:00+00:00")
    store.update_note(OWNER, a, by_user=True, content="對帳降到 9 分鐘")
    assert client.get("/api/drafts").json()["experiences"][0]["outdated"]
    assert "筆記在寫完履歷句之後改過" in resume_of(client)


def test_deleting_a_cited_note_marks_points_outdated(client, store, filled):
    exp, _, (a, _) = filled
    store.delete_note(OWNER, a)
    assert client.get("/api/drafts").json()["experiences"][0]["outdated"]
    assert f"筆記 #{a}：已刪除" in resume_of(client)


def test_all_drafts_lists_experiences_oldest_first(client, filled):
    data = client.get("/api/drafts").json()["experiences"]
    assert [e["title"] for e in data] == ["訂單匯入流程重構", "還沒寫的經驗"]
    assert [len(e["points"]) for e in data] == [2, 0]


def test_choose_rejects_unknown_version_and_other_owners(client, filled):
    _, points, _ = filled
    pid = points[0]["id"]
    assert client.patch(f"/api/drafts/{pid}", json={"chosen": "fancy"}).status_code == 422
    other = {"X-Owner-Id": OTHER_OWNER}
    assert client.patch(f"/api/drafts/{pid}", json={"chosen": None}, headers=other).status_code == 404
    assert client.get("/api/drafts", headers=other).json() == {"experiences": []}


def test_empty_resume_still_has_blanks(client, store):
    store.touch(OWNER)
    md = resume_of(client)
    assert "【待填：姓名、聯絡方式、求職目標】" in md and "還沒有選好的履歷句" in md


def test_old_database_gets_the_chosen_column(tmp_path):
    path = str(tmp_path / "old.db")
    db = sqlite3.connect(path)  # a drafts table from before `chosen` existed
    db.execute("CREATE TABLE drafts (id INTEGER PRIMARY KEY, owner_id TEXT, experience_id INTEGER, "
               "position INTEGER, topic TEXT, note_ids TEXT, technical TEXT, impact TEXT, "
               "concise TEXT, created_at TEXT)")
    db.close()
    NoteStore(path)
    db = sqlite3.connect(path)
    assert "chosen" in [r[1] for r in db.execute("PRAGMA table_info(drafts)")]
