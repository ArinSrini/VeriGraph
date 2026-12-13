"""Authentication, tenancy and rate limiting.

* API keys map to tenants (``VG_API_KEYS="key1:acme,key2:globex"``), compared in constant time.
* Anonymous callers get the public demo tenant, read-only, with a tighter rate limit.
* Anonymous callers holding a private workspace id (``X-Workspace``) get that workspace's
  tenant, and may upload into it, under a separate hourly upload budget per client address.
* Other writes need a key.
* Rate limiting is a per-principal token bucket. It's in-process, which is right for a single
  free-tier replica; the interface is the seam for a Redis-backed limiter when scaled out.
"""

from __future__ import annotations

import hmac
import time
from dataclasses import dataclass

from fastapi import Request

from verigraph.config import Settings
from verigraph.errors import Forbidden, RateLimited, Unauthorized, WorkspaceGone
from verigraph.stores.workspaces import WS_ID, WorkspaceStore, tenant_for


@dataclass(frozen=True)
class Principal:
    tenant: str
    key_id: str  # a short, non-secret fingerprint for logs and rate limits
    anonymous: bool
    workspace: bool = False


class TokenBucket:
    def __init__(self, rate_per_minute: float, burst: int) -> None:
        self.rate = rate_per_minute / 60.0
        self.burst = float(burst)
        self._state: dict[str, tuple[float, float]] = {}

    def take(self, key: str, cost: float = 1.0) -> float:
        """Consume ``cost`` tokens; return seconds to wait (0 when allowed)."""
        now = time.monotonic()
        tokens, last = self._state.get(key, (self.burst, now))
        tokens = min(self.burst, tokens + (now - last) * self.rate)
        if tokens >= cost:
            self._state[key] = (tokens - cost, now)
            return 0.0
        self._state[key] = (tokens, now)
        return (cost - tokens) / self.rate


class Gatekeeper:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.keys = settings.api_key_map()
        self.bucket = TokenBucket(settings.rate_limit_per_minute, settings.rate_limit_burst)
        self.anon_bucket = TokenBucket(
            max(1, settings.rate_limit_per_minute // 2), max(1, settings.rate_limit_burst // 2)
        )
        # uploads are the expensive call: a separate, slower budget per client address
        self.upload_bucket = TokenBucket(
            settings.workspace_uploads_per_hour / 60, max(10, settings.workspace_max_docs)
        )
        self.workspaces = WorkspaceStore(settings)

    def authenticate(self, request: Request, *, write: bool = False) -> Principal:
        raw = request.headers.get("x-api-key") or ""
        auth = request.headers.get("authorization", "")
        if not raw and auth.lower().startswith("bearer "):
            raw = auth[7:].strip()
        if raw:
            for key, tenant in self.keys.items():
                if hmac.compare_digest(key.encode(), raw.encode()):
                    return Principal(
                        tenant=tenant,
                        key_id=f"k_{hmac.new(b'vg', key.encode(), 'sha256').hexdigest()[:8]}",
                        anonymous=False,
                    )
            raise Unauthorized("invalid API key")
        host = request.client.host if request.client else "unknown"
        ws = request.headers.get("x-workspace", "").strip()
        if ws:
            if not self.settings.workspaces_enabled:
                raise Forbidden("private workspaces are turned off on this deployment")
            if not WS_ID.match(ws):
                raise Unauthorized("malformed workspace id")
            tenant = tenant_for(ws)
            if not self.workspaces.exists(tenant):
                raise WorkspaceGone(
                    "this workspace has expired or the server restarted without it; "
                    "start a new one and upload again"
                )
            return Principal(tenant=tenant, key_id=f"anon:{host}", anonymous=True, workspace=True)
        if write:
            raise Unauthorized("writes need an API key (X-API-Key) or a private workspace")
        if not self.settings.allow_anonymous_queries:
            raise Unauthorized("this deployment requires an API key")
        return Principal(tenant=self.settings.public_tenant, key_id=f"anon:{host}", anonymous=True)

    def throttle(self, p: Principal, cost: float = 1.0) -> None:
        bucket = self.anon_bucket if p.anonymous else self.bucket
        wait = bucket.take(p.key_id, cost)
        if wait > 0:
            raise RateLimited(
                f"rate limit reached; retry in {wait:.1f} s",
                detail={"retry_after_s": round(wait, 1)},
            )

    def authenticate_anonymous(self, host: str) -> Principal:
        return Principal(tenant=self.settings.public_tenant, key_id=f"anon:{host}", anonymous=True)

    def throttle_upload(self, p: Principal) -> None:
        if not p.anonymous:
            return self.throttle(p, cost=3)
        wait = self.upload_bucket.take(p.key_id)
        if wait > 0:
            raise RateLimited(
                f"upload limit reached; retry in {wait / 60:.0f} min",
                detail={"retry_after_s": round(wait, 1)},
            )
        return None

    def require_workspace(self, p: Principal) -> None:
        if not p.workspace:
            raise Unauthorized("send your workspace id as X-Workspace")

    def require_tenant(self, p: Principal, tenant: str) -> None:
        if tenant != p.tenant:
            raise Forbidden("this key cannot access that tenant")
