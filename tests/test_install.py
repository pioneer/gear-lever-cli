import hashlib
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from conftest import asset, installed

from gear_cli import install
from gear_cli.backend import Backend
from gear_cli.errors import BackendError, InputError, PartialInstallError
from gear_cli.install import execute_install, plan_install
from gear_cli.models import InstallPlan, Release, Repository

REPO = Repository("example", "project")


class Releases:
    def __init__(self, releases):
        self.items = releases

    def require_public(self, repo):
        assert repo == REPO

    def latest(self, repo):
        return next(item for item in self.items if not item.prerelease)

    def releases(self, repo, *, first_page_only=False):
        return iter(self.items)

    def by_tag(self, repo, tag):
        return next(item for item in self.items if item.tag == tag)


def release(version, *assets, prerelease=False):
    return Release(f"v{version}", prerelease, tuple(asset(name) for name in assets))


def plan(releases, **options):
    kwargs = dict(
        tag=None,
        prereleases=False,
        asset_glob=None,
        update_pattern=None,
        choose=lambda choices: pytest.fail("Unexpected prompt"),
        confirm_pattern=lambda pattern: False,
    )
    return plan_install(Releases(releases), REPO, **(kwargs | options))


@pytest.fixture(autouse=True)
def host_is_x86(monkeypatch):
    monkeypatch.setattr(install, "host_architecture", lambda: "x86_64")


def test_stable_latest_and_explicit_older_version():
    beta = release("1.2.5-beta", "Example-1.2.5-beta-x64.AppImage", prerelease=True)
    current = release("1.2.4", "Example-1.2.4-x64.AppImage")
    previous = release("1.2.3", "Example-1.2.3-x64.AppImage")
    assert plan([beta, current, previous]).release == current
    assert plan([beta, current, previous], tag=previous.tag).release == previous
    with pytest.raises(InputError, match="Add --prerelease"):
        plan([beta, current, previous], tag=beta.tag)
    pre = plan(
        [beta, current, previous], prereleases=True, update_pattern="Example-*-beta-x64.AppImage"
    )
    assert pre.release == beta
    assert pre.prereleases
    with pytest.raises(InputError, match="no compatible"):
        plan([release("1.2.6", "Example-aarch64.AppImage"), current])


def test_choose_tie_and_require_confirmation_when_evidence_is_missing():
    current = release("1.2.4", "Example-1.2.4-x64.AppImage", "Example-QT-1.2.4-x64.AppImage")
    previous = release("1.2.3", "Example-QT-1.2.3-x64.AppImage")
    seen = []

    def choose(choices):
        seen.extend(choices)
        return choices[1]

    resolved = plan([current, previous], choose=choose)
    assert seen == list(current.assets)
    assert resolved.asset == current.assets[1]
    with pytest.raises(InputError, match="Could not confirm update pattern"):
        plan([current], asset_glob="Example-QT-*")
    assert (
        plan([current], asset_glob="Example-QT-*", confirm_pattern=lambda _: True).asset
        == (current.assets[1])
    )
    with pytest.raises(InputError, match="conflicting"):
        plan([current], asset_glob="Example-QT-*", update_pattern="Example-*.AppImage")


class FakeBackend:
    flatpak = None
    command = ("gearlever",)

    def __init__(self, directory):
        self.directory = directory
        self.rows = []
        self.staged = None
        self.setter_calls = []
        self.fail_setter = False
        self.fail_integrate = False
        self.register_setter = True

    def require_install_capabilities(self):
        pass

    def mutation(self):
        return nullcontext()

    def installed(self):
        return self.rows.copy()

    def require_visible(self, path):
        assert path.exists()
        self.staged = path

    def integrate(self, path):
        renamed = self.directory / "integrated with spaces.appimage"
        renamed.write_bytes(path.read_bytes())
        other = self.directory / "other.appimage"
        other.write_bytes(b"unrelated concurrent installation")
        self.rows.extend([installed(other, desktop_id="other.desktop"), installed(renamed)])
        if self.fail_integrate:
            raise BackendError("Integration interrupted")

    def source_args(self, row, plan):
        return Backend(self.command).source_args(row, plan)

    def set_source(self, row, plan):
        self.setter_calls.append((row, plan))
        if self.fail_setter:
            raise BackendError("setter failed")
        if self.register_setter:
            self.rows = [
                replace(app, manager="GithubUpdater") if row.path == app.path else app
                for app in self.rows
            ]


@pytest.fixture
def workflow(tmp_path, appimage_bytes):
    payload = appimage_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    selected = asset("Example-1.2.3-x64.AppImage", len(payload), "sha256:" + digest)
    release_info = Release("v1.2.3", False, (selected,))
    plan_info = InstallPlan(REPO, release_info, selected, "x86_64", "Example-*-x64.AppImage", False)
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, stream=httpx.ByteStream(payload))
        )
    )
    with client:
        yield FakeBackend(tmp_path), client, plan_info, payload


def test_execute_install_identifies_bytes_and_verifies_custom_source(workflow):
    backend, client, info, _ = workflow
    stages = []
    result = execute_install(backend, client, info, lambda _: None, stages.append)
    assert Path(result.path).name == "integrated with spaces.appimage"
    assert result.manager == "GithubUpdater"
    assert "SHA-256" in stages[0]
    assert backend.setter_calls[0][0].path == result.path
    assert backend.staged is not None and not backend.staged.parent.exists()


def test_duplicate_leaves_existing_app_untouched(workflow):
    backend, client, info, payload = workflow
    original = backend.directory / "existing.AppImage"
    original.write_bytes(payload)
    row = installed(original)
    backend.rows.append(row)
    with pytest.raises(InputError, match="already integrated"):
        execute_install(backend, client, info, lambda _: None, lambda _: None)
    assert backend.rows == [row]
    assert backend.staged is None
    assert not backend.setter_calls


@pytest.mark.parametrize("failure", ["setter", "readback", "integration"])
def test_partial_failure_identifies_recovery_and_cleans_stage(workflow, failure):
    backend, client, info, _ = workflow
    backend.fail_setter = failure == "setter"
    backend.register_setter = failure != "readback"
    backend.fail_integrate = failure == "integration"
    with pytest.raises(PartialInstallError, match="could not be verified") as error:
        execute_install(backend, client, info, lambda _: None, lambda _: None)
    assert "--set-update-source" in str(error.value)
    assert "repo=example/project" in str(error.value)
    assert "allow_prereleases=false" in str(error.value)
    assert len(backend.rows) == 2
    assert backend.staged is not None and not backend.staged.parent.exists()
    if failure == "integration":
        assert not backend.setter_calls


def test_ambiguous_integration_does_not_guess(workflow, monkeypatch):
    backend, client, info, payload = workflow

    def integrate(path):
        for name in ("one", "two"):
            dest = backend.directory / name
            dest.write_bytes(payload)
            backend.rows.append(installed(dest, desktop_id=name + ".desktop"))

    monkeypatch.setattr(backend, "integrate", integrate)
    with pytest.raises(PartialInstallError, match="Could not uniquely identify"):
        execute_install(backend, client, info, lambda _: None, lambda _: None)
    assert not backend.setter_calls
    assert backend.staged is not None and not backend.staged.parent.exists()
