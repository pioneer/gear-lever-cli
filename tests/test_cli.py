import json
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from conftest import installed
from test_github import release_json
from typer.testing import CliRunner

from gear_cli import cli
from gear_cli.errors import BackendError, PartialInstallError

runner = CliRunner()


class BackendStub:
    def __init__(self, *rows):
        self.rows = list(rows)
        self.pending = list(rows)
        self.updated = []
        self.removed = []
        self.keep_bytes = False

    def mutation(self):
        return nullcontext()

    def installed(self):
        return self.rows.copy()

    def outdated(self):
        return self.pending.copy()

    def require_safe_extractor(self):
        pass

    def update(self, app):
        self.updated.append(app)
        if not self.keep_bytes:
            Path(app.path).write_bytes(b"updated")

    def remove(self, app):
        self.removed.append(app)
        self.rows.remove(app)


@pytest.fixture
def backend(monkeypatch, tmp_path):
    path = tmp_path / "example.appimage"
    path.write_bytes(b"old bytes")
    stub = BackendStub(installed(path, manager="GithubUpdater"))
    monkeypatch.setattr(cli.Backend, "detect", lambda *args: stub)
    return stub


def test_help_and_version():
    for command in [[], ["install"], ["list"], ["info"], ["outdated"], ["update"], ["remove"]]:
        result = runner.invoke(cli.app, [*command, "--help"])
        assert (result.exit_code, "Usage" in result.output) == (0, True)
    assert runner.invoke(cli.app, ["--version"]).exit_code == 0


def test_list_info_outdated_json(backend):
    for command, key in [
        (["list"], "installed"),
        (["info", "example"], "app"),
        (["outdated"], "updates"),
    ]:
        result = runner.invoke(cli.app, [*command, "--json"])
        assert result.exit_code == 0, result.output
        data = json.loads(result.stdout)
        assert data["schema_version"] == 1
        rows = data[key] if isinstance(data[key], list) else [data[key]]
        assert rows[0]["manager"] == "GithubUpdater"
        assert rows[0]["available_version"] is None
        assert runner.invoke(cli.app, command).exit_code == 0
    assert runner.invoke(cli.app, ["info", "unknown"]).exit_code == 2


def test_remove_requires_confirmation_and_checks_result(backend):
    result = runner.invoke(cli.app, ["remove", "example"])
    assert result.exit_code == 2
    assert "--yes" in result.output
    assert not backend.removed
    assert runner.invoke(cli.app, ["remove", "example", "--yes"]).exit_code == 0
    assert backend.removed and not backend.rows


def test_updates_single_bulk_and_changed_bytes(backend, tmp_path):
    second_path = tmp_path / "another.appimage"
    second_path.write_bytes(b"old")
    second = installed(second_path, name="Another", desktop_id="another.desktop")
    backend.rows.append(second)
    backend.pending.append(second)

    assert runner.invoke(cli.app, ["update", "example"]).exit_code == 2
    first = runner.invoke(cli.app, ["update", "example", "--yes"])
    assert first.exit_code == 0, first.output
    assert backend.updated == [backend.rows[0]]
    backend.pending = [second]
    bulk = runner.invoke(cli.app, ["update", "--yes"])
    assert bulk.exit_code == 0, bulk.output
    assert backend.updated[-1] == second
    backend.keep_bytes = True
    unchanged = runner.invoke(cli.app, ["update", "--yes"])
    assert unchanged.exit_code == 3
    assert "did not register changed" in unchanged.output


def test_update_running_app_and_continue_bulk(backend, tmp_path):
    backend.rows[0] = backend.pending[0] = installed(backend.rows[0].path, running=True)
    second_path = tmp_path / "another.appimage"
    second_path.write_bytes(b"old")
    second = installed(second_path, name="Another", desktop_id="another.desktop")
    backend.rows.append(second)
    backend.pending.append(second)
    result = runner.invoke(cli.app, ["update", "--yes"])
    assert result.exit_code == 3
    assert "running" in result.output
    assert backend.updated == [second]


@pytest.fixture
def github_http(monkeypatch):
    first = release_json("v1.2.3", names=("Example-1.2.3-x64.AppImage",))
    previous = release_json("v1.2.2", names=("Example-1.2.2-x64.AppImage",))
    client_factory = httpx.Client
    handlers = []

    def handler(request):
        handlers.append(request)
        assert request.url.host == "api.github.com"
        if request.url.path.endswith("/latest"):
            return httpx.Response(200, json=first)
        return httpx.Response(200, json=[first, previous])

    monkeypatch.setattr(
        cli.httpx, "Client", lambda **kwargs: client_factory(transport=httpx.MockTransport(handler))
    )
    monkeypatch.setattr("gear_cli.install.host_architecture", lambda: "x86_64")
    return first, handlers


def test_install_dry_run_never_calls_backend(monkeypatch, github_http):
    def fail(*args):
        pytest.fail("dry run called the backend")

    monkeypatch.setattr(cli.Backend, "detect", fail)
    result = runner.invoke(cli.app, ["install", "github:example/project", "--dry-run", "--yes"])
    assert result.exit_code == 0, result.output
    assert "Example-1.2.3-x64.AppImage" in result.output
    assert "Update pattern" in result.output
    assert len(github_http[1]) == 2


def test_install_ambiguous_noninteractive(github_http):
    current, _ = github_http
    second = dict(current["assets"][0], name="Example-1.2.3-slim-x86_64.AppImage")
    current["assets"].append(second)
    result = runner.invoke(cli.app, ["install", "github:example/project", "--dry-run", "--yes"])
    assert result.exit_code == 2
    assert "Multiple equally suitable" in result.output
    assert "--asset" in result.output


def test_interactive_asset_selection_and_preview(monkeypatch, github_http):
    current, _ = github_http
    current["assets"].append(dict(current["assets"][0], name="Example-1.2.3-qt-x64.AppImage"))
    monkeypatch.setattr(
        cli.terminal, "sys", SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: True))
    )
    result = runner.invoke(
        cli.app,
        [
            "install",
            "github:example/project",
            "--dry-run",
            "--update-pattern",
            "Example-*-qt-x64.AppImage",
        ],
        input="3\n2\n",
    )
    assert result.exit_code == 0, result.output
    assert "Enter a number from 1 to 2" in result.output
    assert "Example-1.2.3-qt-x64.AppImage" in result.output


def test_actionable_backend_and_partial_errors(monkeypatch, github_http, backend):
    def partial(*args):
        raise PartialInstallError("App integrated. Inspect Update Source.")

    monkeypatch.setattr(cli, "execute_install", partial)
    result = runner.invoke(cli.app, ["install", "github:example/project", "--yes"])
    assert result.exit_code == 5
    assert "Inspect Update Source" in result.stderr

    def offline(*args):
        raise BackendError("Internet connection not available")

    monkeypatch.setattr(backend, "outdated", offline)
    result = runner.invoke(cli.app, ["outdated", "--json"])
    assert result.exit_code == 3 and not result.stdout
    assert "Internet connection not available" in result.stderr
