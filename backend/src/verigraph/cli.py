"""``verigraph`` command line: serve, ingest, ask, eval."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import typer

from verigraph.config import get_settings
from verigraph.domain.models import Mode, QueryRequest
from verigraph.ingestion.loaders import load_path
from verigraph.logging import configure_logging
from verigraph.platform import build_platform

app = typer.Typer(add_completion=False, help="VeriGraph: verified agentic Graph-RAG")


@app.command()
def serve(host: str = "0.0.0.0", port: int = 8000, reload: bool = False) -> None:
    """Run the API server."""
    import uvicorn

    uvicorn.run(
        "verigraph.api.app:create_app",
        factory=True,
        host=host,
        port=port,
        reload=reload,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


@app.command()
def ingest(paths: list[Path], tenant: str = "public") -> None:
    """Ingest Markdown, text or PDF files (idempotent)."""

    async def run() -> None:
        s = get_settings()
        s.preload_demo_corpus = False
        p = await build_platform(s)
        for path in paths:
            files = sorted(path.glob("*")) if path.is_dir() else [path]
            for f in files:
                if f.suffix.lower() in {".md", ".txt", ".pdf"}:
                    r = await p.ingest(tenant, load_path(f))
                    typer.echo(
                        f"{'skip' if r.skipped else 'ok  '} {r.title}: {r.chunks} chunks, "
                        f"{r.entities} entities, {r.relations} relations, {len(r.merges)} merges"
                    )
        await p.stop()

    asyncio.run(run())


@app.command()
def ask(
    question: str,
    mode: Mode = Mode.VERIGRAPH,
    chaos: bool = False,
    tenant: str = "public",
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Ask one question and print the verified answer."""

    async def run() -> None:
        p = await build_platform(get_settings())
        a = await p.run(
            QueryRequest(question=question, mode=mode, chaos=chaos, use_cache=False), tenant
        )
        if as_json:
            typer.echo(a.model_dump_json(indent=2))
        else:
            typer.echo(
                f"[{a.headcode}] {a.status.upper()} · {a.latency_ms:.0f} ms · attempts {a.attempts}"
            )
            for c in a.claims:
                mark = {"proven": "✓", "struck": "✗"}.get(c.status.value, "·")
                score = f"{c.entailment:.2f}" if c.entailment is not None else "  — "
                typer.echo(f"  {mark} {score}  {c.text}  {c.citations}")
            if a.refusal_reason:
                typer.echo(f"  {a.refusal_reason}")
        await p.stop()

    asyncio.run(run())


@app.command("eval")
def eval_cmd(
    golden: Path = Path("evals/golden.json"),
    out: Path = Path("evals/reports/latest.json"),
    sla: Path = Path("evals/sla.json"),
    gate: bool = False,
) -> None:
    """Run the golden set through vector_rag, graph_rag and verigraph; optionally enforce the SLA."""
    from verigraph.evals.runner import check_sla, evaluate

    async def run() -> dict[str, object]:
        s = get_settings()
        s.semantic_cache = False
        p = await build_platform(s)
        report = await evaluate(p, golden)
        await p.stop()
        return report

    report = asyncio.run(run())
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2))
    res = report["results"]
    assert isinstance(res, dict)
    cols = [
        "faithfulness",
        "fact_recall",
        "context_recall",
        "refusal_acc",
        "p50_ms",
        "p95_ms",
        "tokens",
    ]
    typer.echo("| system | " + " | ".join(cols) + " |")
    typer.echo("|---" * (len(cols) + 1) + "|")
    for name, r in res.items():
        typer.echo(f"| {name} | " + " | ".join(str(r.get(c, "")) for c in cols) + " |")
    if "chaos_catch" in res.get("verigraph", {}):
        typer.echo(
            f"\nchaos_catch = {res['verigraph']['chaos_catch']} "
            f"({res['verigraph']['chaos_injected']} injected false claims)"
        )
    if gate:
        failures = check_sla(report, json.loads(sla.read_text()))
        if failures:
            typer.echo("\nSLA gate FAILED:\n  " + "\n  ".join(failures), err=True)
            sys.exit(1)
        typer.echo("\nSLA gate passed.")


def main() -> None:
    configure_logging(get_settings().log_level)
    app()


if __name__ == "__main__":
    main()
