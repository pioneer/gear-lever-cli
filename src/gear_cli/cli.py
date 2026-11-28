"""Gear CLI command entry points."""

from importlib.metadata import PackageNotFoundError, version
from typing import Annotated

import httpx
import typer
from rich.progress import (
    BarColumn,
    DownloadColumn,
    Progress,
    TaskProgressColumn,
    TextColumn,
    TransferSpeedColumn,
)

from . import terminal
from .backend import Backend, find_app
from .downloads import file_digest
from .errors import BackendError, GearError
from .github import GitHub, parse_repository
from .install import execute_install, plan_install
from .models import InstalledApp

app = typer.Typer(
    help="Install GitHub AppImages and manage apps through Gear Lever.",
    no_args_is_help=True,
    pretty_exceptions_enable=False,
)
Yes = Annotated[bool, typer.Option("--yes", "-y", help="Skip the operation confirmation.")]
Json = Annotated[bool, typer.Option("--json", help="Emit a schema-versioned JSON document.")]
Selector = Annotated[str, typer.Argument(help="Application name, desktop ID, or installed path.")]


class GearGroup(typer.core.TyperGroup):
    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except GearError as exc:
            terminal.errors.print(terminal.diagnostic(f"Error: {exc}"), style="bold red")
            ctx.exit(exc.exit_code)


def _version(value: bool) -> None:
    if value:
        try:
            typer.echo(f"Gear CLI {version('gear-lever-cli')}")
        except PackageNotFoundError:
            typer.echo("Gear CLI (source checkout)")
        raise typer.Exit()


@app.callback(cls=GearGroup)
def main(
    ctx: typer.Context,
    backend: Annotated[
        str, typer.Option(help="Gear Lever backend: auto, native, or flatpak.")
    ] = "auto",
    gear_lever: Annotated[
        str | None,
        typer.Option(
            envvar="GEAR_LEVER_EXECUTABLE", help="Override the native Gear Lever executable."
        ),
    ] = None,
    show_version: Annotated[
        bool,
        typer.Option(
            "--version", callback=_version, is_eager=True, help="Show the Gear CLI version."
        ),
    ] = False,
) -> None:
    ctx.obj = (backend, gear_lever)


def _backend(ctx: typer.Context) -> Backend:
    return Backend.detect(*ctx.obj)


@app.command()
def install(
    ctx: typer.Context,
    repository: Annotated[str, typer.Argument(help="GitHub repository shorthand or HTTPS URL.")],
    asset: Annotated[
        str | None, typer.Option(help="Case-sensitive glob selecting the initial asset.")
    ] = None,
    version: Annotated[str | None, typer.Option(help="Install a specific release tag.")] = None,
    prerelease: Annotated[
        bool, typer.Option(help="Allow stable releases and prereleases.")
    ] = False,
    update_pattern: Annotated[
        str | None, typer.Option(help="Case-sensitive glob for future updates.")
    ] = None,
    yes: Yes = False,
    dry_run: Annotated[
        bool, typer.Option(help="Resolve and display the plan without installing.")
    ] = False,
) -> None:
    """Install an AppImage and register its GitHub release source."""
    repo = parse_repository(repository)
    with httpx.Client(timeout=httpx.Timeout(30, connect=10)) as http:
        plan = plan_install(
            GitHub(http),
            repo,
            tag=version,
            prereleases=prerelease,
            asset_glob=asset,
            update_pattern=update_pattern,
            choose=lambda assets: terminal.choose_asset(assets, yes),
            confirm_pattern=lambda pattern: terminal.confirm_pattern(pattern, yes),
        )
        terminal.show_plan(plan)
        if dry_run or not terminal.confirm("Install this AppImage through Gear Lever?", yes):
            return

        backend = _backend(ctx)
        with Progress(
            TextColumn("Download"),
            BarColumn(),
            TaskProgressColumn(),
            DownloadColumn(),
            TransferSpeedColumn(),
            console=terminal.console,
            disable=not terminal.console.is_terminal,
        ) as progress:
            task = progress.add_task("Download", total=plan.asset.size)
            installed = execute_install(
                backend,
                http,
                plan,
                lambda size: progress.update(task, completed=size),
                lambda message: terminal.console.print(terminal.safe(message)),
            )
        terminal.console.print(
            f"{terminal.safe(installed.name)} is installed with a custom GitHub update source. "
            f"Desktop entry: {terminal.safe(installed.desktop_id or '')}."
        )


