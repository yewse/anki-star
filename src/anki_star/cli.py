from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

import typer
import uvicorn

from .api import create_app
from .config import AppConfig
from .export import export_apkg
from .llm import DeepSeekGateway, OfflineGateway
from .parser import DocumentParser
from .pipeline import GenerationPipeline
from .recheck import recheck_run

app = typer.Typer(no_args_is_help=True, help="Grounded knowledge atomization and Anki export.")


@app.command()
def parse(source: Annotated[Path, typer.Argument(exists=True, readable=True)]) -> None:
    """Parse a document and report its traceable text spans."""
    document = DocumentParser().parse(source)
    typer.echo(f"{document.title}: {len(document.spans)} spans | sha256:{document.sha256}")
    for span in document.spans[:10]:
        typer.echo(f"{span.span_id} [{span.kind}] {span.text[:70]}")


@app.command()
def run(
    source: Annotated[Path, typer.Argument(exists=True, readable=True)],
    config_path: Annotated[Path | None, typer.Option("--config")] = None,
    provider: Annotated[str, typer.Option(help="deepseek or offline")] = "offline",
    export: Annotated[bool, typer.Option("--export/--no-export")] = False,
) -> None:
    """Generate a reviewable run; use --provider deepseek for production model calls."""
    config = AppConfig.from_yaml(config_path)
    gateway = DeepSeekGateway(config) if provider == "deepseek" else OfflineGateway()
    result = asyncio.run(GenerationPipeline(config, gateway).run(source))
    typer.echo(
        f"{result.audit.run_id}: {result.audit.cards_generated} cards | "
        f"tiers={result.audit.tiers} | coverage={result.audit.coverage.coverage_rate:.2%}"
    )
    typer.echo(f"Artifacts: {result.run_dir}")
    if export:
        target = result.run_dir / f"{source.stem}.apkg"
        count = export_apkg(result.run_dir, target, config.output.deck_name)
        typer.echo(f"Exported {count} approved cards: {target}")


@app.command("export")
def export_command(
    run_dir: Annotated[Path, typer.Argument(exists=True, file_okay=False)],
    output: Annotated[Path | None, typer.Option("--output")] = None,
    deck_name: Annotated[str, typer.Option("--deck-name")] = "Knowledge Atoms",
) -> None:
    """Export Tier A and human-accepted cards from one run to an Anki package."""
    target = output or run_dir / "deck.apkg"
    count = export_apkg(run_dir, target, deck_name)
    typer.echo(f"Exported {count} approved cards to {target}")


@app.command()
def serve(
    runs_dir: Annotated[Path, typer.Option("--runs-dir")] = Path("./runs"),
    host: Annotated[str, typer.Option()] = "127.0.0.1",
    port: Annotated[int, typer.Option()] = 8765,
) -> None:
    """Launch the human-review console."""
    uvicorn.run(create_app(runs_dir.resolve()), host=host, port=port)


@app.command()
def gui(
    config_path: Annotated[Path | None, typer.Option("--config")] = None,
) -> None:
    """Launch one desktop window for generation, review, and Anki export."""
    from .gui import launch

    launch(config_path)


@app.command()
def recheck(
    run_dir: Annotated[Path, typer.Argument(exists=True, file_okay=False)],
    config_path: Annotated[Path | None, typer.Option("--config")] = None,
) -> None:
    """Reapply local quality gates to saved cards without model calls."""
    config = AppConfig.from_yaml(config_path)
    result = recheck_run(run_dir, config)
    typer.echo(
        f"{result.audit.run_id}: {result.audit.cards_generated} cards | "
        f"tiers={result.audit.tiers} | coverage={result.audit.coverage.coverage_rate:.2%}"
    )
    typer.echo(f"Artifacts: {result.run_dir}")
