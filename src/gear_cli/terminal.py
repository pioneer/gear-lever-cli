"""Terminal rendering and explicit confirmation."""

import json
import sys
from dataclasses import asdict

import typer
from rich.console import Console
from rich.filesize import decimal
from rich.table import Table

from .errors import InputError
from .models import Asset, InstalledApp, InstallPlan

console = Console(markup=False, highlight=False)
errors = Console(stderr=True, markup=False, highlight=False)


def safe(value: str) -> str:
    return "".join(char if char.isprintable() else repr(char)[1:-1] for char in value)


def diagnostic(value: str) -> str:
    return "\n".join(safe(line) for line in value.split("\n"))


def confirm(message: str, yes: bool) -> bool:
    if yes:
        return True
    if not sys.stdin.isatty():
        raise InputError("This operation needs confirmation. Pass --yes for non-interactive use.")
    return typer.confirm(message, default=False)


def choose_asset(assets: list[Asset], non_interactive: bool) -> Asset:
    if non_interactive or not sys.stdin.isatty():
        names = ", ".join(asset.name for asset in assets)
        raise InputError(f"Multiple equally suitable AppImages: {names}. Narrow --asset.")
    for number, asset in enumerate(assets, start=1):
        console.print(f"  {number}. {safe(asset.name)} ({decimal(asset.size)})")
    while True:
        choice = typer.prompt("Select an AppImage", type=int)
        if 1 <= choice <= len(assets):
            return assets[choice - 1]
        errors.print(f"Enter a number from 1 to {len(assets)}.")


def confirm_pattern(pattern: str, non_interactive: bool) -> bool:
    if non_interactive or not sys.stdin.isatty():
        return False
    console.print("The proposed pattern has no second release to confirm it.")
    return typer.confirm(f"Use {safe(pattern)!r} for future updates?", default=False)


def show_plan(plan: InstallPlan) -> None:
    table = Table.grid(padding=(0, 2))
    table.add_column(style="bold")
    table.add_column()
    for label, value in (
        ("Repository", str(plan.repository)),
        ("Release", plan.release.tag),
        ("Platform", f"Linux {plan.architecture}"),
        ("Asset", plan.asset.name),
        ("Download", decimal(plan.asset.size)),
        ("Update pattern", plan.pattern),
        ("Update channel", "Stable and prereleases" if plan.prereleases else "Stable"),
    ):
        table.add_row(label, safe(value))
    console.print(table)


def source_label(row: InstalledApp) -> str:
    if not row.manager:
        return "—"
    return safe(row.manager) + (" (embedded)" if row.embedded_source else "")


def show_apps(rows: list[InstalledApp], key: str, as_json: bool) -> None:
    if as_json:
        typer.echo(
            json.dumps(
                {"schema_version": 1, key: [asdict(row) for row in rows]}, ensure_ascii=False
            )
        )
        return
    outdated = key == "updates"
    if not rows:
        console.print(
            "Gear Lever reported no available updates." if outdated else "No integrated apps."
        )
        return
    table = Table()
    for heading in ("Application", "Installed", "Available", "Update source", "Status"):
        table.add_column(heading)
    for row in rows:
        status = "Update available" if outdated else ("Unchecked" if row.manager else "No source")
        if row.running:
            status += " · Running"
        table.add_row(
            safe(row.name),
            safe(row.current_version or "—"),
            safe(row.available_version or "—"),
            source_label(row),
            status,
        )
    console.print(table)


def show_info(row: InstalledApp, as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps({"schema_version": 1, "app": asdict(row)}, ensure_ascii=False))
        return
    table = Table.grid(padding=(0, 2))
    table.add_column(style="bold")
    for label, value in (
        ("Application", row.name),
        ("Path", row.path),
        ("Desktop ID", row.desktop_id or "—"),
        ("Installed version", row.current_version or "—"),
        ("Available version", row.available_version or "—"),
        ("Update source", source_label(row)),
        ("Running", {True: "Yes", False: "No", None: "Unknown"}[row.running]),
    ):
        table.add_row(label, safe(value))
    console.print(table)
