"""Stage 5: daily limits, visitors' own API keys, and purging. Costs nothing to run."""

import anthropic
import httpx
import pytest

from app import config
from app.core import usage
from app.core.usage import PersonLimitReached, SiteLimitReached
from app.main import app, get_writer
from tests.conftest import CONV, OTHER_OWNER, OWNER, FakeStream, read_events
from tests.test_writer import FakeWriter, point

KEY = "sk-ant-api03-visitor_key-0123456789"


def chat(client, **headers):
    return client.post("/api/chat", json={"conversation_id": CONV, "message": "嗨"}, headers=headers)


def remaining(client):
    return client.get("/api/limits").json()["remaining"]


# --- counting -------------------------------------------------------------------


def test_unlimited_by_default_and_records_nothing(limiter):
    for _ in range(50):
        limiter.spend("1.2.3.4", 3)
    assert limiter.remaining("1.2.3.4") is None
    with limiter._db() as db:
        assert db.execute("SELECT COUNT(*) FROM usage").fetchone() == (0,)


def test_person_limit(limiter):
    limiter.per_person = 4
    limiter.spend("1.2.3.4", 3)
    with pytest.raises(PersonLimitReached):
        limiter.spend("1.2.3.4", 3)
    limiter.spend("1.2.3.4", 1)  # a smaller request still fits
    assert limiter.remaining("1.2.3.4") == 0
    assert limiter.remaining("5.6.7.8") == 4


def test_site_limit_covers_everyone(limiter):
    limiter.per_person, limiter.per_site = 5, 6
    limiter.spend("1.1.1.1", 5)
    assert limiter.remaining("2.2.2.2") == 1
    with pytest.raises(SiteLimitReached):
        limiter.spend("2.2.2.2", 2)


def test_ipv6_block_is_one_person(limiter):
    limiter.per_person = 1
    limiter.spend("2001:db8:1:2::1", 1)
    assert limiter.remaining("2001:db8:1:2:ffff::9") == 0
    assert limiter.remaining("2001:db8:1:3::1") == 1


def test_new_day_starts_over_and_deletes_yesterday(limiter, monkeypatch):
    limiter.per_person = 1
    monkeypatch.setattr(usage, "_utc_day", lambda: "2026-12-22")
    limiter.spend("1.2.3.4", 1)
    monkeypatch.setattr(usage, "_utc_day", lambda: "2026-12-23")
    assert limiter.remaining("1.2.3.4") == 1
    with limiter._db() as db:
        assert db.execute("SELECT COUNT(*) FROM usage").fetchone() == (0,)


def test_address_is_not_stored(limiter):
    limiter.per_person = 1
    limiter.spend("203.0.113.77", 1)
    with open(limiter.path, "rb") as f:
        assert b"203.0.113.77" not in f.read()


# --- through the API ------------------------------------------------------------


def test_chat_stops_at_the_limit_even_with_a_new_owner_id(make_client, limiter):
    limiter.per_person = 1
    client, fake = make_client(FakeStream(["好"]))
    assert chat(client).status_code == 200
    client.delete("/api/me")  # deleting your data doesn't reset the count
    r = chat(client, **{"X-Owner-Id": OTHER_OWNER})
    assert r.status_code == 429 and "API key" in r.json()["detail"]
    assert len(fake.sent) == 1


def test_client_address_header(make_client, limiter, monkeypatch):
    limiter.per_person = 1
    client, _ = make_client(FakeStream(["a"]), FakeStream(["b"]))
    # Not configured: the header is ignored, so it can't be used to dodge the limit.
    assert chat(client, **{"Fly-Client-IP": "1.1.1.1"}).status_code == 200
    assert chat(client, **{"Fly-Client-IP": "2.2.2.2"}).status_code == 429
    monkeypatch.setattr(config, "CLIENT_IP_HEADER", "Fly-Client-IP")
    assert chat(client, **{"Fly-Client-IP": "2.2.2.2"}).status_code == 200


def test_own_key_is_used_and_not_counted(make_client, limiter):
    limiter.per_person = 1
    client, fake = make_client(FakeStream(["a"]), FakeStream(["b"]))
    for _ in range(2):
        assert read_events(chat(client, **{"X-Api-Key": KEY}))[-1] == {"type": "done"}
    assert [c.api_key for c in fake.clients] == [KEY, KEY]
    assert remaining(client) == 1
    # Not kept anywhere: the next request without a key uses the server's client again.
    fake.replies.append(FakeStream(["c"]))
    chat(client)
    assert fake.clients[-1] is fake.client


def test_malformed_key_is_refused(make_client):
    client, fake = make_client()
    r = chat(client, **{"X-Api-Key": "hello"})
    assert r.status_code == 400 and "hello" not in r.text
    assert fake.sent == []


class RejectedStream(FakeStream):
    async def __aenter__(self):
        request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
        raise anthropic.AuthenticationError("bad key", response=httpx.Response(401, request=request), body=None)


def test_failed_call_is_refunded(make_client, limiter):
    limiter.per_person = 2
    client, _ = make_client(RejectedStream(), RejectedStream())
    assert "伺服器" in read_events(chat(client))[-1]["message"]
    assert remaining(client) == 2
    assert "你填的" in read_events(chat(client, **{"X-Api-Key": KEY}))[-1]["message"]


def test_writing_costs_more(make_client, limiter, store):
    limiter.per_person = 4
    client, _ = make_client()
    store.touch(OWNER)
    exp = store.add_experience(OWNER, "訂單匯入")["id"]
    writer = FakeWriter(store, {"points": [point([1])]})
    app.dependency_overrides[get_writer] = lambda: writer
    url = f"/api/experiences/{exp}/drafts"
    assert client.post(url).status_code == 409  # no notes yet: nothing is charged
    assert remaining(client) == 4
    store.add_note(OWNER, exp, kind="成果", content="x", quote="", status="確認")
    assert client.post(url).status_code == 200
    assert client.post(url).status_code == 429
    assert remaining(client) == 1


def test_oversized_request_is_refused(make_client):
    client, _ = make_client()
    r = client.post("/api/reset", json={"conversation_id": "x" * 100_000})
    assert r.status_code == 413


def test_security_headers(make_client):
    client, _ = make_client()
    assert "default-src 'self'" in client.get("/api/health").headers["content-security-policy"]


def test_purge_deletes_only_idle_owners(store):
    store.touch(OWNER)
    store.add_experience(OWNER, "舊的")
    with store._db() as db:
        db.execute("UPDATE owners SET last_seen = last_seen - 1000")
    store.touch(OTHER_OWNER)
    store.add_experience(OTHER_OWNER, "新的")
    store.purge_idle(500)
    assert store.list_experiences(OWNER) == []
    assert len(store.list_experiences(OTHER_OWNER)) == 1
