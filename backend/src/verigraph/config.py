"""Typed runtime configuration.

Every knob is an environment variable prefixed ``VG_`` (see ``.env.example``). The same image
runs three profiles:

* ``offline`` – no keys, no network: deterministic extractive LLM, hashing embeddings, lexical NLI.
  This is what CI and the unit tests use, and it is a legitimate demo mode, labelled as such.
* ``cloud`` – free-tier hosted inference (Groq → Gemini) with a circuit-breaker fallback chain.
* ``local`` – Ollama on the same machine (``make run-local``), fully offline-capable.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="VG_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # -- runtime -----------------------------------------------------------------------------
    env: Literal["dev", "test", "prod"] = "dev"
    mode: Literal["offline", "cloud", "local"] = "offline"
    log_level: str = "INFO"
    log_json: bool = False
    data_dir: Path = ROOT / "data"
    corpus_dir: Path = ROOT / "data" / "corpus"
    index_dir: Path = ROOT / "data" / "index"
    eval_dir: Path = ROOT / "evals"
    preload_demo_corpus: bool = True

    # -- API / security -----------------------------------------------------------------------
    # comma separated in the environment: VG_CORS_ORIGINS=https://a.app,https://b.app
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )
    # Any port on this machine (localhost, 127.0.0.1, [::1]), so `next dev` on 3001 or a page
    # opened at 127.0.0.1 still reaches a local API. Set VG_CORS_ORIGIN_REGEX= (empty) to turn off.
    cors_origin_regex: str = r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$"
    # "key:tenant" pairs, comma separated. Keys are compared in constant time.
    api_keys: SecretStr = SecretStr("")
    public_tenant: str = "public"
    allow_anonymous_queries: bool = True
    rate_limit_per_minute: int = 30
    rate_limit_burst: int = 10
    max_question_chars: int = 600
    max_upload_bytes: int = 2_000_000

    # -- private workspaces: upload documents from the browser, no API key needed -------------
    # Defaults suit one person running VeriGraph locally; tighten them if you ever expose it.
    workspaces_enabled: bool = True
    workspace_ttl_hours: int = 720  # 30 days idle before a workspace and its documents go
    workspace_max_count: int = 50  # least recently used are deleted beyond this
    workspace_max_docs: int = 25
    workspace_max_doc_chars: int = 300_000  # ~75k tokens: bounds extraction work per upload
    workspace_max_chars: int = 1_500_000
    workspace_uploads_per_hour: int = 120
    history_turns: int = 4  # earlier turns a follow-up may draw on

    # -- LLM providers (OpenAI-compatible endpoints) ------------------------------------------
    groq_api_key: SecretStr = SecretStr("")
    groq_base_url: str = "https://api.groq.com/openai/v1"
    gemini_api_key: SecretStr = SecretStr("")
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    openrouter_api_key: SecretStr = SecretStr("")
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    ollama_base_url: str = "http://localhost:11434/v1"
    ollama_model: str = "qwen3.8:27b"

    # -- task-based model routing ---------------------------------------------------------------
    # One chain per LangGraph stage: comma-separated "provider:model", tried in order, each with
    # its own circuit breaker; the offline model is always appended as the last resort. Model ids
    # may contain ":" (e.g. "deepseek/deepseek-v4-flash:free"), so only the first ":" splits.
    # Empty = the defaults in llm/routing.py for the current mode. Free-tier model lists change
    # often (Groq retired llama-3.3-70b-versatile for free tiers on 2026-08-16): override here.
    route_planner: str = ""
    route_healer: str = ""
    route_rewriter: str = ""
    route_extractor: str = ""
    route_synthesizer: str = ""
    llm_timeout_s: float = 30.0
    llm_max_retries: int = 2
    breaker_failure_threshold: int = 3
    breaker_reset_s: float = 30.0
    temperature: float = 0.0

    # -- retrieval ----------------------------------------------------------------------------
    embedder: Literal["auto", "hashing", "sentence-transformers"] = "auto"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim_hashing: int = 512
    graph_store: Literal["networkx", "neo4j"] = "networkx"
    vector_store: Literal["memory", "qdrant"] = "memory"
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: SecretStr = SecretStr("")
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: SecretStr = SecretStr("")
    chunk_tokens: int = 180
    chunk_overlap_sentences: int = 1
    top_k: int = 6
    graph_hops: int = 2
    rrf_k: int = 60

    # -- verification -------------------------------------------------------------------------
    verifier: Literal["auto", "lexical", "cross-encoder"] = "auto"
    nli_model: str = "cross-encoder/nli-deberta-v3-small"
    entail_threshold: float = 0.85
    contradict_threshold: float = 0.5
    max_heals: int = 2

    # -- cache / persistence ------------------------------------------------------------------
    semantic_cache: bool = True
    cache_similarity: float = 0.97
    cache_ttl_s: int = 3600
    cache_max_entries: int = 512
    checkpointer: Literal["memory", "sqlite"] = "memory"
    checkpoint_path: Path = ROOT / "data" / "checkpoints.sqlite"

    # -- observability / FinOps ---------------------------------------------------------------
    otel_exporter: Literal["none", "console", "otlp"] = "none"
    otel_endpoint: str = "http://localhost:6006/v1/traces"
    service_name: str = "verigraph-api"
    inr_per_usd: float = 88.0

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        if isinstance(v, str):
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    def api_key_map(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for pair in self.api_keys.get_secret_value().split(","):
            if ":" in pair:
                key, tenant = pair.split(":", 1)
                if key.strip():
                    out[key.strip()] = tenant.strip() or self.public_tenant
        return out


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
