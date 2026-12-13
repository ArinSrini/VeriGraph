"""FastAPI application factory.

Routes (all JSON unless noted; errors are RFC 9457 ``application/problem+json``):

    GET  /healthz                 liveness
    GET  /readyz                  readiness (knowledge base loaded, providers configured)
    GET  /v1/status               machine description, provider breakers, corpus stats, cache stats
    POST /v1/query                run a question to completion → Answer
    POST /v1/query/stream         same, as Server-Sent Events (one typed event per pipeline step)
    GET  /v1/graph                the tenant's knowledge graph (top-N nodes by degree)
    GET  /v1/graph/entity/{id}    one entity with its chunks
    GET  /v1/corpus               documents, chunk counts and entity-resolution merges
    POST /v1/ingest               add a document (JSON or multipart file); an API key or a workspace
    DELETE /v1/documents/{id}     remove a document (a workspace may remove only its own uploads)
    POST /v1/workspaces           open a private workspace → its id (send it back as X-Workspace)
    GET  /v1/workspace            the workspace's uploads, limits and expiry
    PATCH /v1/workspace           {"include_demo": bool}: answer from the demo corpus too, or not
    DELETE /v1/workspace          delete the workspace and everything in it
    GET  /v1/evals/latest         the latest evaluation report (written by CI)
    GET  /metrics                 Prometheus exposition
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse
from structlog.contextvars import bind_contextvars, clear_contextvars

from verigraph import __version__
from verigraph.api.security import Gatekeeper
from verigraph.config import Settings, get_settings
from verigraph.domain.models import Answer, DocumentIn, IngestReport, QueryRequest
from verigraph.errors import NotFound, ValidationFailed, VeriGraphError
from verigraph.ingestion.loaders import load_bytes
from verigraph.logging import configure_logging, get_logger
from verigraph.platform import Platform, build_platform
from verigraph.telemetry.tracing import configure_tracing

log = get_logger(__name__)


class WorkspaceSettings(BaseModel):
    include_demo: bool


def problem(
    status: int, code: str, title: str, detail: dict[str, Any] | None = None, request_id: str = ""
) -> JSONResponse:
    body = {
        "type": f"https://verigraph.dev/problems/{code}",
        "title": title,
        "status": status,
        "code": code,
        "request_id": request_id,
        **(detail or {}),
    }
    headers = {}
    if status == 429 and detail and "retry_after_s" in detail:
        headers["Retry-After"] = str(int(float(str(detail["retry_after_s"]))) + 1)
    return JSONResponse(
        body, status_code=status, media_type="application/problem+json", headers=headers
    )


def create_app(settings: Settings | None = None, platform: Platform | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)
    configure_tracing(settings)
    gate = Gatekeeper(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.platform = platform or await build_platform(settings)
        if platform is not None and settings.preload_demo_corpus:
            await platform.ensure_demo_corpus()
        app.state.ready = True
        log.info("api.ready", **app.state.platform.machine())
        yield
        await app.state.platform.stop()

    app = FastAPI(
        title="VeriGraph API",
        version=__version__,
        lifespan=lifespan,
        description="Self-healing, NLI-verified agentic Graph-RAG.",
    )
    app.state.ready = False
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_origin_regex=settings.cors_origin_regex or None,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["content-type", "x-api-key", "authorization", "x-request-id", "x-workspace"],
        expose_headers=["x-request-id", "retry-after"],
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next: Any) -> Response:
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        clear_contextvars()
        bind_contextvars(request_id=rid, path=request.url.path)
        request.state.request_id = rid
        t = time.perf_counter()
        response: Response = await call_next(request)
        response.headers["x-request-id"] = rid
        response.headers["x-content-type-options"] = "nosniff"
        response.headers["referrer-policy"] = "no-referrer"
        response.headers["x-frame-options"] = "DENY"
        if request.url.path not in ("/healthz", "/metrics"):
            log.info(
                "http.request",
                method=request.method,
                status=response.status_code,
                ms=round((time.perf_counter() - t) * 1000, 1),
            )
        return response

    @app.exception_handler(VeriGraphError)
    async def domain_error(request: Request, exc: VeriGraphError) -> JSONResponse:
        return problem(
            exc.status, exc.code, exc.message, exc.detail, getattr(request.state, "request_id", "")
        )

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception) -> JSONResponse:
        log.exception("http.unhandled", error=str(exc))
        return problem(
            500,
            "internal_error",
            "Something went wrong on our side.",
            None,
            getattr(request.state, "request_id", ""),
        )

    def P(request: Request) -> Platform:
        return request.app.state.platform

    # ---------------------------------------------------------------------------------- health
    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False)
    async def readyz(request: Request) -> Response:
        if not request.app.state.ready:
            return problem(503, "starting", "The knowledge base is still loading.")
        kb = P(request).kb(settings.public_tenant)
        return JSONResponse({"status": "ready", "documents": len(kb.documents)})

    @app.get("/v1/status")
    async def status(request: Request) -> dict[str, Any]:
        p = gate.authenticate(request)
        plat = P(request)
        return {
            "version": __version__,
            "uptime_s": round(time.time() - plat.started_at, 1),
            "machine": plat.machine(),
            "providers": plat.router.status(),
            "corpus": await plat.kb(p.tenant).stats(),
            "cache": plat.cache.stats(),
            "thresholds": {
                "entail": settings.entail_threshold,
                "contradict": settings.contradict_threshold,
                "max_heals": settings.max_heals,
            },
        }

    # ---------------------------------------------------------------------------------- query
    @app.post("/v1/query", response_model=Answer)
    async def query(body: QueryRequest, request: Request) -> Answer:
        p = gate.authenticate(request)
        gate.throttle(p)
        return await P(request).run(body, p.tenant)

    @app.post("/v1/query/stream")
    async def query_stream(body: QueryRequest, request: Request) -> EventSourceResponse:
        p = gate.authenticate(request)
        gate.throttle(p)
        plat = P(request)

        async def events() -> AsyncIterator[dict[str, str]]:
            try:
                async for ev in plat.stream(body, p.tenant):
                    if await request.is_disconnected():
                        log.info("sse.client_gone")
                        return
                    yield {"event": ev["type"], "data": json.dumps(ev, default=str)}
            except VeriGraphError as e:
                yield {
                    "event": "error",
                    "data": json.dumps({"type": "error", "code": e.code, "message": e.message}),
                }
            except Exception as e:  # never leave the stream hanging
                log.exception("sse.failed", error=str(e))
                yield {
                    "event": "error",
                    "data": json.dumps(
                        {
                            "type": "error",
                            "code": "internal_error",
                            "message": "The run failed. Try again.",
                        }
                    ),
                }

        return EventSourceResponse(
            events(), ping=10, headers={"cache-control": "no-store", "x-accel-buffering": "no"}
        )

    # ---------------------------------------------------------------------------------- graph
    @app.get("/v1/graph")
    async def graph(request: Request, limit: int = 300) -> dict[str, Any]:
        p = gate.authenticate(request)
        kb = await P(request).ready_kb(p.tenant)
        return await kb.graph.export(min(max(limit, 10), 1000))

    @app.get("/v1/graph/entity/{entity_id}")
    async def entity(entity_id: str, request: Request) -> dict[str, Any]:
        p = gate.authenticate(request)
        kb = await P(request).ready_kb(p.tenant)
        e = await kb.graph.get(entity_id)
        if e is None:
            raise NotFound(f"no entity {entity_id!r}")
        chunks = [kb.chunks[c].model_dump() for c in e.chunk_ids if c in kb.chunks][:12]
        return {"entity": e.model_dump(), "chunks": chunks}

    # ---------------------------------------------------------------------------------- corpus
    @app.get("/v1/corpus")
    async def corpus(request: Request) -> dict[str, Any]:
        p = gate.authenticate(request)
        kb = await P(request).ready_kb(p.tenant)
        return {
            "stats": await kb.stats(),
            "documents": sorted(
                (d.model_dump(mode="json") for d in kb.documents.values()),
                key=lambda d: d["source"],
            ),
            "merges": [m.model_dump() for m in kb.merges],
        }

    @app.post("/v1/ingest", response_model=IngestReport)
    async def ingest(
        request: Request, file: UploadFile | None = File(default=None)
    ) -> IngestReport:
        p = gate.authenticate(request, write=True)
        gate.throttle_upload(p)
        if file is not None:
            data = await file.read(settings.max_upload_bytes + 1)
            if len(data) > settings.max_upload_bytes:
                raise ValidationFailed(
                    f"files are limited to {settings.max_upload_bytes // 1000} kB"
                )
            doc = load_bytes(file.filename or "upload.md", data)
        else:
            try:
                doc = DocumentIn.model_validate(await request.json())
            except Exception as e:
                raise ValidationFailed("send a JSON DocumentIn or a multipart 'file'") from e
        return await P(request).ingest(p.tenant, doc)

    @app.delete("/v1/documents/{doc_id}", status_code=204)
    async def remove_document(doc_id: str, request: Request) -> Response:
        p = gate.authenticate(request, write=True)
        gate.throttle(p)
        await P(request).remove_document(p.tenant, doc_id)
        return Response(status_code=204)

    # ---------------------------------------------------------------------------------- workspaces
    @app.post("/v1/workspaces", status_code=201)
    async def create_workspace(request: Request) -> dict[str, Any]:
        if not settings.workspaces_enabled:
            raise NotFound("private workspaces are turned off on this deployment")
        host = request.client.host if request.client else "unknown"
        gate.throttle(gate.authenticate_anonymous(host), cost=3)
        ws_id, info = await P(request).create_workspace()
        return {"workspace_id": ws_id, **info}

    @app.get("/v1/workspace")
    async def get_workspace(request: Request) -> dict[str, Any]:
        p = gate.authenticate(request)
        gate.require_workspace(p)
        return await P(request).workspace_info(p.tenant)

    @app.patch("/v1/workspace")
    async def patch_workspace(body: WorkspaceSettings, request: Request) -> dict[str, Any]:
        p = gate.authenticate(request, write=True)
        gate.require_workspace(p)
        gate.throttle(p, cost=2)
        return await P(request).set_include_demo(p.tenant, body.include_demo)

    @app.delete("/v1/workspace", status_code=204)
    async def delete_workspace(request: Request) -> Response:
        p = gate.authenticate(request, write=True)
        gate.require_workspace(p)
        await P(request).delete_workspace(p.tenant)
        return Response(status_code=204)

    # ---------------------------------------------------------------------------------- evals
    @app.get("/v1/evals/latest")
    async def evals_latest() -> Response:
        path = settings.eval_dir / "reports" / "latest.json"
        if not path.exists():
            raise NotFound("no evaluation report yet; run `make eval`")
        return Response(path.read_text(), media_type="application/json")

    @app.get("/metrics", include_in_schema=False)
    async def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app
