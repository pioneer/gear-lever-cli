"""Plan and perform an installation without maintaining an application registry."""

import shlex
import tempfile
from collections.abc import Callable
from contextlib import ExitStack
from itertools import islice
from pathlib import Path

import httpx

from .assets import candidates, no_asset
from .backend import GITHUB_MANAGER, Backend
from .downloads import download, file_digest, validate_appimage
from .errors import GearError, InputError, PartialInstallError
from .github import GitHub
from .models import Asset, InstalledApp, InstallPlan, Repository
from .patterns import infer_pattern, validate_pattern
from .platforms import host_architecture

HISTORY_SIZE = 10


def plan_install(
    github: GitHub,
    repo: Repository,
    *,
    tag: str | None,
    prereleases: bool,
    asset_glob: str | None,
    update_pattern: str | None,
    choose: Callable[[list[Asset]], Asset],
    confirm_pattern: Callable[[str], bool],
) -> InstallPlan:
    architecture = host_architecture()
    github.require_public(repo)
    release = github.by_tag(repo, tag) if tag is not None else None
    if release and release.prerelease and not prereleases:
        raise InputError("That tag is a prerelease. Add --prerelease to enable the mixed channel.")

    if prereleases:
        targets = list(github.releases(repo, first_page_only=True))
        if release is None:
            release = next(
                (item for item in targets if candidates(item, architecture, asset_glob)), None
            )
        if release is None:
            raise InputError(
                f"Gear Lever's release window has no compatible {architecture} AppImage."
            )
    else:
        latest = github.latest(repo)
        targets = [latest]
        if release is None:
            release = latest
        if release.prerelease:
            raise InputError("The repository's latest release is a prerelease. Use --prerelease.")

    matches = candidates(release, architecture, asset_glob)
    if not matches:
        raise no_asset(release, architecture, asset_glob)
    asset = matches[0] if len(matches) == 1 else choose(matches)
    pattern = (
        update_pattern if update_pattern is not None else infer_pattern(release.tag, asset.name)
    )
    history = list(
        islice(
            (item for item in github.releases(repo) if prereleases or not item.prerelease),
            HISTORY_SIZE,
        )
    )
    supported = validate_pattern(
        pattern, release, asset, targets, history, architecture, automatic=update_pattern is None
    )
    if update_pattern is None and not supported and not confirm_pattern(pattern):
        raise InputError(
            f"Could not confirm update pattern {pattern!r} across releases. "
            "Supply an explicit --update-pattern or confirm interactively."
        )
    return InstallPlan(repo, release, asset, architecture, pattern, prereleases)


def _same_bytes(apps: list[InstalledApp], size: int, digest: str) -> list[InstalledApp]:
    result = []
    for app in apps:
        path = Path(app.path)
        try:
            if path.is_file() and path.stat().st_size == size and file_digest(path) == digest:
                result.append(app)
        except OSError:
            # Other applications can disappear or become inaccessible while we list them.
            continue
    return result


def _get_new_app(
    backend: Backend, before: list[InstalledApp], plan: InstallPlan, digest: str
) -> InstalledApp:
    known_paths = {app.path for app in before}
    known_ids = {app.desktop_id for app in before if app.desktop_id}
    new_apps = [
        app
        for app in backend.installed()
        if app.path not in known_paths and app.desktop_id not in known_ids
    ]
    matches = _same_bytes(new_apps, plan.asset.size, digest)
    if len(matches) == 1 and matches[0].desktop_id:
        return matches[0]
    raise GearError("Could not uniquely identify the downloaded AppImage in Gear Lever's listing.")


def _recovery(backend: Backend, app: InstalledApp, plan: InstallPlan) -> str:
    command = shlex.join(backend.command + backend.source_args(app, plan))
    return (
        f"{app.name} is installed at {app.path}, but its GitHub source could not be verified. "
        "Inspect its Update Source in Gear Lever or retry the setter, then run gl info "
        f"{shlex.quote(app.path)}.\n{command}"
    )


def execute_install(
    backend: Backend,
    http: httpx.Client,
    plan: InstallPlan,
    progress: Callable[[int], None],
    step: Callable[[str], None],
) -> InstalledApp:
    backend.require_install_capabilities()
    try:
        with (
            tempfile.TemporaryDirectory(
                prefix="gear-cli-",
                dir="/tmp" if backend.flatpak else None,
            ) as temp,
            ExitStack() as cleanup,
        ):
            path = Path(temp).resolve() / plan.asset.name
            digest, verified = download(http, plan.asset, path, progress)
            validate_appimage(path, plan.architecture)
            step(
                "Validated the AppImage format, CPU architecture, and GitHub SHA-256 digest."
                if verified
                else "Validated the AppImage format, CPU architecture, and size. GitHub supplied no SHA-256 digest."
            )

            cleanup.enter_context(backend.mutation())
            before = backend.installed()
            if duplicates := _same_bytes(before, plan.asset.size, digest):
                names = ", ".join(app.path for app in duplicates)
                raise InputError(
                    f"This AppImage is already integrated: {names}. Use gl info or gl update."
                )
            backend.require_visible(path)
            try:
                backend.integrate(path)
                installed = _get_new_app(backend, before, plan, digest)
            except (GearError, KeyboardInterrupt) as exc:
                try:
                    installed = _get_new_app(backend, before, plan, digest)
                except (GearError, KeyboardInterrupt):
                    raise PartialInstallError(
                        f"Integration did not yield a verified installation ({exc or 'interrupted'}). "
                        "Check gl list and Gear Lever before retrying. "
                        f"If the application is present, set its GitHub source to {plan.repository} "
                        f"with pattern {plan.pattern!r} in Gear Lever."
                    ) from exc
                raise PartialInstallError(
                    f"{exc or 'Integration interrupted'}. " + _recovery(backend, installed, plan)
                ) from exc

            try:
                step(f"Integrated {installed.name} at {installed.path}.")
                backend.set_source(installed, plan)
                confirmed = next(
                    (
                        app
                        for app in backend.installed()
                        if app.path == installed.path
                        and app.desktop_id == installed.desktop_id
                        and app.manager == GITHUB_MANAGER
                        and not app.embedded_source
                    ),
                    None,
                )
                if confirmed is None:
                    raise GearError("Gear Lever did not report the custom GitHub updater.")
            except (GearError, KeyboardInterrupt) as exc:
                raise PartialInstallError(
                    f"{exc or 'Source setup interrupted'}. " + _recovery(backend, installed, plan)
                ) from exc
            return confirmed
    except OSError as exc:
        raise GearError(f"Could not access a temporary AppImage file ({exc.strerror}).") from exc
