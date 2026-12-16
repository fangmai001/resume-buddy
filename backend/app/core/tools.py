"""Tools the model can call to save and read notes.

Tool use works like this: we describe each tool (name, purpose, JSON schema of its
input) in the request. When the model wants one, it stops with stop_reason
"tool_use" and a `tool_use` block holding the input. We run the tool ourselves and
send the result back as a `tool_result`; the model then carries on with its reply.

The descriptions below are written for the model: they are its only manual.
"""

import json
from dataclasses import dataclass

from app.core.notes import KINDS, STATUSES, NoteStore, NotFound

# `strict: True` makes the API guarantee the input matches the schema exactly.
# Strict schemas need every property listed in `required`; optional ones are
# written as "may be null" instead of being left out.
TOOLS = [
    {
        "name": "list_notes",
        "description": (
            "讀出已經記下的經驗與筆記。新對話一開始、或使用者提到之前聊過的經驗時，先用它看看"
            "已經知道什麼，避免重複問。experience_id 為 null 時列出全部經驗。"
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "experience_id": {
                    "type": ["integer", "null"],
                    "description": "只看這段經驗；null 表示全部",
                },
            },
            "required": ["experience_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "save_note",
        "description": (
            "記下一則使用者親口說的事實。一則筆記只記一件事。只記使用者說過的話，"
            "不記你的推測、建議或潤飾後的說法。要記到已有的經驗就給 experience_id；"
            "是新的一段經驗就給 new_experience_title（兩者擇一）。"
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "experience_id": {
                    "type": ["integer", "null"],
                    "description": "已有經驗的 id（從 list_notes 或先前的 save_note 結果得知）",
                },
                "new_experience_title": {
                    "type": ["string", "null"],
                    "description": "新經驗的短標題，例如「訂單匯入流程重構」",
                },
                "kind": {"type": "string", "enum": KINDS, "description": "這則事實屬於哪一類"},
                "content": {
                    "type": "string",
                    "description": "用一兩句話寫下這個事實，保留具體的數字與名詞",
                },
                "quote": {
                    "type": "string",
                    "description": "使用者的原話（擷取能佐證這則事實的那一句）",
                },
                "status": {
                    "type": "string",
                    "enum": STATUSES,
                    "description": "「待補」表示使用者記不得，之後要回去查",
                },
            },
            "required": [
                "experience_id", "new_experience_title", "kind", "content", "quote", "status",
            ],
            "additionalProperties": False,
        },
    },
    {
        "name": "update_note",
        "description": (
            "修改一則筆記：使用者補上了「待補」的資料，或更正了之前說的事。"
            "不改的欄位給 null。quote 換成使用者這次說的原話。"
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "note_id": {"type": "integer"},
                "kind": {"anyOf": [{"type": "string", "enum": KINDS}, {"type": "null"}]},
                "content": {"type": ["string", "null"]},
                "quote": {"type": ["string", "null"]},
                "status": {"anyOf": [{"type": "string", "enum": STATUSES}, {"type": "null"}]},
            },
            "required": ["note_id", "kind", "content", "quote", "status"],
            "additionalProperties": False,
        },
    },
]


@dataclass
class ToolResult:
    content: str  # sent back to the model (JSON text)
    is_error: bool = False
    # A short line for the chat UI, e.g. "已記下：…", or None for read-only tools.
    notice: str | None = None


def run_tool(
    store: NoteStore, owner_id: str, conversation_id: str, name: str, args: dict
) -> ToolResult:
    """Run one tool call. Mistakes come back as is_error results the model can fix."""
    try:
        if name == "list_notes":
            experiences = store.list_experiences(owner_id, args.get("experience_id"))
            return ToolResult(_json({"experiences": experiences}))

        if name == "save_note":
            exp_id, title = args.get("experience_id"), (args.get("new_experience_title") or "").strip()
            if (exp_id is None) == (not title):
                return _error("experience_id 與 new_experience_title 要剛好給一個")
            if exp_id is None:
                exp_id = store.add_experience(owner_id, title)["id"]
            note = store.add_note(
                owner_id,
                exp_id,
                kind=args["kind"],
                content=args["content"],
                quote=args["quote"],
                status=args["status"],
                conversation_id=conversation_id,
            )
            return ToolResult(_json(note), notice=f"已記下：{note['content']}")

        if name == "update_note":
            note = store.update_note(
                owner_id,
                args["note_id"],
                by_user=False,
                kind=args.get("kind"),
                content=args.get("content"),
                quote=args.get("quote"),
                status=args.get("status"),
            )
            return ToolResult(_json(note), notice=f"已更新：{note['content']}")

        return _error(f"沒有叫 {name} 的工具")
    except NotFound as e:
        return _error(f"找不到 {e}")
    except (KeyError, TypeError, ValueError) as e:
        return _error(f"輸入有誤：{e}")


def _json(data) -> str:
    return json.dumps(data, ensure_ascii=False)


def _error(message: str) -> ToolResult:
    return ToolResult(_json({"error": message}), is_error=True)
