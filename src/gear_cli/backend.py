"""Adapter for the public Gear Lever CLI and Flatpak launcher."""

import json
import os
import re
import shutil
import stat
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .errors import BackendError, InputError
from .models import InstalledApp, InstallPlan

APP_ID = "it.mijorus.gearlever"
GITHUB_MANAGER = "GithubUpdater"
LOCK_DIRECTORY = Path("/tmp")


def _process(args: tuple[str, ...], timeout: int) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, LC_ALL="C.UTF-8")
    env.pop("GITHUB_TOKEN", None)
    try:
        return subprocess.run(
            args,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise BackendError(f"Gear Lever did not respond within {timeout} seconds.") from exc
    except OSError as exc:
        raise BackendError(f"Could not run {args[0]} ({exc.strerror}).") from exc


def _parse_listing(output: str, key: str) -> list[InstalledApp]:
    try:
        data = json.loads(output)
        if type(data["schema_version"]) is not int or data["schema_version"] != 1:
            raise BackendError("Unsupported Gear Lever JSON schema. Gear CLI expects schema 1.")
        rows = data[key]
        if not isinstance(rows, list):
            raise TypeError
        apps = []
        for row in rows:
            if not isinstance(row, dict):
                raise TypeError
            name, path = row["name"], row["path"]
            if (
                not isinstance(name, str)
                or not isinstance(path, str)
                or not Path(path).is_absolute()
            ):
                raise TypeError
            for field in ("desktop_id", "current_version", "available_version", "manager"):
                if row.get(field) is not None and not isinstance(row[field], str):
                    raise TypeError
            for field, expected in (("download_size", int), ("running", bool)):
                if row.get(field) is not None and type(row[field]) is not expected:
                    raise TypeError
            if type(row["embedded_source"]) is not bool:
                raise TypeError
            apps.append(
                InstalledApp(
                    name,
                    path,
                    row.get("desktop_id"),
                    row.get("current_version"),
                    row.get("available_version"),
                    row.get("download_size"),
                    row.get("manager"),
                    row["embedded_source"],
                    row.get("running"),
                )
            )
        return apps
    except (ValueError, KeyError, TypeError) as exc:
        raise BackendError(
            "Gear Lever returned invalid JSON. Use a build with schema-1 JSON listings (4.6.2 tested)."
        ) from exc


@dataclass(frozen=True)
class Backend:
    command: tuple[str, ...]
    flatpak: str | None = None
    version: str | None = None

    @classmethod
    def detect(cls, kind: str = "auto", executable: str | None = None) -> "Backend":
        if not sys.platform.startswith("linux"):
            raise BackendError("Gear CLI requires Linux.")
        if kind not in {"auto", "native", "flatpak"}:
            raise InputError("Choose auto, native, or flatpak for --backend.")
        if executable and kind == "flatpak":
            raise InputError("Use --gear-lever with the native or auto backend.")
        if executable:
            native = shutil.which(executable)
            if native:
                return cls((native,))
            raise BackendError(f"Gear Lever executable not found: {executable}.")

        if kind in {"auto", "flatpak"} and (flatpak := shutil.which("flatpak")):
            info = _process((flatpak, "info", "--show-ref", APP_ID), 15)
            if info.returncode == 0:
                ref = info.stdout.strip().removeprefix("app/")
                packages = _process((flatpak, "list", "--app", "--columns=ref,version"), 15)
                versions = {
                    row[1]
                    for line in packages.stdout.splitlines()
                    if len(row := line.split("\t")) == 2 and row[0] == ref and row[1]
                }
                version = (
                    versions.pop() if packages.returncode == 0 and len(versions) == 1 else None
                )
                return cls((flatpak, "run", APP_ID), flatpak, version)
        if kind in {"auto", "native"} and (native := shutil.which("gearlever")):
            return cls((native,))
        raise BackendError(
            "Gear Lever backend unavailable. Install it from Flathub or select a native executable."
        )

    def _run(self, *args: str, timeout: int = 45) -> str:
        result = _process(self.command + args, timeout)
        if result.returncode:
            lines = (result.stderr.strip() or result.stdout.strip()).splitlines()
            detail = f" {lines[-1][:300]}" if lines else ""
            raise BackendError(f"Gear Lever {args[0]} failed (exit {result.returncode}).{detail}")
        return result.stdout

    @contextmanager
    def mutation(self) -> Iterator[None]:
        # Gear Lever writes its configuration from each subprocess. Serialize Gear CLI
        # mutations without storing application state or unlinking a lock in use.
        import fcntl

        lock = LOCK_DIRECTORY / f"gear-cli-{os.getuid()}.lock"
        flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
        try:
            fd = os.open(lock, flags, 0o600)
        except OSError as exc:
            raise BackendError(
                f"Could not open the Gear CLI operation lock ({exc.strerror})."
            ) from exc
        try:
            info = os.fstat(fd)
            if info.st_uid != os.getuid() or not stat.S_ISREG(info.st_mode):
                raise BackendError(
                    "The Gear CLI operation lock is not a regular file owned by you."
                )
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise BackendError(
                    "Another Gear CLI operation is running. Retry when it finishes."
                ) from exc
            yield
        finally:
            os.close(fd)

    def require_install_capabilities(self) -> None:
        # Version 4.6.2 requires a valid manager even to print the setter's help.
        main_help = self._run("--help")
        if not all(
            re.search(rf"(?m)^\s*{flag}(?:\s|$)", main_help)
            for flag in ("--integrate", "--set-update-source", "--list-installed")
        ):
            raise BackendError("Gear Lever lacks CLI integration or update-source support.")
        help_text = self._run("--set-update-source", "--manager", GITHUB_MANAGER, "--help")
        if not all(
            f"{key}=" in help_text for key in ("repo", "repo_filename", "allow_prereleases")
        ):
            raise BackendError("Gear Lever does not expose the expected GitHub source options.")
        self.require_safe_extractor()

    def require_safe_extractor(self) -> None:
        # The upstream fallback executes the input. Query the effective setting in the
        # same environment as Gear Lever without changing it.
        args = ("gsettings",)
        if self.flatpak:
            args = (self.flatpak, "run", "--command=gsettings", APP_ID)
        result = _process(args + ("get", APP_ID, "block-unsafe-extractor"), 20)
        if result.returncode or result.stdout.strip() != "true":
            raise BackendError(
                "Gear Lever's safe extraction setting is disabled or could not be verified. "
                "Enable the setting that blocks the unsafe extractor in Gear Lever Preferences."
            )

    def installed(self) -> list[InstalledApp]:
        return _parse_listing(self._run("--list-installed", "--json"), "installed")

    def outdated(self) -> list[InstalledApp]:
        return _parse_listing(self._run("--list-updates", "--json", timeout=180), "updates")

    def require_visible(self, path: Path) -> None:
        if self.flatpak:
            probe = (self.flatpak, "run", "--command=test", APP_ID, "-r", str(path))
            if _process(probe, 20).returncode:
                raise BackendError(
                    "Gear Lever Flatpak cannot read the staged AppImage. "
                    "Check its effective /tmp filesystem access."
                )

    def integrate(self, path: Path) -> None:
        self._run("--integrate", str(path), "--yes", "--keep-both", timeout=300)

    def source_args(self, app: InstalledApp, plan: InstallPlan) -> tuple[str, ...]:
        return (
            "--set-update-source",
            app.path,
            "--manager",
            GITHUB_MANAGER,
            f"repo={plan.repository}",
            f"repo_filename={plan.pattern}",
            f"allow_prereleases={str(plan.prereleases).lower()}",
        )

    def set_source(self, app: InstalledApp, plan: InstallPlan) -> None:
        self._run(*self.source_args(app, plan))

    def update(self, app: InstalledApp) -> None:
        self._run("--update", app.path, "--yes", timeout=900)

    def remove(self, app: InstalledApp) -> None:
        self._run("--remove", app.path, "--yes")


def app_matches(app: InstalledApp, selector: str) -> bool:
    search = selector.casefold()
    name = re.sub(r" \([^()]+\)$", "", app.name)
    desktop_id = app.desktop_id or ""
    path = Path(app.path)
    aliases = (
        app.name,
        name,
        desktop_id,
        desktop_id.removesuffix(".desktop"),
        path.name,
        path.stem,
    )
    return selector == app.path or any(search == alias.casefold() for alias in aliases)


def find_app(apps: list[InstalledApp], selector: str) -> InstalledApp:
    exact_path = next((app for app in apps if app.path == selector), None)
    if exact_path:
        return exact_path
    matches = [app for app in apps if app_matches(app, selector)]
    if len(matches) == 1:
        return matches[0]
    if matches:
        paths = ", ".join(app.path for app in matches)
        raise InputError(f"Multiple apps match {selector!r}. Use an installed path: {paths}")
    raise InputError(f"No Gear Lever app matches {selector!r}. Run gl list for available names.")
