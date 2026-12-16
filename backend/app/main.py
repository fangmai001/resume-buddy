"""HTTP layer: the API the React frontend talks to.

POST /api/chat answers with Server-Sent Events (SSE): instead of one JSON body,
the response stays open and sends small `data: {...}` lines as Claude writes,
so the browser can show the reply while it is still being generated.

There are no accounts. The browser makes up a random id once, keeps it, and sends
it in the `X-Owner-Id` header; it is the key to that visitor's notes. (A header
rather than the URL, so it doesn't end up in access logs.)
"""

import json
import logging
from functools import lru_cache
from pathlib import Path

import anthropic
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import config
from app.core.interviewer import Interviewer, ReplyFailed, ReplyRefused
from app.core.notes import KINDS, STATUSES, NoteStore, NotFound
from app.core.resume import build_resume
from app.core.writer import NothingToWrite, WriteFailed, Writer

log = logging.getLogger("resume-buddy")

app = FastAPI(title="resume-buddy")


@lru_cache
def get_store() -> NoteStore:
    return NoteStore(config.DB_PATH)


@lru_cache
def get_interviewer() -> Interviewer:
    """One shared Interviewer, created on first use (so importing needs no credentials).

    Routes receive it through FastAPI's Depends(); tests replace it with a fake
    via app.dependency_overrides.
    """
    return Interviewer(get_store())


@lru_cache
def get_writer() -> Writer:
    return Writer(get_store())


def owner_id(x_owner_id: str = Header(min_length=8, max_length=64)) -> str:
    """The visitor's id, from the X-Owner-Id header."""
    return x_owner_id


Id = Field(min_length=8, max_length=64)


class ChatRequest(BaseModel):
    conversation_id: str = Id
    message: str = Field(min_length=1, max_length=config.MAX_MESSAGE_CHARS)


class ResetRequest(BaseModel):
    conversation_id: str = Id


class NoteChange(BaseModel):
    kind: str | None = None
    content: str | None = Field(default=None, min_length=1, max_length=2000)
    quote: str | None = Field(default=None, max_length=2000)
    status: str | None = None


class VersionChoice(BaseModel):
    chosen: str | None  # "technical" / "impact" / "concise", or null to leave the point out


class ExperienceChange(BaseModel):
    title: str = Field(min_length=1, max_length=200)


def sse(event: dict) -> str:
    """Format one Server-Sent Event."""
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/greeting")
def greeting(
    owner: str = Depends(owner_id), interviewer: Interviewer = Depends(get_interviewer)
) -> dict:
    return {"text": interviewer.greeting(owner)}


@app.post("/api/chat")
async def chat(
    req: ChatRequest,
    owner: str = Depends(owner_id),
    interviewer: Interviewer = Depends(get_interviewer),
) -> StreamingResponse:
    async def events():
        try:
            async for event in interviewer.reply(owner, req.conversation_id, req.message):
                yield sse(event)
            yield sse({"type": "done"})
        except ReplyRefused:
            yield sse({"type": "error", "message": "這則訊息沒辦法回覆，換個說法再試一次？"})
        except ReplyFailed:
            log.exception("Reply could not be finished")
            yield sse({"type": "error", "message": "這次的回覆沒有完成，請再送一次。"})
        except anthropic.RateLimitError:
            yield sse({"type": "error", "message": "現在使用的人有點多，請稍等一下再試。"})
        except anthropic.AuthenticationError:
            log.exception("Claude API authentication failed")
            yield sse({"type": "error", "message": "伺服器的 API 金鑰設定有問題。"})
        except anthropic.APIError:
            log.exception("Claude API error")
            yield sse({"type": "error", "message": "連線到 AI 時出了問題，請再試一次。"})
        except Exception:
            # Anything else (for example no API key configured): log the details for
            # us, and still end the stream with a message instead of cutting off.
            log.exception("Unexpected error while replying")
            yield sse({"type": "error", "message": "伺服器發生錯誤，請稍後再試。"})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        # Tell proxies not to buffer, or the pieces would arrive all at once.
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/reset")
def reset(req: ResetRequest, interviewer: Interviewer = Depends(get_interviewer)) -> dict:
    interviewer.reset(req.conversation_id)
    return {"status": "ok"}


# --- the notes panel ----------------------------------------------------------


