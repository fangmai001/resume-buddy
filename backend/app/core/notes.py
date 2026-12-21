"""The note store: facts the user told us, saved in SQLite.

Two levels:
- an *experience* is one project or one improvement (not a whole job),
- a *note* is one fact about it, with the user's own words (`quote`) kept as its source.

There are no accounts. Each browser makes up a random `owner_id` and sends it with
every request; every query here filters on it, so one visitor can never read or
change another visitor's notes.
"""

import json
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

KINDS = ["背景", "困難", "做法", "成果", "取捨", "其他"]
STATUSES = ["確認", "待補"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS owners (
    id        TEXT PRIMARY KEY,
    last_seen REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS experiences (
    id         INTEGER PRIMARY KEY,
    owner_id   TEXT NOT NULL REFERENCES owners(id) ON DELETE CASCADE,
    title      TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
    id              INTEGER PRIMARY KEY,
    owner_id        TEXT NOT NULL REFERENCES owners(id) ON DELETE CASCADE,
    experience_id   INTEGER NOT NULL REFERENCES experiences(id) ON DELETE CASCADE,
    kind            TEXT NOT NULL,
    content         TEXT NOT NULL,
    quote           TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL,
    conversation_id TEXT,
    edited          INTEGER NOT NULL DEFAULT 0,  -- 1 = changed by hand in the notes panel
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
-- Resume sentences written from an experience's notes (stage 3). One row is one
-- point of the experience, written three ways. note_ids (a JSON list) are the
-- notes the point rests on: the sentence's sources.
CREATE TABLE IF NOT EXISTS drafts (
    id            INTEGER PRIMARY KEY,
    owner_id      TEXT NOT NULL REFERENCES owners(id) ON DELETE CASCADE,
    experience_id INTEGER NOT NULL REFERENCES experiences(id) ON DELETE CASCADE,
    position      INTEGER NOT NULL,
    topic         TEXT NOT NULL,
    note_ids      TEXT NOT NULL,
    technical     TEXT NOT NULL,  -- 技術深度版
    impact        TEXT NOT NULL,  -- 業務影響版
    concise       TEXT NOT NULL,  -- 精簡版
    chosen        TEXT DEFAULT 'impact',  -- which version goes in the resume; NULL = left out
    created_at    TEXT NOT NULL
);
"""

# The three ways each point is written, in the order they are shown.
VERSIONS = ["technical", "impact", "concise"]


class NotFound(Exception):
    """No such experience or note for this owner."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class NoteStore:
    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript(SCHEMA)
            _add_missing_columns(db)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        # A short-lived connection per operation: simple, and safe to use from
        # FastAPI's worker threads. SQLite opens a file in well under a millisecond.
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")  # needed for ON DELETE CASCADE
        db.execute("PRAGMA secure_delete = ON")  # overwrite deleted notes in the file, too
        try:
            with db:  # commits on success, rolls back on error
                yield db
        finally:
            db.close()

    # --- owners -----------------------------------------------------------

    def touch(self, owner_id: str, ttl_seconds: int = 0) -> None:
        """Mark the owner as active, and delete owners idle longer than ttl_seconds.

        ttl_seconds = 0 keeps everything (running on your own computer). The public
        demo sets it, so a visitor's notes disappear after they stop using it.
        """
        now = time.time()
        with self._db() as db:
            if ttl_seconds > 0:
                db.execute("DELETE FROM owners WHERE last_seen < ?", (now - ttl_seconds,))
            db.execute(
                "INSERT INTO owners (id, last_seen) VALUES (?, ?) "
                "ON CONFLICT(id) DO UPDATE SET last_seen = excluded.last_seen",
                (owner_id, now),
            )

    def purge_idle(self, ttl_seconds: int) -> None:
        """Delete owners idle longer than ttl_seconds, also when nobody visits."""
        with self._db() as db:
            db.execute("DELETE FROM owners WHERE last_seen < ?", (time.time() - ttl_seconds,))

    def delete_owner(self, owner_id: str) -> None:
        """Forget everything about this owner (cascades to experiences and notes)."""
        with self._db() as db:
            db.execute("DELETE FROM owners WHERE id = ?", (owner_id,))

    # --- reading ----------------------------------------------------------

    def list_experiences(self, owner_id: str, experience_id: int | None = None) -> list[dict]:
        """Experiences (newest first), each with its notes (oldest first)."""
        with self._db() as db:
            sql = "SELECT id, title, created_at FROM experiences WHERE owner_id = ?"
            args: list = [owner_id]
            if experience_id is not None:
                sql += " AND id = ?"
                args.append(experience_id)
            experiences = [dict(r) for r in db.execute(sql + " ORDER BY id DESC", args)]
            for exp in experiences:
                rows = db.execute(
                    "SELECT id, kind, content, quote, status, edited, created_at, updated_at "
                    "FROM notes WHERE owner_id = ? AND experience_id = ? ORDER BY id",
                    (owner_id, exp["id"]),
                )
                exp["notes"] = [{**dict(r), "edited": bool(r["edited"])} for r in rows]
        if experience_id is not None and not experiences:
            raise NotFound(f"experience {experience_id}")
        return experiences

    def experience_titles(self, owner_id: str, limit: int = 5) -> list[str]:
        with self._db() as db:
            rows = db.execute(
                "SELECT title FROM experiences WHERE owner_id = ? ORDER BY id DESC LIMIT ?",
                (owner_id, limit),
            )
            return [r["title"] for r in rows]

    # --- writing ----------------------------------------------------------

    def add_experience(self, owner_id: str, title: str) -> dict:
        with self._db() as db:
            cur = db.execute(
                "INSERT INTO experiences (owner_id, title, created_at) VALUES (?, ?, ?)",
                (owner_id, title.strip(), _now()),
            )
            return {"id": cur.lastrowid, "title": title.strip()}

    def rename_experience(self, owner_id: str, experience_id: int, title: str) -> None:
        with self._db() as db:
            cur = db.execute(
                "UPDATE experiences SET title = ? WHERE id = ? AND owner_id = ?",
                (title.strip(), experience_id, owner_id),
            )
            if cur.rowcount == 0:
                raise NotFound(f"experience {experience_id}")

    def delete_experience(self, owner_id: str, experience_id: int) -> None:
        with self._db() as db:
            cur = db.execute(
                "DELETE FROM experiences WHERE id = ? AND owner_id = ?", (experience_id, owner_id)
            )
            if cur.rowcount == 0:
                raise NotFound(f"experience {experience_id}")

    def add_note(
        self,
        owner_id: str,
        experience_id: int,
        *,
        kind: str,
        content: str,
        quote: str,
        status: str,
        conversation_id: str | None = None,
    ) -> dict:
        _check(kind, status)
        now = _now()
        with self._db() as db:
            owned = db.execute(
                "SELECT 1 FROM experiences WHERE id = ? AND owner_id = ?", (experience_id, owner_id)
            ).fetchone()
            if not owned:
                raise NotFound(f"experience {experience_id}")
            cur = db.execute(
                "INSERT INTO notes (owner_id, experience_id, kind, content, quote, status, "
                "conversation_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (owner_id, experience_id, kind, content.strip(), quote.strip(), status,
                 conversation_id, now, now),
            )
            return self._note(db, owner_id, cur.lastrowid)

    def update_note(self, owner_id: str, note_id: int, *, by_user: bool, **changes) -> dict:
        """Change some of kind / content / quote / status. None values are left alone.

        by_user=True means it was edited in the notes panel rather than from
        something said in the chat, so it is marked as `edited`.
        """
        changes = {k: v for k, v in changes.items() if v is not None}
        _check(changes.get("kind"), changes.get("status"))
        unknown = set(changes) - {"kind", "content", "quote", "status"}
        if unknown:
            raise ValueError(f"cannot change {', '.join(sorted(unknown))}")
        with self._db() as db:
            self._note(db, owner_id, note_id)  # raises NotFound
            sets = [f"{k} = ?" for k in changes] + ["updated_at = ?"]
            args = [v.strip() if isinstance(v, str) else v for v in changes.values()] + [_now()]
            if by_user:
                sets.append("edited = 1")
            db.execute(
                f"UPDATE notes SET {', '.join(sets)} WHERE id = ? AND owner_id = ?",
                (*args, note_id, owner_id),
            )
            return self._note(db, owner_id, note_id)

    def delete_note(self, owner_id: str, note_id: int) -> None:
        with self._db() as db:
            cur = db.execute("DELETE FROM notes WHERE id = ? AND owner_id = ?", (note_id, owner_id))
            if cur.rowcount == 0:
                raise NotFound(f"note {note_id}")

    # --- drafts (resume sentences) ------------------------------------------

    def replace_drafts(self, owner_id: str, experience_id: int, points: list[dict]) -> list[dict]:
        """Store freshly written points for an experience, replacing the old ones.

        Each point: {"topic", "note_ids", "technical", "impact", "concise"}.
        """
        now = _now()
        with self._db() as db:
            owned = db.execute(
                "SELECT 1 FROM experiences WHERE id = ? AND owner_id = ?", (experience_id, owner_id)
            ).fetchone()
            if not owned:
                raise NotFound(f"experience {experience_id}")
            db.execute(
                "DELETE FROM drafts WHERE experience_id = ? AND owner_id = ?",
                (experience_id, owner_id),
            )
            for position, p in enumerate(points):
                db.execute(
                    "INSERT INTO drafts (owner_id, experience_id, position, topic, note_ids, "
                    "technical, impact, concise, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (owner_id, experience_id, position, p["topic"], json.dumps(p["note_ids"]),
                     p["technical"], p["impact"], p["concise"], now),
                )
        return self.list_drafts(owner_id, experience_id)

    def list_drafts(self, owner_id: str, experience_id: int) -> list[dict]:
        with self._db() as db:
            rows = db.execute(
                "SELECT id, topic, note_ids, technical, impact, concise, chosen, created_at "
                "FROM drafts WHERE experience_id = ? AND owner_id = ? ORDER BY position",
                (experience_id, owner_id),
            )
            return [{**dict(r), "note_ids": json.loads(r["note_ids"])} for r in rows]

    def choose_version(self, owner_id: str, draft_id: int, chosen: str | None) -> None:
        """Pick which version of a point goes into the resume (None = leave it out)."""
        if chosen is not None and chosen not in VERSIONS:
            raise ValueError(f"chosen must be one of {VERSIONS} or null")
        with self._db() as db:
            cur = db.execute(
                "UPDATE drafts SET chosen = ? WHERE id = ? AND owner_id = ?",
                (chosen, draft_id, owner_id),
            )
            if cur.rowcount == 0:
                raise NotFound(f"draft {draft_id}")

    def resume_material(self, owner_id: str) -> list[dict]:
        """Everything the resume page needs: experiences (oldest first, the order they
        were told in), each with its notes, its points, and whether the points are
        outdated because notes changed after they were written."""
        experiences = list(reversed(self.list_experiences(owner_id)))
        for exp in experiences:
            exp["points"] = self.list_drafts(owner_id, exp["id"])
            exp["outdated"] = _outdated(exp["notes"], exp["points"])
        return experiences

    @staticmethod
    def _note(db: sqlite3.Connection, owner_id: str, note_id: int) -> dict:
        row = db.execute(
            "SELECT n.id, n.experience_id, e.title AS experience_title, n.kind, n.content, "
            "n.quote, n.status, n.edited FROM notes n JOIN experiences e ON e.id = n.experience_id "
            "WHERE n.id = ? AND n.owner_id = ?",
            (note_id, owner_id),
        ).fetchone()
        if not row:
            raise NotFound(f"note {note_id}")
        return {**dict(row), "edited": bool(row["edited"])}


def _outdated(notes: list[dict], points: list[dict]) -> bool:
    """True if notes were added, changed or deleted after the points were written."""
    if not points:
        return False
    written = min(p["created_at"] for p in points)
    if any(n["updated_at"] > written for n in notes):
        return True
    known = {n["id"] for n in notes}
    return any(i not in known for p in points for i in p["note_ids"])


def _add_missing_columns(db: sqlite3.Connection) -> None:
    """Columns added after a table was first created (CREATE TABLE IF NOT EXISTS
    leaves an existing table as it is, so new columns are added here)."""
    columns = {r["name"] for r in db.execute("PRAGMA table_info(drafts)")}
    if "chosen" not in columns:
        db.execute("ALTER TABLE drafts ADD COLUMN chosen TEXT DEFAULT 'impact'")


def _check(kind: str | None, status: str | None) -> None:
    if kind is not None and kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    if status is not None and status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
