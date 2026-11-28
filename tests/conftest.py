from pathlib import Path

import pytest

from gear_cli.models import Asset, InstalledApp


@pytest.fixture(autouse=True)
def no_token(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)


def asset(name: str, size: int = 100, digest: str | None = None) -> Asset:
    return Asset(
        name, f"https://github.com/example/project/releases/download/v1/{name}", size, digest
    )


def installed(path: str | Path, **fields) -> InstalledApp:
    defaults = {
        "name": "Example (1.2.3)",
        "desktop_id": "example.desktop",
        "current_version": "1.2.3",
        "available_version": None,
        "download_size": None,
        "manager": None,
        "embedded_source": False,
        "running": False,
    }
    return InstalledApp(path=str(path), **(defaults | fields))


@pytest.fixture
def appimage_bytes():
    def build(machine=62, filesystem=b"hsqs", image_type=2):
        header = bytearray(64)
        header[:11] = b"\x7fELF\x02\x01\x01\x00AI" + bytes([image_type])
        header[18:20] = machine.to_bytes(2, "little")
        header[40] = 64
        header[58] = 64
        header[60] = 1
        return bytes(header) + bytes(64) + filesystem + b"fixture content"

    return build