@app.get("/api/notes")
def list_notes(owner: str = Depends(owner_id), store: NoteStore = Depends(get_store)) -> dict:
    store.touch(owner, config.NOTES_TTL_SECONDS)
    return {"experiences": store.list_experiences(owner), "kinds": KINDS, "statuses": STATUSES}


@app.patch("/api/notes/{note_id}")
def edit_note(
    note_id: int,
    change: NoteChange,
    owner: str = Depends(owner_id),
    store: NoteStore = Depends(get_store),
) -> dict:
    try:
        return store.update_note(owner, note_id, by_user=True, **change.model_dump())
    except NotFound:
        raise HTTPException(404, "找不到這則筆記")
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.delete("/api/notes/{note_id}")
def delete_note(
    note_id: int, owner: str = Depends(owner_id), store: NoteStore = Depends(get_store)
) -> dict:
    try:
        store.delete_note(owner, note_id)
    except NotFound:
        raise HTTPException(404, "找不到這則筆記")
    return {"status": "ok"}


@app.patch("/api/experiences/{experience_id}")
def rename_experience(
    experience_id: int,
    change: ExperienceChange,
    owner: str = Depends(owner_id),
    store: NoteStore = Depends(get_store),
) -> dict:
    try:
        store.rename_experience(owner, experience_id, change.title)
    except NotFound:
        raise HTTPException(404, "找不到這段經驗")
    return {"status": "ok"}


@app.delete("/api/experiences/{experience_id}")
def delete_experience(
    experience_id: int, owner: str = Depends(owner_id), store: NoteStore = Depends(get_store)
) -> dict:
    try:
        store.delete_experience(owner, experience_id)
    except NotFound:
        raise HTTPException(404, "找不到這段經驗")
    return {"status": "ok"}


# --- resume sentences (stage 3) -------------------------------------------------


@app.get("/api/drafts")
def all_drafts(owner: str = Depends(owner_id), store: NoteStore = Depends(get_store)) -> dict:
    """Every experience with its notes and resume sentences, for the resume page."""
    store.touch(owner, config.NOTES_TTL_SECONDS)
    return {"experiences": store.resume_material(owner)}


@app.patch("/api/drafts/{draft_id}")
def choose_version(
    draft_id: int,
    choice: VersionChoice,
    owner: str = Depends(owner_id),
    store: NoteStore = Depends(get_store),
) -> dict:
    try:
        store.choose_version(owner, draft_id, choice.chosen)
    except NotFound:
        raise HTTPException(404, "找不到這個重點")
    except ValueError as e:
        raise HTTPException(422, str(e))
    return {"status": "ok"}


@app.get("/api/resume")
def resume(owner: str = Depends(owner_id), store: NoteStore = Depends(get_store)) -> dict:
    """The resume as Markdown, built only from the chosen sentences (no AI call)."""
    return {"markdown": build_resume(store.resume_material(owner))}


@app.get("/api/experiences/{experience_id}/drafts")
def list_drafts(
    experience_id: int, owner: str = Depends(owner_id), store: NoteStore = Depends(get_store)
) -> dict:
    return {"points": store.list_drafts(owner, experience_id)}


@app.post("/api/experiences/{experience_id}/drafts")
async def write_drafts(
    experience_id: int, owner: str = Depends(owner_id), writer: Writer = Depends(get_writer)
) -> dict:
    """Write (or rewrite) the resume sentences of one experience. Takes a while."""
    try:
        return {"points": await writer.write(owner, experience_id)}
    except NotFound:
        raise HTTPException(404, "找不到這段經驗")
    except NothingToWrite:
        raise HTTPException(409, "這段經驗還沒有筆記，先聊一聊再來寫。")
    except WriteFailed:
        log.exception("Writing resume sentences failed")
        raise HTTPException(502, "這次沒有寫成功，請再試一次。")
    except anthropic.RateLimitError:
        raise HTTPException(429, "現在使用的人有點多，請稍等一下再試。")
    except anthropic.APIError:
        log.exception("Claude API error while writing")
        raise HTTPException(502, "連線到 AI 時出了問題，請再試一次。")


@app.delete("/api/me")
def forget_me(
    owner: str = Depends(owner_id), interviewer: Interviewer = Depends(get_interviewer)
) -> dict:
    """Delete everything stored for this visitor: notes and open conversations."""
    interviewer.forget_owner(owner)
    return {"status": "ok"}


# In the Docker image the built React app sits in ./static; serve it at "/".
# (In development Vite serves the frontend itself, so the folder is absent.)
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
if STATIC_DIR.is_dir():
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
