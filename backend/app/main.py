"""HTTP layer: the API the React frontend talks to.

POST /api/chat answers with Server-Sent Events (SSE): instead of one JSON body,
the response stays open and sends small `data: {...}` lines as Claude writes,
so the browser can show the reply while it is still being generated.

There are no accounts. The browser makes up a random id once, keeps it, and sends
it in the `X-Owner-Id` header; it is the key to that visitor's notes. (A header
rather than the URL, so it doesn't end up in access logs.)
"""

import asyncio
import json
import logging
import re
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

import anthropic
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import config
from app.core.interviewer import Interviewer, ReplyFailed, ReplyRefused
from app.core.notes import KINDS, STATUSES, NoteStore, NotFound
from app.core.resume import build_resume
from app.core.usage import CHAT_COST, WRITE_COST, PersonLimitReached, SiteLimitReached, UsageLimiter
from app.core.writer import NothingToWrite, WriteFailed, Writer

log = logging.getLogger("resume-buddy")

PURGE_EVERY_SECONDS = 3600
MAX_BODY_BYTES = 64 * 1024  # far above any real request; keeps a small server from filling up


def purge() -> None:
    """Delete what is past its time, even if no visitor comes by to trigger it."""
    if config.NOTES_TTL_SECONDS > 0:
        get_store().purge_idle(config.NOTES_TTL_SECONDS)
    get_limiter().purge()
    if get_interviewer.cache_info().currsize:  # don't create one just for this
        get_interviewer().forget_idle()


@asynccontextmanager
async def lifespan(_: FastAPI):
    async def purge_regularly():
        while True:
            try:
                purge()
            except Exception:
                log.exception("Purging old data failed")  # and try again next time
            await asyncio.sleep(PURGE_EVERY_SECONDS)

    task = asyncio.create_task(purge_regularly())
    yield
    task.cancel()


app = FastAPI(title="resume-buddy", lifespan=lifespan)


@app.middleware("http")
async def protect(request: Request, call_next):
    """Refuse oversized requests, and tell the browser to run only our own scripts
    (a visitor's API key sits in the page, so no foreign script may get in)."""
    size = request.headers.get("content-length", "0")
    if not size.isdigit() or int(size) > MAX_BODY_BYTES:
        return JSONResponse({"detail": "送出的內容太大了。"}, 413)
    response = await call_next(request)
    if not request.url.path.startswith(("/docs", "/redoc")):  # FastAPI's docs load from a CDN
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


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


@lru_cache
def get_limiter() -> UsageLimiter:
    return UsageLimiter(config.DB_PATH, config.DAILY_LIMIT_PER_PERSON, config.DAILY_LIMIT_SITE)


def client_address(request: Request) -> str:
    """The visitor's IP address, used only for the daily limit."""
    if config.CLIENT_IP_HEADER:
        return request.headers.get(config.CLIENT_IP_HEADER, "unknown")
    return request.client.host if request.client else "unknown"


async def own_client(x_api_key: str | None = Header(default=None)):
    """A Claude client using the visitor's own key, or None if they didn't send one.

    It exists for this one request only: the key is never stored or logged.
    """
    if not x_api_key:
        yield None
        return
    if not re.fullmatch(r"sk-ant-[A-Za-z0-9_-]{10,250}", x_api_key):
        raise HTTPException(400, "這不像是 Claude API key，請重新填寫（開頭應該是 sk-ant-）。")
    async with anthropic.AsyncAnthropic(api_key=x_api_key) as client:
        yield client


def spend(limiter: UsageLimiter, address: str, cost: int) -> None:
    """Take credits for an AI call on our key, or answer 429 with what to do instead."""
    try:
        limiter.spend(address, cost)
    except PersonLimitReached:
        raise HTTPException(429, "你今天的免費次數不夠了。每天早上 8 點（台灣時間）重新計算，也可以填入自己的 API key 繼續使用。")
    except SiteLimitReached:
        raise HTTPException(429, "這個 demo 今天的免費次數用完了。每天早上 8 點（台灣時間）重新計算，也可以填入自己的 API key 繼續使用。")


