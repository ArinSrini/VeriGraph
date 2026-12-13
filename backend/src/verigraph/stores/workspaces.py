"""Private workspaces: anyone can upload documents without an account, into a sandbox that only
their browser can reach.

* The browser holds a random workspace id (``ws_`` + 128 random bits) and sends it as
  ``X-Workspace``. The id is a bearer secret: it is never logged or stored. The server only keeps
  ``tenant_for(id)``, a hash, so a leaked index folder can't be turned back into access.
* A workspace is an ordinary tenant (its own knowledge base, graph, vectors, cache), seeded with
  a copy of the demo corpus unless the user turns that off, plus up to N uploads.
* Uploads are stored after PII redaction, so a rebuild (toggling the demo corpus, deleting a
  document) never needs the original file again.
* Workspaces expire after ``workspace_ttl_hours`` without use (30 days by default); beyond
  ``workspace_max_count`` the least recently used go first. Everything lives under
  ``index_dir`` on the machine running the API.
"""

from __future__ import annotations

import json
import re
import secrets
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from verigraph.config import Settings
from verigraph.domain.models import DocumentIn, sha256
from verigraph.logging import get_logger

log = get_logger(__name__)

WS_ID = re.compile(r"^ws_[0-9a-f]{32}$")
TENANT_PREFIX = "ws-"


def new_workspace_id() -> str:
    return f"ws_{secrets.token_hex(16)}"


def tenant_for(ws_id: str) -> str:
    return TENANT_PREFIX + sha256(ws_id)[:20]


def is_workspace(tenant: str) -> bool:
    return tenant.startswith(TENANT_PREFIX)


@dataclass
class WorkspaceMeta:
    created_at: float
    last_used: float
    include_demo: bool = True
    uploads: list[str] = field(default_factory=list)  # doc ids, in upload order
    chars: int = 0  # total characters of stored uploads


class WorkspaceStore:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.root = settings.index_dir / "_workspaces"

    # -- paths ----------------------------------------------------------------------------------
    def _dir(self, tenant: str) -> Path:
        return self.root / tenant

    def exists(self, tenant: str) -> bool:
        return (self._dir(tenant) / "meta.json").exists()

    # -- metadata -------------------------------------------------------------------------------
    def read(self, tenant: str) -> WorkspaceMeta:
        raw = json.loads((self._dir(tenant) / "meta.json").read_text())
        return WorkspaceMeta(**raw)

    def write(self, tenant: str, meta: WorkspaceMeta) -> None:
        d = self._dir(tenant)
        (d / "uploads").mkdir(parents=True, exist_ok=True)
        tmp = d / "meta.json.tmp"
        tmp.write_text(json.dumps(asdict(meta)))
        tmp.replace(d / "meta.json")

    def create(self, tenant: str) -> WorkspaceMeta:
        now = time.time()
        meta = WorkspaceMeta(created_at=now, last_used=now)
        self.write(tenant, meta)
        return meta

    def touch(self, tenant: str) -> None:
        """Record use, at most once a minute (a query shouldn't write to disk every time)."""
        try:
            meta = self.read(tenant)
        except (OSError, ValueError):
            return
        now = time.time()
        if now - meta.last_used > 60:
            meta.last_used = now
            self.write(tenant, meta)

    def expires_at(self, meta: WorkspaceMeta) -> float:
        return meta.last_used + self.settings.workspace_ttl_hours * 3600

    # -- uploads (stored redacted) ----------------------------------------------------------------
    def save_upload(self, tenant: str, doc_id: str, doc: DocumentIn) -> None:
        (self._dir(tenant) / "uploads" / f"{doc_id}.json").write_text(doc.model_dump_json())

    def load_uploads(self, tenant: str, meta: WorkspaceMeta) -> list[DocumentIn]:
        out = []
        for doc_id in meta.uploads:
            p = self._dir(tenant) / "uploads" / f"{doc_id}.json"
            if p.exists():
                out.append(DocumentIn.model_validate_json(p.read_text()))
        return out

    def upload_chars(self, tenant: str, doc_id: str) -> int:
        p = self._dir(tenant) / "uploads" / f"{doc_id}.json"
        return len(DocumentIn.model_validate_json(p.read_text()).text) if p.exists() else 0

    def drop_upload(self, tenant: str, doc_id: str) -> int:
        p = self._dir(tenant) / "uploads" / f"{doc_id}.json"
        chars = 0
        if p.exists():
            chars = len(DocumentIn.model_validate_json(p.read_text()).text)
            p.unlink()
        return chars

    # -- lifecycle ------------------------------------------------------------------------------
    def delete(self, tenant: str) -> None:
        shutil.rmtree(self._dir(tenant), ignore_errors=True)
        shutil.rmtree(self.settings.index_dir / tenant, ignore_errors=True)

    def sweep(self, keep: int | None = None) -> list[str]:
        """Delete expired workspaces, then the least recently used beyond the cap (leaving room
        for ``keep`` more). Returns the tenants deleted."""
        if not self.root.exists():
            return []
        now = time.time()
        live: list[tuple[float, str]] = []
        gone: list[str] = []
        for d in self.root.iterdir():
            if not d.is_dir():
                continue
            try:
                meta = self.read(d.name)
            except (OSError, ValueError, TypeError):
                gone.append(d.name)
                continue
            if now > self.expires_at(meta):
                gone.append(d.name)
            else:
                live.append((meta.last_used, d.name))
        cap = self.settings.workspace_max_count - (keep or 0)
        live.sort()
        while len(live) > max(cap, 0):
            gone.append(live.pop(0)[1])
        for t in gone:
            self.delete(t)
        if gone:
            log.info("workspaces.swept", deleted=len(gone), live=len(live))
        return gone
