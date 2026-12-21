"""Daily usage limits for the public demo, where every AI call is on the owner's bill.

Two limits, both counted per UTC day in "credits" (a chat message is 1, writing resume
sentences is WRITE_COST because it takes far more tokens):
- per person, so one visitor can't use up the demo;
- for the whole site, so the bill has a ceiling whoever comes by.

A person is told apart by IP address, not by the owner id: the browser makes that id up,
so anyone could get a new one. The address itself is never stored, only a keyed hash of
it, and the key is random and deleted with the day's rows.
"""

import hashlib
import hmac
import ipaddress
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

CHAT_COST = 1
WRITE_COST = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS usage_days (
    day    TEXT PRIMARY KEY,
    secret BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS usage (
    day    TEXT NOT NULL REFERENCES usage_days(day) ON DELETE CASCADE,
    person TEXT NOT NULL,  -- keyed hash of the IP address
    used   INTEGER NOT NULL,
    PRIMARY KEY (day, person)
);
"""


class PersonLimitReached(Exception):
    """This visitor has no credits left today."""


class SiteLimitReached(Exception):
    """The whole demo has no credits left today."""


class UsageLimiter:
    """A limit of 0 means unlimited; with both at 0 nothing is recorded at all."""

    def __init__(self, path: str, per_person: int = 0, per_site: int = 0):
        self.path, self.per_person, self.per_site = path, per_person, per_site
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript(SCHEMA)

    @property
    def enabled(self) -> bool:
        return self.per_person > 0 or self.per_site > 0

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, isolation_level=None)  # we BEGIN ourselves
        db.execute("PRAGMA foreign_keys = ON")
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def _today(self, address: str) -> Iterator[tuple[sqlite3.Connection, str, str]]:
        """A write transaction, with today's date and this person's hash.

        BEGIN IMMEDIATE takes the write lock first, so checking the count and adding
        to it can't interleave with another request.
        """
        day = _utc_day()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute("DELETE FROM usage_days WHERE day < ?", (day,))
                db.execute(
                    "INSERT OR IGNORE INTO usage_days (day, secret) VALUES (?, ?)",
                    (day, secrets.token_bytes(32)),
                )
                [key] = db.execute("SELECT secret FROM usage_days WHERE day = ?", (day,)).fetchone()
                yield db, day, hmac.new(key, _network(address).encode(), hashlib.sha256).hexdigest()
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")

    def spend(self, address: str, cost: int) -> None:
        """Take credits before calling the AI, or raise if not enough are left."""
        if not self.enabled:
            return
        with self._today(address) as (db, day, person):
            mine, everyone = _counts(db, day, person)
            if self.per_person and mine + cost > self.per_person:
                raise PersonLimitReached()
            if self.per_site and everyone + cost > self.per_site:
                raise SiteLimitReached()
            db.execute(
                "INSERT INTO usage (day, person, used) VALUES (?, ?, ?) "
                "ON CONFLICT(day, person) DO UPDATE SET used = used + excluded.used",
                (day, person, cost),
            )

    def refund(self, address: str, cost: int) -> None:
        """Give credits back when the AI call failed through no fault of the visitor."""
        if not self.enabled:
            return
        with self._today(address) as (db, day, person):
            db.execute(
                "UPDATE usage SET used = MAX(0, used - ?) WHERE day = ? AND person = ?",
                (cost, day, person),
            )

    def remaining(self, address: str) -> int | None:
        """Credits this person can still use today; None = unlimited."""
        if not self.enabled:
            return None
        with self._today(address) as (db, day, person):
            mine, everyone = _counts(db, day, person)
        left = []
        if self.per_person:
            left.append(self.per_person - mine)
        if self.per_site:
            left.append(self.per_site - everyone)
        return max(0, min(left))

    def purge(self) -> None:
        """Delete the counts of earlier days."""
        with self._db() as db:
            db.execute("DELETE FROM usage_days WHERE day < ?", (_utc_day(),))


def _utc_day() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _counts(db: sqlite3.Connection, day: str, person: str) -> tuple[int, int]:
    return db.execute(
        "SELECT COALESCE(SUM(used) FILTER (WHERE person = ?), 0), COALESCE(SUM(used), 0) "
        "FROM usage WHERE day = ?",
        (person, day),
    ).fetchone()


def _network(address: str) -> str:
    """One IPv6 user usually holds a whole /64, so count that block as one person."""
    try:
        ip = ipaddress.ip_address(address.strip())
    except ValueError:
        return address
    if ip.version == 6:
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network((ip, 64), strict=False))
    return str(ip)
