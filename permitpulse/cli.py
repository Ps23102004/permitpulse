"""Command-line interface for PermitPulse."""

from __future__ import annotations

import json

import typer
from rich.console import Console
from rich.panel import Panel
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn, TimeRemainingColumn
from rich.table import Table

from permitpulse import rollups as rollups_mod
from permitpulse.cities import CITIES, DEFAULT_CITY_ID
from permitpulse.server import DEFAULT_PORT
from permitpulse.sources import (
    DEFAULT_LIMIT,
    DEFAULT_WINDOW_DAYS,
    FixtureSource,
    PermitDataError,
    get_source,
    load_snapshot,
    save_snapshot,
    snapshot_path,
)

app = typer.Typer(help="Construction-activity trends over real building permits, city by city.")
console = Console()
error_console = Console(stderr=True)

_CITY_HELP = f"City to operate on ({', '.join(sorted(CITIES))})"


def _require_known_city(city: str) -> None:
    if city not in CITIES:
        _fail(PermitDataError(f"Unknown city '{city}'. Registered cities: {', '.join(sorted(CITIES))}."))


def _fail(exc: Exception) -> None:
    error_console.print(f"[bold red]Error:[/bold red] {exc}")
    raise typer.Exit(1)


def _rollups_table(rows: list[dict]) -> Table:
    table = Table(title="Permits by community area")
    table.add_column("Area", style="bold")
    table.add_column("Permits", justify="right")
    table.add_column("Top permit type", max_width=40)
    for row in rows[:20]:
        table.add_row(
            row["community_area_name"],
            str(row["permit_count"]),
            row["top_permit_type"],
        )
    return table


@app.command()
def fetch(
    city: str = typer.Option(DEFAULT_CITY_ID, "--city", help=_CITY_HELP),
    window: int = typer.Option(DEFAULT_WINDOW_DAYS, "--window", help="Days of permits to cover"),
    limit: int = typer.Option(DEFAULT_LIMIT, "--limit", help="Max permits to pull"),
) -> None:
    """Build a fresh snapshot from the active data source and cache it."""
    _require_known_city(city)
    try:
        source = get_source(city)
    except PermitDataError as exc:
        _fail(exc)
        return
    if source.source_id == FixtureSource.source_id:
        console.print(
            "[yellow]PERMITPULSE_LIVE is not set[/yellow] -- loading the committed sample "
            "fixture instead. It is real permit data, but a fixed snapshot, not a live "
            "query. Set PERMITPULSE_LIVE=1 for the real thing."
        )
    else:
        console.print(f"Fetching up to {limit} permits from {CITIES[city].display_name}'s live Socrata API.")
    try:
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TextColumn("{task.completed}/{task.total}"),
            TimeRemainingColumn(),
            console=console,
        ) as bar:
            task = bar.add_task("Fetching records", total=limit)
            snapshot = source.fetch(
                window_days=window,
                limit=limit,
                progress=lambda done, total: bar.update(task, completed=done, total=total),
            )
    except (PermitDataError, ValueError) as exc:
        _fail(exc)
        return
    path = snapshot_path(city)
    save_snapshot(snapshot, path)
    start, end = snapshot.date_range
    console.print(
        f"Cached [bold]{len(snapshot.records)}[/bold] permit records "
        f"({start} -> {end}, source: {snapshot.source}) to {path}"
    )


@app.command()
def rollups(
    city: str = typer.Option(DEFAULT_CITY_ID, "--city", help=_CITY_HELP),
    json_out: bool = typer.Option(False, "--json", help="Output machine-readable JSON"),
) -> None:
    """Print rollups computed from the cached snapshot."""
    _require_known_city(city)
    city_cfg = CITIES[city]
    if not city_cfg.has_dataset:
        payload = rollups_mod.no_dataset_scope(city_cfg)
        if json_out:
            print(json.dumps(payload, indent=2))
            return
        console.print(Panel(payload["scope"]["note"], title="Scope"))
        return

    try:
        snapshot = load_snapshot(snapshot_path(city))
    except PermitDataError as exc:
        _fail(exc)
        return
    if snapshot is None or not snapshot.records:
        _fail(PermitDataError(f"No permit snapshot cached yet for '{city}'. Run `permitpulse fetch --city {city}` first."))
        return

    payload = rollups_mod.build_rollups(snapshot)
    if json_out:
        print(json.dumps(payload, indent=2))
        return

    console.print(Panel(payload["scope"]["note"] or "No provenance note.", title="Scope"))
    console.print(_rollups_table(payload["by_area"]))
    cost = payload["cost_summary"]
    if cost is None:
        console.print("[dim]Cost data is not available in this city's dataset.[/dim]")
    else:
        console.print(
            f"[dim]Total reported cost: ${cost['total_reported_cost']:,.0f} · "
            f"Median: ${cost['median_reported_cost']:,.0f} "
            f"({cost['permits_with_cost']} permits with a reported cost)[/dim]"
        )


@app.command()
def serve(
    port: int = typer.Option(DEFAULT_PORT, "--port", help="Port to listen on"),
) -> None:
    """Serve the local web app and GET /api/rollups."""
    from permitpulse.server import main as serve_main

    serve_main(port=port)


if __name__ == "__main__":
    app()
