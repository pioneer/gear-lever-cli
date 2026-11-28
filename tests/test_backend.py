import json
import subprocess
from dataclasses import asdict

import pytest
from conftest import installed

from gear_cli import backend as module
from gear_cli.backend import APP_ID, Backend, _parse_listing, find_app
from gear_cli.errors import BackendError, InputError
from gear_cli.models import InstallPlan, Release, Repository


def test_detect_prefers_installed_flatpak(monkeypatch):
    monkeypatch.setattr(module.shutil, "which", lambda command: f"/bin/{command}")
    calls = []

    def run(args, timeout):
        calls.append(args)
        output = (
            f"app/{APP_ID}/x86_64/stable\n"
            if args[1] == "info"
            else (f"org.other.App/x86_64/stable\t8.0\n{APP_ID}/x86_64/stable\t4.6.2\n")
        )
        return subprocess.CompletedProcess(args, 0, output, "")

    monkeypatch.setattr(module, "_process", run)
    flatpak = Backend.detect()
    assert flatpak.command == ("/bin/flatpak", "run", APP_ID)
    assert flatpak.version == "4.6.2"
    assert calls == [
        ("/bin/flatpak", "info", "--show-ref", APP_ID),
        ("/bin/flatpak", "list", "--app", "--columns=ref,version"),
    ]
    assert Backend.detect("native").command == ("/bin/gearlever",)
    assert Backend.detect("auto", "/custom/backend").command == ("/bin//custom/backend",)


def test_fallback_and_missing_backend(monkeypatch):
    monkeypatch.setattr(module.shutil, "which", lambda command: f"/bin/{command}")
    monkeypatch.setattr(
        module, "_process", lambda args, timeout: subprocess.CompletedProcess(args, 1, "", "")
    )
    assert Backend.detect().command == ("/bin/gearlever",)
    with pytest.raises(BackendError, match="unavailable"):
        Backend.detect("flatpak")
    with pytest.raises(InputError, match="native"):
        Backend.detect("flatpak", "custom")
    monkeypatch.setattr(module.shutil, "which", lambda command: None)
    with pytest.raises(BackendError, match="executable"):
        Backend.detect("native", "/missing")
    with pytest.raises(BackendError, match="unavailable"):
        Backend.detect()


def test_schema_and_matching():
    app = installed("/home/user/Example.AppImage", manager="GithubUpdater")
    output = json.dumps({"schema_version": 1, "installed": [asdict(app)]})
    rows = _parse_listing(output, "installed")
    assert rows == [app]
    for selector in ("example", "Example (1.2.3)", app.path, "example.desktop", "EXAMPLE.AppImage"):
        assert find_app(rows, selector) == app
    another = installed("/home/user/elsewhere.AppImage", desktop_id="another.desktop")
    with pytest.raises(InputError, match="Multiple apps"):
        find_app([app, another], "Example")
    with pytest.raises(InputError, match="No Gear Lever app"):
        find_app(rows, "missing")


@pytest.mark.parametrize(
    "bad",
    [
        "pretty output",
        '{"schema_version": 2}',
        '{"schema_version": true}',
        '{"schema_version": 1, "installed": {}}',
        '{"schema_version": 1, "installed": [{"name":"Example","path":"relative"}]}',
    ],
)
def test_invalid_schema(bad):
    with pytest.raises(BackendError, match="JSON schema|invalid JSON"):
        _parse_listing(bad, "installed")


def test_subprocess_diagnostics_and_token_redaction(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "private-test-token")

    def fail(args, **kwargs):
        assert args == ("/bin/gearlever", "--list-installed", "--json")
        assert kwargs["stdin"] == subprocess.DEVNULL
        assert "GITHUB_TOKEN" not in kwargs["env"]
        return subprocess.CompletedProcess(args, 1, "invalid", "diagnostic")

    monkeypatch.setattr(module.subprocess, "run", fail)
    with pytest.raises(BackendError, match="exit 1.*diagnostic"):
        Backend(("/bin/gearlever",)).installed()


@pytest.mark.parametrize(
    "failure, expected",
    [
        (subprocess.TimeoutExpired("gearlever", 45), "45 seconds"),
        (FileNotFoundError(2, "not found"), "Could not run"),
    ],
)
def test_subprocess_failures(monkeypatch, failure, expected):
    def fail(*args, **kwargs):
        raise failure

    monkeypatch.setattr(module.subprocess, "run", fail)
    with pytest.raises(BackendError, match=expected):
        Backend(("gearlever",)).installed()


def test_flatpak_capabilities_and_argv(monkeypatch, tmp_path):
    calls = []
    path = tmp_path / "filename with spaces.AppImage"
    app = installed(path)
    plan = InstallPlan(
        Repository("some", "project"),
        Release("v1", True, ()),
        None,
        "x86_64",
        "Project-*.AppImage",
        True,
    )

    def run(args, timeout):
        calls.append(args)
        if args[-1] == "block-unsafe-extractor":
            output = "true"
        elif args[-1] == "--help" and "--set-update-source" not in args:
            output = "--integrate\n--set-update-source\n--list-installed"
        elif args[-1] == "--help":
            output = "repo= repo_filename= allow_prereleases="
        else:
            output = ""
        return subprocess.CompletedProcess(args, 0, output, "")

    monkeypatch.setattr(module, "_process", run)
    backend = Backend(("flatpak", "run", APP_ID), "flatpak")
    backend.require_install_capabilities()
    backend.require_visible(path)
    backend.integrate(path)
    backend.set_source(app, plan)
    assert ("flatpak", "run", "--command=test", APP_ID, "-r", str(path)) in calls
    assert (
        "flatpak",
        "run",
        "--command=gsettings",
        APP_ID,
        "get",
        APP_ID,
        "block-unsafe-extractor",
    ) in calls
    assert ("flatpak", "run", APP_ID, "--integrate", str(path), "--yes", "--keep-both") in calls
    assert calls[-1] == (
        "flatpak",
        "run",
        APP_ID,
        "--set-update-source",
        str(path),
        "--manager",
        "GithubUpdater",
        "repo=some/project",
        "repo_filename=Project-*.AppImage",
        "allow_prereleases=true",
    )


def test_unsafe_extractor_rejected(monkeypatch):
    monkeypatch.setattr(
        module, "_process", lambda args, timeout: subprocess.CompletedProcess(args, 0, "false", "")
    )
    with pytest.raises(BackendError, match="safe extraction"):
        Backend(("gearlever",)).require_safe_extractor()


def test_process_lock_is_exclusive_and_released(monkeypatch, tmp_path):
    monkeypatch.setattr(module, "LOCK_DIRECTORY", tmp_path)
    backend = Backend(("gearlever",))
    with (
        backend.mutation(),
        pytest.raises(BackendError, match="Another Gear CLI operation"),
        backend.mutation(),
    ):
        pytest.fail("a second mutation acquired the lock")
    with backend.mutation():
        assert len(list(tmp_path.iterdir())) == 1
