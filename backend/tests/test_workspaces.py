"""Private workspaces: anonymous uploads into a sandbox only the holder of the id can reach."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from verigraph.api.app import create_app

from .conftest import offline_settings

ORBIT = """# Orbitline billing service

Orbitline is the billing service of the Halcyon platform. Orbitline stores invoices in
Postgres and publishes payment events to NATS. Orbitline was designed by Mira Castellanos
in 2023. Orbitline retries failed card payments three times before it marks an invoice overdue.
"""


def _client(tmp_path: Path, **kw: object) -> TestClient:
    return TestClient(create_app(offline_settings(tmp_path, **kw)))


def _open(c: TestClient) -> dict[str, str]:
    r = c.post("/v1/workspaces")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["workspace_id"].startswith("ws_") and body["include_demo"] is True
    assert body["documents"] == [] and body["corpus"]["documents"] == 13
    return {"X-Workspace": body["workspace_id"]}


def test_upload_ask_and_isolation(tmp_path: Path) -> None:
    with _client(tmp_path) as c:
        ws = _open(c)
        up = c.post(
            "/v1/ingest", headers=ws, files={"file": ("orbitline.md", ORBIT, "text/markdown")}
        )
        assert up.status_code == 200 and up.json()["chunks"] >= 1, up.text

        info = c.get("/v1/workspace", headers=ws).json()
        assert [d["title"] for d in info["documents"]] == ["Orbitline billing service"]
        assert info["documents"][0]["metadata"]["origin"] == "upload"

        mine = c.post(
            "/v1/query",
            headers=ws,
            json={"question": "Where does Orbitline store invoices?", "use_cache": False},
        ).json()
        assert mine["status"] == "proven" and "Postgres" in " ".join(
            x["text"] for x in mine["claims"]
        )
        # the demo corpus is still there
        demo = c.post("/v1/query", headers=ws, json={"question": "Who designed Raft?"}).json()
        assert demo["status"] == "proven"

        # nobody else sees it: not the public tenant, not another workspace
        assert (
            c.post("/v1/query", json={"question": "Where does Orbitline store invoices?"}).json()[
                "status"
            ]
            == "refused"
        )
        other = _open(c)
        assert c.get("/v1/workspace", headers=other).json()["documents"] == []
        assert len(c.get("/v1/corpus").json()["documents"]) == 13


def test_demo_toggle_remove_and_delete(tmp_path: Path) -> None:
    with _client(tmp_path) as c:
        ws = _open(c)
        c.post("/v1/ingest", headers=ws, json={"title": "Orbitline billing service", "text": ORBIT})
        off = c.patch("/v1/workspace", headers=ws, json={"include_demo": False}).json()
        assert off["include_demo"] is False and off["corpus"]["documents"] == 1
        raft = c.post("/v1/query", headers=ws, json={"question": "Who designed Raft?"}).json()
        assert raft["status"] == "refused"  # only my documents now
        on = c.patch("/v1/workspace", headers=ws, json={"include_demo": True}).json()
        assert on["corpus"]["documents"] == 14

        doc_id = on["documents"][0]["id"]
        demo_doc = c.get("/v1/corpus").json()["documents"][0]["id"]
        assert c.delete(f"/v1/documents/{demo_doc}", headers=ws).status_code == 404  # not yours
        assert c.delete(f"/v1/documents/{doc_id}", headers=ws).status_code == 204
        after = c.get("/v1/workspace", headers=ws).json()
        assert (
            after["documents"] == []
            and after["corpus"]["documents"] == 13
            and after["used"]["chars"] == 0
        )

        assert c.delete("/v1/workspace", headers=ws).status_code == 204
        gone = c.get("/v1/workspace", headers=ws)
        assert gone.status_code == 404 and gone.json()["code"] == "workspace_gone"


def test_limits_and_auth(tmp_path: Path) -> None:
    with _client(tmp_path, workspace_max_docs=1, workspace_max_doc_chars=500) as c:
        # anonymous writes without a workspace are still refused
        assert c.post("/v1/ingest", json={"title": "x", "text": "y"}).status_code == 401
        bad = c.get("/v1/workspace", headers={"X-Workspace": "ws_not-a-real-id"})
        assert bad.status_code == 401
        ws = _open(c)
        big = c.post("/v1/ingest", headers=ws, json={"title": "Big", "text": "word " * 200})
        assert big.status_code == 413 and big.json()["code"] == "quota_exceeded"
        assert (
            c.post("/v1/ingest", headers=ws, json={"title": "One", "text": ORBIT}).status_code
            == 200
        )
        # replacing the same title is allowed; a second document is not
        assert (
            c.post(
                "/v1/ingest", headers=ws, json={"title": "One", "text": ORBIT + " More."}
            ).status_code
            == 200
        )
        two = c.post("/v1/ingest", headers=ws, json={"title": "Two", "text": ORBIT})
        assert two.status_code == 413


def test_uploads_are_stored_redacted(tmp_path: Path) -> None:
    with _client(tmp_path) as c:
        ws = _open(c)
        text = ORBIT + "\nContact the owner at mira.castellanos@example.com for access.\n"
        assert (
            c.post("/v1/ingest", headers=ws, json={"title": "Orbit", "text": text}).status_code
            == 200
        )
        stored = list((tmp_path / "index" / "_workspaces").rglob("uploads/*.json"))
        assert stored and "mira.castellanos@example.com" not in stored[0].read_text()


def test_expired_workspaces_are_swept(tmp_path: Path) -> None:
    import json as _json
    import time

    with _client(tmp_path) as c:
        ws = _open(c)
        meta_file = next((tmp_path / "index" / "_workspaces").glob("*/meta.json"))
        meta = _json.loads(meta_file.read_text())
        meta["last_used"] = time.time() - 31 * 24 * 3600
        meta_file.write_text(_json.dumps(meta))
        c.post("/v1/workspaces")  # opening another sweeps expired ones
        assert c.get("/v1/workspace", headers=ws).json()["code"] == "workspace_gone"
