"""Public GitHub Release metadata and HTTP policy."""

import os
import re
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from urllib.parse import quote, urlsplit

import httpx

from .errors import GitHubError, InputError
from .models import Asset, Release, Repository

API = "https://api.github.com"
RETRYABLE = {408, 500, 502, 503, 504}
ATTEMPTS = 3
REPO = re.compile(r"([a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?)/([a-z0-9_.-]{1,100})", re.I | re.ASCII)


def parse_repository(value: str) -> Repository:
    value = value.strip()
    remainder = ""
    if value.isprintable() and value.lower().startswith("github:"):
        remainder = value[len("github:") :].removesuffix("/")
    elif value.isprintable():
        try:
            url = urlsplit(value)
        except ValueError:
            url = None
        if (
            url is not None
            and url.scheme == "https"
            and url.netloc.lower() in {"github.com", "github.com:443"}
            and "?" not in value
            and "#" not in value
        ):
            remainder = url.path.removeprefix("/").removesuffix("/")
    match = REPO.fullmatch(remainder)
    if not match or match[2].removesuffix(".git") in {"", ".", ".."}:
        raise InputError("Use github:OWNER/REPO or https://github.com/OWNER/REPO.")
    return Repository(match[1], match[2].removesuffix(".git"))


def rate_limit_error(response: httpx.Response) -> GitHubError:
    hint = ""
    delay = response.headers.get("retry-after", "")
    reset = response.headers.get("x-ratelimit-reset", "")
    if delay.isascii() and delay.isdecimal() and len(delay) <= 8:
        hint = f" Retry in {delay} seconds."
    elif reset.isascii() and reset.isdecimal() and len(reset) <= 10:
        instant = datetime.fromtimestamp(int(reset), UTC)
        hint = f" Reset {instant:%Y-%m-%d %H:%M:%S UTC}."
    return GitHubError(
        "GitHub API rate limit reached."
        + hint
        + " Set GITHUB_TOKEN to use an authenticated quota, or retry later."
    )


def release_from_json(data: dict) -> Release | None:
    try:
        if data["draft"] is True:
            return None
        if (
            type(data["draft"]) is not bool
            or type(data["prerelease"]) is not bool
            or not isinstance(data["tag_name"], str)
            or not data["tag_name"].isprintable()
            or not isinstance(data["assets"], list)
        ):
            raise TypeError
        assets = []
        for row in data["assets"]:
            uploaded = row.get("state", "uploaded") == "uploaded"
            digest = row.get("digest")
            if (
                not isinstance(row["name"], str)
                or not isinstance(row["browser_download_url"], str)
                or type(row["size"]) is not int
                or row["size"] < 0
                or (digest is not None and not isinstance(digest, str))
            ):
                raise TypeError
            assets.append(
                Asset(row["name"], row["browser_download_url"], row["size"], digest, uploaded)
            )
        return Release(data["tag_name"], data["prerelease"], tuple(assets))
    except (AttributeError, KeyError, TypeError) as exc:
        raise GitHubError("GitHub returned invalid release metadata.") from exc


class GitHub:
    def __init__(self, http: httpx.Client, token: str | None = None):
        self.http = http
        self.token = token if token is not None else os.environ.get("GITHUB_TOKEN")

    def _get(self, url: str) -> httpx.Response:
        try:
            parsed = httpx.URL(url)
        except httpx.InvalidURL as exc:
            raise GitHubError("GitHub returned an invalid pagination URL.") from exc
        if (
            parsed.scheme != "https"
            or parsed.host != "api.github.com"
            or parsed.port not in (None, 443)
            or parsed.userinfo
        ):
            raise GitHubError("GitHub returned an untrusted pagination URL.")
        headers = {"Accept": "application/vnd.github+json"}
        if self.token:
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", self.token):
                raise GitHubError("GITHUB_TOKEN contains invalid characters.")
            headers["Authorization"] = f"Bearer {self.token}"
        for attempt in range(ATTEMPTS):
            try:
                response = self.http.get(parsed, headers=headers, follow_redirects=False)
            except httpx.TransportError:
                if attempt == ATTEMPTS - 1:
                    raise GitHubError(
                        "Could not reach GitHub's Releases API after three attempts."
                    ) from None
            except httpx.HTTPError:
                raise GitHubError(
                    "Could not send the GitHub request. Check GITHUB_TOKEN."
                ) from None
            else:
                if response.status_code not in RETRYABLE or attempt == ATTEMPTS - 1:
                    break
            time.sleep(0.25 * 2**attempt)

        status = response.status_code
        if status == 200:
            return response
        if status == 429 or (
            status == 403
            and (
                response.headers.get("x-ratelimit-remaining") == "0"
                or "retry-after" in response.headers
                or "rate limit" in response.text.lower()
            )
        ):
            raise rate_limit_error(response)
        if status == 404:
            raise GitHubError("GitHub could not find the public repository or requested release.")
        if status == 401:
            raise GitHubError("GitHub rejected GITHUB_TOKEN.")
        if response.is_redirect:
            raise GitHubError(
                "GitHub redirected the API request. Use the canonical repository URL."
            )
        raise GitHubError(f"GitHub API request failed (HTTP {status}).")

    @staticmethod
    def _json(response: httpx.Response):
        try:
            return response.json()
        except ValueError:
            raise GitHubError("GitHub returned invalid JSON.") from None

    def require_public(self, repo: Repository) -> None:
        if self.token:
            payload = self._json(self._get(f"{API}/repos/{repo}"))
            if not isinstance(payload, dict) or payload.get("private") is not False:
                raise GitHubError("Gear Lever's GitHub updater requires a public repository.")

    def latest(self, repo: Repository) -> Release:
        return self._single(repo, "latest")

    def by_tag(self, repo: Repository, tag: str) -> Release:
        if tag in {"", ".", ".."} or not tag.isprintable():
            raise InputError("Enter a valid release tag.")
        return self._single(repo, "tags/" + quote(tag, safe=""))

    def _single(self, repo: Repository, endpoint: str) -> Release:
        release = release_from_json(
            self._json(self._get(f"{API}/repos/{repo}/releases/{endpoint}"))
        )
        if release is None:
            raise GitHubError("The requested GitHub release is a draft.")
        return release

    def releases(self, repo: Repository, *, first_page_only: bool = False) -> Iterator[Release]:
        url = f"{API}/repos/{repo}/releases"
        seen = set()
        while url:
            if url in seen:
                raise GitHubError("GitHub repeated a Releases pagination link.")
            seen.add(url)
            response = self._get(url)
            data = self._json(response)
            if not isinstance(data, list):
                raise GitHubError("GitHub returned an invalid Releases page.")
            for row in data:
                if release := release_from_json(row):
                    yield release
            if first_page_only:
                return
            url = response.links.get("next", {}).get("url")
