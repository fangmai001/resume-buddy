"""HTTP layer: the API the React frontend talks to.

POST /api/chat answers with Server-Sent Events (SSE): instead of one JSON body,
the response stays open and sends small `data: {...}` lines as Claude writes,
so the browser can show the reply while it is still being generated.
"""

import json
import logging
from functools import lru_cache
from pathlib import Path

import anthropic
from fastapi import Depends, FastAPI
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import config
from app.core.interviewer import Interviewer, ReplyRefused
from app.core.prompts import GREETING

log = logging.getLogger("resume-buddy")

app = FastAPI(title="resume-buddy")


@lru_cache
def get_interviewer() -> Interviewer:
    """One shared Interviewer, created on first use (so importing needs no credentials).

    Routes receive it through FastAPI's Depends(); tests replace it with a fake
    via app.dependency_overrides.
    """
    return Interviewer()


class ChatRequest(BaseModel):
    session_id: str = Field(min_length=8, max_length=64)
    message: str = Field(min_length=1, max_length=config.MAX_MESSAGE_CHARS)


class ResetRequest(BaseModel):
    session_id: str = Field(min_length=8, max_length=64)


def sse(event: dict) -> str:
    """Format one Server-Sent Event."""
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/greeting")
def greeting() -> dict:
    return {"text": GREETING}


@app.post("/api/chat")
async def chat(
    req: ChatRequest, interviewer: Interviewer = Depends(get_interviewer)
) -> StreamingResponse:
    async def events():
        try:
            async for piece in interviewer.reply(req.session_id, req.message):
                yield sse({"type": "text", "text": piece})
            yield sse({"type": "done"})
        except ReplyRefused:
            yield sse({"type": "error", "message": "這則訊息沒辦法回覆，換個說法再試一次？"})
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
def reset(
    req: ResetRequest, interviewer: Interviewer = Depends(get_interviewer)
) -> dict:
    interviewer.reset(req.session_id)
    return {"status": "ok"}


# In the Docker image the built React app sits in ./static; serve it at "/".
# (In development Vite serves the frontend itself, so the folder is absent.)
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
if STATIC_DIR.is_dir():
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
