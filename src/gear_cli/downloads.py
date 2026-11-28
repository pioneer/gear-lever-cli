"""Stream and inspect AppImages without running them."""

import hashlib
import re
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from .errors import GearError, GitHubError
from .github import ATTEMPTS, RETRYABLE
from .models import Asset
from .platforms import ELF_ARCH

DOWNLOAD_HOSTS = {
    "github.com",
    "release-assets.githubusercontent.com",
    "objects.githubusercontent.com",
    "github-releases.githubusercontent.com",
}
DIGEST = re.compile(r"sha256:([0-9a-f]{64})", re.I | re.ASCII)


class RetryDownload(Exception):
    pass


def _download_url(value: str) -> httpx.URL:
    try:
        url = httpx.URL(value)
    except httpx.InvalidURL:
        raise GitHubError("GitHub returned an invalid asset URL.") from None
    if (
        url.scheme != "https"
        or url.host not in DOWNLOAD_HOSTS
        or url.port not in (None, 443)
        or url.userinfo
    ):
        raise GitHubError("GitHub returned an untrusted asset URL or redirect.")
    return url


def _stream(
    http: httpx.Client,
    asset: Asset,
    path: Path,
    progress: Callable[[int], None],
) -> str:
    url = _download_url(asset.url)
    for _ in range(6):
        request = http.build_request("GET", url, headers={"Accept-Encoding": "identity"})
        # The asset is public. Keep credentials off all download requests.
        for header in ("Authorization", "Cookie"):
            request.headers.pop(header, None)
        response = http.send(request, stream=True, follow_redirects=False, auth=None)
        try:
            if response.has_redirect_location:
                try:
                    destination = url.join(response.headers["location"])
                except httpx.InvalidURL:
                    raise GitHubError("GitHub returned an invalid download redirect.") from None
                url = _download_url(str(destination))
                continue
            if response.status_code in RETRYABLE:
                raise RetryDownload(f"GitHub asset download returned HTTP {response.status_code}.")
            if response.status_code != 200:
                raise GitHubError(f"GitHub asset download failed (HTTP {response.status_code}).")
            digest = hashlib.sha256()
            size = 0
            progress(0)
            with path.open("wb") as file:
                for chunk in response.iter_raw():
                    size += len(chunk)
                    if size > asset.size:
                        raise GearError("The download exceeded GitHub's published asset size.")
                    digest.update(chunk)
                    file.write(chunk)
                    progress(size)
            if size != asset.size:
                raise RetryDownload("The download ended before the published asset size.")
            return digest.hexdigest()
        finally:
            response.close()
    raise GitHubError("The download exceeded GitHub's redirect limit.")


def download(
    http: httpx.Client,
    asset: Asset,
    path: Path,
    progress: Callable[[int], None],
) -> tuple[str, bool]:
    expected = DIGEST.fullmatch(asset.digest or "")
    if asset.digest and asset.digest.lower().startswith("sha256:") and not expected:
        raise GearError("GitHub published a malformed SHA-256 digest.")
    completed = False
    try:
        for attempt in range(ATTEMPTS):
            try:
                digest = _stream(http, asset, path, progress)
                if expected and digest != expected[1].lower():
                    raise GearError("Downloaded bytes failed GitHub's published SHA-256 check.")
                completed = True
                return digest, expected is not None
            except (httpx.TransportError, RetryDownload) as exc:
                if attempt == ATTEMPTS - 1:
                    detail = (
                        str(exc)
                        if isinstance(exc, RetryDownload)
                        else "Network transfer interrupted."
                    )
                    raise GitHubError(f"{detail} Download failed after three attempts.") from None
                time.sleep(0.25 * 2**attempt)
            except httpx.HTTPError:
                raise GitHubError("Could not request the asset from GitHub.") from None
            except OSError as exc:
                raise GearError(f"Could not write the staged download ({exc.strerror}).") from exc
        raise AssertionError("Download retry loop exhausted")
    finally:
        if not completed:
            path.unlink(missing_ok=True)


def validate_appimage(path: Path, architecture: str) -> None:
    with path.open("rb") as file:
        header = file.read(64)
        if (
            len(header) < 52
            or header[:4] != b"\x7fELF"
            or header[8:11]
            not in (
                b"AI\x01",
                b"AI\x02",
            )
        ):
            raise GearError("The download does not have a valid ELF AppImage header.")
        elf_class, encoding, ident_version = header[4:7]
        if elf_class not in (1, 2) or encoding not in (1, 2) or ident_version != 1:
            raise GearError("The download has an invalid ELF class, encoding, or version.")
        endian = "little" if encoding == 1 else "big"
        machine = int.from_bytes(header[18:20], endian)
        if (elf_class, machine) != ELF_ARCH[architecture] or (
            endian != ("big" if architecture == "s390x" else "little")
        ):
            raise GearError(f"The AppImage ELF architecture is incompatible with {architecture}.")
        if header[10] == 1:
            file.seek(0x8001)
            valid_payload = file.read(5) == b"CD001"
        else:
            elf_bits = 64 if elf_class == 2 else 32
            if elf_bits == 64 and len(header) < 64:
                raise GearError("The AppImage has a truncated ELF header.")
            offset_start, offset_end = (40, 48) if elf_bits == 64 else (32, 36)
            section_start = 58 if elf_bits == 64 else 46
            offset = int.from_bytes(header[offset_start:offset_end], endian)
            size = int.from_bytes(header[section_start : section_start + 2], endian)
            count = int.from_bytes(header[section_start + 2 : section_start + 4], endian)
            end = offset + size * count
            payload = b""
            if end < path.stat().st_size:
                file.seek(end)
                payload = file.read(6)
            valid_payload = (
                offset > 0
                and size > 0
                and count > 0
                and (payload.startswith(b"hsqs") or payload == b"DWARFS")
            )
        if not valid_payload:
            raise GearError("The AppImage filesystem signature is missing or unsupported.")


def file_digest(path: str | Path) -> str:
    with Path(path).open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()
