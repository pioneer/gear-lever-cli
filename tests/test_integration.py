"""Opt-in smoke tests for actual native or Flatpak Gear Lever builds."""

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from conftest import asset

from gear_cli.backend import Backend
from gear_cli.install import execute_install
from gear_cli.models import InstallPlan, Release, Repository
from gear_cli.platforms import host_architecture

pytestmark = pytest.mark.integration


def isolated_native_profile(tmp_path, monkeypatch):
    env = {
        "HOME": tmp_path,
        "XDG_CONFIG_HOME": tmp_path / "config",
        "XDG_DATA_HOME": tmp_path / "data",
        "XDG_STATE_HOME": tmp_path / "state",
        "XDG_CACHE_HOME": tmp_path / "cache",
    }
    for name, path in env.items():
        path.mkdir(exist_ok=True)
        monkeypatch.setenv(name, str(path))
    for path in (env["XDG_DATA_HOME"] / "applications", tmp_path / ".local/share/applications"):
        path.mkdir(parents=True)
    monkeypatch.setenv("GSETTINGS_BACKEND", "memory")
    monkeypatch.delenv("G_APPLICATION_ID", raising=False)


@pytest.fixture
def real_backend(tmp_path, monkeypatch):
    selected = os.environ.get("GEAR_CLI_INTEGRATION")
    if selected not in {"native", "flatpak"} or sys.platform != "linux":
        pytest.skip("Set GEAR_CLI_INTEGRATION to native or flatpak on Linux.")
    if selected == "native":
        isolated_native_profile(tmp_path, monkeypatch)
        monkeypatch.setattr("gear_cli.backend.LOCK_DIRECTORY", tmp_path)
    return Backend.detect(selected, os.environ.get("GEAR_LEVER_EXECUTABLE"))


def test_read_real_backend_capabilities(real_backend):
    real_backend.require_install_capabilities()
    rows = real_backend.installed()
    if real_backend.flatpak:
        assert real_backend.version
    else:
        assert rows == []


def test_isolated_native_integration(real_backend, tmp_path):
    if real_backend.flatpak or os.environ.get("GEAR_CLI_TEST_NATIVE_INSTALL") != "1":
        pytest.skip("Set GEAR_CLI_TEST_NATIVE_INSTALL=1 for the isolated native test.")
    mksquashfs = shutil.which("mksquashfs")
    true = shutil.which("true")
    if not mksquashfs or not true or host_architecture() != "x86_64":
        pytest.skip("The native fixture requires x86-64, true, and mksquashfs.")

    root = tmp_path / "appdir"
    root.mkdir()
    (root / "probe.desktop").write_text(
        "[Desktop Entry]\nName=Gear CLI Probe\nType=Application\nExec=AppRun\n"
        "Icon=probe\nX-AppImage-Version=1.0\n",
        encoding="utf-8",
    )
    (root / "probe.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32">'
        '<rect width="32" height="32"/></svg>',
        encoding="utf-8",
    )
    shutil.copyfile(true, root / "AppRun")
    squashfs = tmp_path / "payload"
    subprocess.run(
        [mksquashfs, str(root), str(squashfs), "-noappend", "-processors", "1", "-quiet"],
        check=True,
        timeout=30,
    )
    elf = Path(true).read_bytes()
    payload = elf[:8] + b"AI\x02" + elf[11:] + squashfs.read_bytes()
    release_asset = asset(
        "Gear-CLI-Probe-x86_64.AppImage",
        len(payload),
        "sha256:" + hashlib.sha256(payload).hexdigest(),
    )
    release = Release("v1.0", False, (release_asset,))
    plan = InstallPlan(
        Repository("example", "project"),
        release,
        release_asset,
        "x86_64",
        release_asset.name,
        False,
    )
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, stream=httpx.ByteStream(payload))
        )
    ) as client:
        result = execute_install(real_backend, client, plan, lambda _: None, lambda _: None)

    assert result.path.startswith(str(tmp_path) + "/")
    assert result.desktop_id
    desktop_file = next(tmp_path.rglob(result.desktop_id))
    assert desktop_file.is_file()
    assert result.manager == "GithubUpdater" and not result.embedded_source
    assert result.current_version == "1.0"
    real_backend.remove(result)
    assert real_backend.installed() == []
    assert not desktop_file.exists()