@app.command("list")
def list_apps(ctx: typer.Context, as_json: Json = False) -> None:
    """List applications managed by Gear Lever."""
    terminal.show_apps(_backend(ctx).installed(), "installed", as_json)


@app.command()
def info(ctx: typer.Context, application: Selector, as_json: Json = False) -> None:
    """Show the installed metadata for an application."""
    terminal.show_info(find_app(_backend(ctx).installed(), application), as_json)


@app.command()
def outdated(ctx: typer.Context, as_json: Json = False) -> None:
    """Show available updates reported by Gear Lever."""
    terminal.show_apps(_backend(ctx).outdated(), "updates", as_json)


@app.command()
def update(
    ctx: typer.Context,
    application: Annotated[
        str | None,
        typer.Argument(help="Application name, desktop ID, or installed path. Omit to update all."),
    ] = None,
    yes: Yes = False,
) -> None:
    """Apply available updates using each app's Gear Lever update source."""
    backend = _backend(ctx)
    with backend.mutation():
        selected = find_app(backend.installed(), application) if application is not None else None
        updates = [
            row
            for row in backend.outdated()
            if selected is None
            or (row.path, row.desktop_id) == (selected.path, selected.desktop_id)
        ]
        terminal.show_apps(updates, "updates", False)
        if not updates or not terminal.confirm(f"Update {len(updates)} application(s)?", yes):
            return
        backend.require_safe_extractor()
        _apply_updates(backend, updates)


def _apply_updates(backend: Backend, updates: list[InstalledApp]) -> None:
    incomplete = 0
    for row in updates:
        with terminal.console.status(f"Updating {terminal.safe(row.name)}", spinner="dots"):
            try:
                current = next(
                    (
                        item
                        for item in backend.installed()
                        if (item.path, item.desktop_id) == (row.path, row.desktop_id)
                    ),
                    None,
                )
                if current is None:
                    raise BackendError("Application disappeared from Gear Lever's listing.")
                if current.running:
                    raise BackendError("Application is running. Close it and retry.")
                before = file_digest(current.path)
                backend.update(current)
                confirmed = next(
                    (
                        item
                        for item in backend.installed()
                        if (item.path, item.desktop_id) == (current.path, current.desktop_id)
                    ),
                    None,
                )
                if confirmed is None or file_digest(confirmed.path) == before:
                    raise BackendError("Gear Lever did not register changed AppImage bytes.")
                if (
                    current.manager
                    and not current.embedded_source
                    and (confirmed.manager != current.manager or confirmed.embedded_source)
                ):
                    raise BackendError(
                        "Updated bytes were installed, but the custom updater changed."
                    )
            except (GearError, OSError) as exc:
                incomplete += 1
                terminal.errors.print(terminal.diagnostic(f"{row.name}: {exc}"))
            else:
                terminal.console.print(f"Updated {terminal.safe(row.name)}.")
    if incomplete:
        raise BackendError(
            f"{incomplete} application update(s) could not be completed or verified."
        )


@app.command()
def remove(ctx: typer.Context, application: Selector, yes: Yes = False) -> None:
    """Move an installed AppImage to the trash through Gear Lever."""
    backend = _backend(ctx)
    selected = find_app(backend.installed(), application)
    if not terminal.confirm(f"Move {terminal.safe(selected.name)} to the trash?", yes):
        return
    with backend.mutation():
        current = find_app(backend.installed(), selected.path)
        if (current.path, current.desktop_id) != (selected.path, selected.desktop_id):
            raise BackendError("The selected application changed. Check gl list and retry.")
        backend.remove(current)
        if any(row.path == current.path for row in backend.installed()):
            raise BackendError("Gear Lever still lists the application after removal.")
    terminal.console.print(f"Removed {terminal.safe(selected.name)}.")


if __name__ == "__main__":
    app()
