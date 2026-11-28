import hashlib

import httpx
import pytest
from conftest import asset

from gear_cli import downloads
from gear_cli.downloads import download, validate_appimage
from gear_cli.errors import GearError, GitHubError


def test_github_redirect_digest_and_progress(tmp_path, appimage_bytes):
    payload = appimage_bytes()
    seen = []
    progress = []
    path = tmp_path / "download.AppImage"

    def handler(request):
        seen.append(request.url.host)
        assert "Authorization" not in request.headers
        assert "Cookie" not in request.headers
        if len(seen) == 1:
            return httpx.Response(
                302, headers={"Location": "https://release-assets.githubusercontent.com/object"}
            )
        return httpx.Response(200, stream=httpx.ByteStream(payload))

    digest = hashlib.sha256(payload).hexdigest()
    with httpx.Client(
        transport=httpx.MockTransport(handler),
        headers={"Authorization": "Bearer unit-secret", "Cookie": "private"},
    ) as http:
        assert download(
            http, asset(path.name, len(payload), f"sha256:{digest}"), path, progress.append
        ) == (digest, True)
    assert seen == ["github.com", "release-assets.githubusercontent.com"]
    assert progress == [0, len(payload)]
    assert path.read_bytes() == payload
    validate_appimage(path, "x86_64")


@pytest.mark.parametrize(
    "location",
    [
        "http://github.com/untrusted",
        "https://other.test/untrusted",
        "https://client:private@github.com/untrusted",
    ],
)
def test_redirect_rejected(tmp_path, location):
    with (
        httpx.Client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(302, headers={"Location": location})
            )
        ) as http,
        pytest.raises(GitHubError, match="untrusted"),
    ):
        download(http, asset("App.AppImage"), tmp_path / "asset", lambda _: None)


class Interrupted(httpx.SyncByteStream):
    def __iter__(self):
        yield b"part"
        raise httpx.ReadError("URL with credentials must never reach stdout")


def test_interrupted_transfer_retries_and_deletes_partial(tmp_path, monkeypatch):
    path = tmp_path / "asset"
    monkeypatch.setattr(downloads.time, "sleep", lambda _: None)
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, stream=Interrupted())

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as http,
        pytest.raises(GitHubError, match="after three attempts") as error,
    ):
        download(http, asset("App.AppImage"), path, lambda _: None)
    assert "credentials" not in str(error.value)
    assert len(requests) == 3
    assert not path.exists()


def test_digest_mismatch_and_interrupt_cleanup(tmp_path):
    path = tmp_path / "asset"

    def on_progress(n):
        if n:
            raise KeyboardInterrupt

    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, stream=httpx.ByteStream(b"correct size"))
        )
    ) as http:
        with pytest.raises(GearError, match="SHA-256"):
            download(http, asset("App.AppImage", 12, "sha256:" + "0" * 64), path, lambda _: None)
        assert not path.exists()
        with pytest.raises(KeyboardInterrupt):
            download(http, asset("App.AppImage", 12), path, on_progress)
        assert not path.exists()


def test_rejects_wrong_arch_and_format(tmp_path, appimage_bytes):
    path = tmp_path / "app"
    for payload, error in (
        (appimage_bytes(183), "architecture"),
        (appimage_bytes(filesystem=b"wrong"), "filesystem signature"),
        (b"<html>", "AppImage header"),
    ):
        path.write_bytes(payload)
        with pytest.raises(GearError, match=error):
            validate_appimage(path, "x86_64")
