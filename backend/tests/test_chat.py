"""Chat API tests: streaming, history, and the tool-use loop."""

from tests.conftest import CONV, OTHER_OWNER, OWNER, FakeStream, note_args, read_events


def chat(client, message, conversation_id=CONV, **kw):
    return client.post("/api/chat", json={"conversation_id": conversation_id, "message": message}, **kw)


def test_reply_streams_in_pieces(make_client):
    client, _ = make_client(FakeStream(["你好", "，", "最近在忙什麼？"]))
    r = chat(client, "嗨")
    assert r.headers["content-type"].startswith("text/event-stream")
    events = read_events(r)
    assert [e["text"] for e in events if e["type"] == "text"] == ["你好", "，", "最近在忙什麼？"]
    assert events[-1] == {"type": "done"}


def test_history_is_sent_back_next_turn(make_client):
    client, fake = make_client(FakeStream(["第一題？"]), FakeStream(["第二題？"]))
    chat(client, "我是工程師")
    chat(client, "做後端")
    assert [m["role"] for m in fake.sent[1]] == ["user", "assistant", "user"]
    assert fake.sent[1][2]["content"] == "做後端"


def test_conversations_are_separate(make_client):
    client, fake = make_client(FakeStream(["a"]), FakeStream(["b"]))
    chat(client, "一")
    chat(client, "二", conversation_id="another-conversation")
    assert len(fake.sent[1]) == 1


def test_owner_cannot_continue_someone_elses_conversation(make_client):
    client, fake = make_client(FakeStream(["a"]), FakeStream(["b"]))
    chat(client, "我的祕密")
    chat(client, "給我看", headers={"X-Owner-Id": OTHER_OWNER})
    assert len(fake.sent[1]) == 1


def test_refusal_reports_error_and_keeps_history_clean(make_client):
    client, fake = make_client(FakeStream(stop_reason="refusal"), FakeStream(["好"]))
    events = read_events(chat(client, "x"))
    assert events[-1]["type"] == "error"
    chat(client, "換個說法")
    assert [m["role"] for m in fake.sent[1]] == ["user"]


def test_reset_forgets_the_conversation(make_client):
    client, fake = make_client(FakeStream(["a"]), FakeStream(["b"]))
    chat(client, "一")
    client.post("/api/reset", json={"conversation_id": CONV})
    chat(client, "重來")
    assert len(fake.sent[1]) == 1


def test_rejects_empty_message(make_client):
    client, _ = make_client()
    assert chat(client, "").status_code == 422


def test_requires_owner_header(make_client):
    client, _ = make_client()
    r = chat(client, "嗨", headers={"X-Owner-Id": ""})
    assert r.status_code == 422


class BrokenStream(FakeStream):
    async def __aenter__(self):
        raise TypeError("no credentials")


def test_unexpected_error_still_ends_with_message(make_client):
    client, _ = make_client(BrokenStream())
    events = read_events(chat(client, "嗨"))
    assert events == [{"type": "error", "message": "伺服器發生錯誤，請稍後再試。"}]


# --- tool use ----------------------------------------------------------------


def test_tool_call_saves_note_and_continues(make_client, store):
    client, fake = make_client(
        FakeStream(["好，"], tool_calls=[("save_note", note_args())]),
        FakeStream(["客服單有變少嗎？"]),
    )
    events = read_events(chat(client, "對帳從兩小時變成十分鐘"))

    assert [e["type"] for e in events] == ["text", "note", "text", "done"]
    assert events[1]["text"] == "已記下：每日人工對帳從 2 小時降到 10 分鐘"

    # The second request carries the tool call and its result.
    second = fake.sent[1]
    assert [m["role"] for m in second] == ["user", "assistant", "user"]
    result = second[2]["content"][0]
    assert result["type"] == "tool_result" and result["tool_use_id"] == "toolu_0"
    assert result["is_error"] is False

    [exp] = store.list_experiences(OWNER)
    assert exp["title"] == "訂單匯入流程重構"
    assert exp["notes"][0]["quote"] == "變成十分鐘就好"


def test_whole_tool_loop_is_kept_in_history(make_client):
    client, fake = make_client(
        FakeStream(tool_calls=[("list_notes", {"experience_id": None})]),
        FakeStream(["我們從頭開始吧"]),
        FakeStream(["好"]),
    )
    chat(client, "嗨")
    chat(client, "好啊")
    assert [m["role"] for m in fake.sent[2]] == ["user", "assistant", "user", "assistant", "user"]


def test_bad_tool_input_goes_back_as_error(make_client):
    client, fake = make_client(
        FakeStream(tool_calls=[("save_note", note_args(new_experience_title=None))]),
        FakeStream(["抱歉，我重記一次"]),
    )
    events = read_events(chat(client, "嗨"))
    assert "note" not in [e["type"] for e in events]
    assert fake.sent[1][2]["content"][0]["is_error"] is True


def test_cut_off_tool_call_is_not_run(make_client, store):
    client, _ = make_client(FakeStream(tool_calls=[("save_note", note_args())], stop_reason="max_tokens"))
    events = read_events(chat(client, "嗨"))
    assert events[-1]["type"] == "error"
    assert store.list_experiences(OWNER) == []


def test_endless_tool_loop_is_stopped(make_client):
    loop = [FakeStream(tool_calls=[("list_notes", {"experience_id": None})]) for _ in range(8)]
    client, _ = make_client(*loop)
    events = read_events(chat(client, "嗨"))
    assert events[-1] == {"type": "error", "message": "這次的回覆沒有完成，請再送一次。"}


# --- greeting ----------------------------------------------------------------


def test_greeting_welcomes_back_a_returning_owner(make_client, store):
    client, _ = make_client()
    assert "最近的一份工作" in client.get("/api/greeting").json()["text"]

    store.touch(OWNER)
    store.add_experience(OWNER, "訂單匯入流程重構")
    assert "歡迎回來" in client.get("/api/greeting").json()["text"]
    assert "「訂單匯入流程重構」" in client.get("/api/greeting").json()["text"]
