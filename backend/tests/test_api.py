"""HTTP surface: auth, tenancy, rate limits, problem+json, SSE."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from verigraph.api.app import create_app

from .conftest import offline_settings


def _client(tmp_path: Path, **kw: object) -> TestClient:
    return TestClient(create_app(offline_settings(tmp_path, **kw)))


def test_health_status_and_graph(tmp_path: Path) -> None:
    with _client(tmp_path) as c:
        assert c.get("/healthz").json() == {"status": "ok"}
        assert c.get("/readyz").json()["status"] == "ready"
        st = c.get("/v1/status").json()
        assert st["machine"]["verifier"] == "lexical-nli-v1" and st["corpus"]["documents"] == 13
        g = c.get("/v1/graph?limit=50").json()
        assert len(g["nodes"]) == 50 and g["edges"]
        assert c.get("/v1/graph/entity/raft").json()["entity"]["name"] == "Raft"
        assert c.get("/v1/graph/entity/nope").status_code == 404


def test_query_and_stream(tmp_path: Path) -> None:
    with _client(tmp_path) as c:
        r = c.post("/v1/query", json={"question": "Which replication protocol does ZooKeeper use?"})
        assert r.status_code == 200 and r.json()["status"] == "proven" and r.headers["x-request-id"]
        with c.stream(
            "POST", "/v1/query/stream", json={"question": "Who designed Raft?", "use_cache": False}
        ) as s:
            body = "".join(s.iter_text())
        events = [line[7:] for line in body.splitlines() if line.startswith("event: ")]
        assert events[0] == "run" and events[-1] == "final"
        final = [line[6:] for line in body.splitlines() if line.startswith("data: ")][-1]
        assert json.loads(final)["answer"]["status"] in ("proven", "partial")


def test_validation_errors_are_problem_json(tmp_path: Path) -> None:
    with _client(tmp_path) as c:
        r = c.post("/v1/query", json={"question": "x" * 700})
        assert r.status_code == 400
        assert r.headers["content-type"].startswith("application/problem+json")
        assert r.json()["code"] == "guardrail_blocked"


def test_ingest_requires_a_key_and_is_tenant_scoped(tmp_path: Path) -> None:
    with _client(tmp_path) as c:
        doc = {
            "title": "Acme runbook",
            "text": "# Acme\n\n**Acme Queue** uses **Raft** for its metadata.",
        }
        assert c.post("/v1/ingest", json=doc).status_code == 401
        assert c.post("/v1/ingest", json=doc, headers={"x-api-key": "wrong"}).status_code == 401
        r = c.post("/v1/ingest", json=doc, headers={"x-api-key": "test-key"})
        assert r.status_code == 200 and r.json()["chunks"] == 1
        acme = c.get("/v1/corpus", headers={"x-api-key": "test-key"}).json()
        public = c.get("/v1/corpus").json()
        assert acme["stats"]["documents"] == 1 and public["stats"]["documents"] == 13
        up = c.post(
            "/v1/ingest",
            files={"file": ("notes.md", b"# Notes\n\n**Borg** inspired **Kubernetes**.")},
            headers={"x-api-key": "test-key"},
        )
        assert up.status_code == 200 and up.json()["title"] == "Notes"


def test_rate_limit_returns_429_with_retry_after(tmp_path: Path) -> None:
    with _client(tmp_path, rate_limit_per_minute=2, rate_limit_burst=2) as c:
        codes = [
            c.post("/v1/query", json={"question": "Who designed Raft?"}).status_code
            for _ in range(3)
        ]
        assert codes[-1] == 429
        r = c.post("/v1/query", json={"question": "Who designed Raft?"})
        assert r.headers.get("retry-after") and r.json()["code"] == "rate_limited"


def test_cors_allows_any_local_origin_but_not_others(tmp_path: Path) -> None:
    # `next dev` falls back to 3001 when 3000 is busy, and people open 127.0.0.1 as often as
    # localhost: both must reach a local API, or the console waits forever.
    with _client(tmp_path) as c:
        for origin in ("http://localhost:3000", "http://localhost:3001", "http://127.0.0.1:3000"):
            r = c.get("/readyz", headers={"Origin": origin})
            assert r.headers.get("access-control-allow-origin") == origin, origin
        r = c.get("/readyz", headers={"Origin": "https://evil.example"})
        assert "access-control-allow-origin" not in r.headers
