"""Shared fixtures. Everything runs offline: hashing embeddings, lexical NLI, extractive model."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from verigraph.config import Settings
from verigraph.platform import Platform

ROOT = Path(__file__).resolve().parents[1]


def offline_settings(tmp: Path, **kw: object) -> Settings:
    base = dict(
        mode="offline",
        embedder="hashing",
        verifier="lexical",
        index_dir=tmp / "index",
        corpus_dir=ROOT / "data" / "corpus",
        eval_dir=ROOT / "evals",
        log_level="WARNING",
        checkpointer="memory",
        api_keys="test-key:acme,ops-key:public",
        rate_limit_per_minute=600,
        rate_limit_burst=100,
    )
    base.update(kw)
    return Settings(**base)  # type: ignore[arg-type]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return offline_settings(tmp_path)


@pytest.fixture(scope="session")
def _shared_tmp(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("shared")


@pytest.fixture
async def platform(_shared_tmp: Path) -> AsyncIterator[Platform]:
    p = Platform(offline_settings(_shared_tmp))
    await p.start()
    yield p
    await p.stop()