OWN_KEY_REJECTED = "你填的 API key 無法使用，請確認有沒有貼錯、是否已停用。"
OWN_KEY_PROBLEM = "用你的 API key 連線時出了問題，請確認帳戶還有餘額，再試一次。"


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


@app.get("/api/limits")
def limits(
    address: str = Depends(client_address), limiter: UsageLimiter = Depends(get_limiter)
) -> dict:
    """What the page needs to show about this server's rules."""
    return {
        "remaining": limiter.remaining(address),  # null = unlimited
        "write_cost": WRITE_COST,
        "notes_ttl_seconds": config.NOTES_TTL_SECONDS,  # 0 = kept forever
    }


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
    client: anthropic.AsyncAnthropic | None = Depends(own_client),
    address: str = Depends(client_address),
    limiter: UsageLimiter = Depends(get_limiter),
) -> StreamingResponse:
    if client is None:
        spend(limiter, address, CHAT_COST)

    def refund():
        if client is None:
            limiter.refund(address, CHAT_COST)

    async def events():
        try:
            async for event in interviewer.reply(owner, req.conversation_id, req.message, client):
                yield sse(event)
            yield sse({"type": "done"})
        except ReplyRefused:
            yield sse({"type": "error", "message": "這則訊息沒辦法回覆，換個說法再試一次？"})
        except ReplyFailed:
            log.exception("Reply could not be finished")
            yield sse({"type": "error", "message": "這次的回覆沒有完成，請再送一次。"})
        except anthropic.RateLimitError:
            refund()
            yield sse({"type": "error", "message": "現在使用的人有點多，請稍等一下再試。"})
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
            refund()
            if client is None:
                log.exception("Claude API authentication failed")
            yield sse({"type": "error", "message": OWN_KEY_REJECTED if client else "伺服器的 API 金鑰設定有問題。"})
        except anthropic.APIError:
            refund()
            log.exception("Claude API error")
            yield sse({"type": "error", "message": OWN_KEY_PROBLEM if client else "連線到 AI 時出了問題，請再試一次。"})
        except Exception:
            # Anything else (for example no API key configured): log the details for
            # us, and still end the stream with a message instead of cutting off.
            refund()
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
    experience_id: int,
    owner: str = Depends(owner_id),
    writer: Writer = Depends(get_writer),
    client: anthropic.AsyncAnthropic | None = Depends(own_client),
    address: str = Depends(client_address),
    limiter: UsageLimiter = Depends(get_limiter),
) -> dict:
    """Write (or rewrite) the resume sentences of one experience. Takes a while."""
    if client is None:
        spend(limiter, address, WRITE_COST)

    def refund():
        if client is None:
            limiter.refund(address, WRITE_COST)

    try:
        return {"points": await writer.write(owner, experience_id, client)}
    except NotFound:
        refund()
        raise HTTPException(404, "找不到這段經驗")
    except NothingToWrite:
        refund()
        raise HTTPException(409, "這段經驗還沒有筆記，先聊一聊再來寫。")
    except WriteFailed:
        log.exception("Writing resume sentences failed")
        raise HTTPException(502, "這次沒有寫成功，請再試一次。")
    except anthropic.RateLimitError:
        refund()
        raise HTTPException(429, "現在使用的人有點多，請稍等一下再試。")
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        refund()
        if client:
            raise HTTPException(400, OWN_KEY_REJECTED)
        log.exception("Claude API authentication failed")
        raise HTTPException(502, "伺服器的 API 金鑰設定有問題。")
    except anthropic.APIError:
        refund()
        log.exception("Claude API error while writing")
        raise HTTPException(502, OWN_KEY_PROBLEM if client else "連線到 AI 時出了問題，請再試一次。")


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
