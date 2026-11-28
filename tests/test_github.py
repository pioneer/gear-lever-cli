import httpx
import pytest

from gear_cli import github as module
from gear_cli.errors import GitHubError, InputError
from gear_cli.github import GitHub, parse_repository
from gear_cli.models import Repository


def release_json(tag="v1.2.3", *, pre=False, draft=False, names=("Example-x86_64.AppImage",)):
    return {
        "tag_name": tag,
        "prerelease": pre,
        "draft": draft,
        "assets": [
            {
                "name": name,
                "size": 200,
                "state": "uploaded",
                "browser_download_url": f"https://github.com/example/project/releases/download/{tag}/{name}",
            }
            for name in names
        ],
    }


@pytest.mark.parametrize(
    "value",
    [
        "github:Example/project",
        "https://github.com/Example/project/",
        "https://github.com/Example/project.git",
        "HTTPS://GITHUB.COM:443/Example/project",
    ],
)
def test_parse_repo(value):
    assert parse_repository(value) == Repository("Example", "project")


@pytest.mark.parametrize(
    "value",
    [
        "example/project",
        "https://github.com.evil/example/project",
        "http://github.com/example/project",
        "https://github.com/example/project/releases",
        "github:example/..",
        "github:user/hi?x=1",
        "https://evil@github.com/example/project",
        "github:user/%2F",
    ],
)
def test_invalid_repo(value):
    with pytest.raises(InputError):
        parse_repository(value)


def test_latest_and_encoded_tag():
    def handler(request):
        suffix = request.url.raw_path.decode().split("/releases/")[1]
        assert suffix in {"latest", "tags/release%2F1%2B2"}
        return httpx.Response(200, json=release_json(suffix))

    repo = Repository("example", "project")
    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        gh = GitHub(http)
        assert gh.latest(repo).assets[0].name == "Example-x86_64.AppImage"
        assert gh.by_tag(repo, "release/1+2").tag == "tags/release%2F1%2B2"


def test_pagination_skips_drafts_and_limits_mixed_channel():
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.params.get("page") == "2":
            return httpx.Response(200, json=[release_json("v1")])
        next_page = '<https://api.github.com/repos/example/project/releases?page=2>; rel="next"'
        return httpx.Response(
            200,
            json=[release_json("draft", draft=True), release_json("beta", pre=True)],
            headers={"Link": next_page},
        )

    repo = Repository("example", "project")
    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        gh = GitHub(http, token="unit-token")
        assert [row.tag for row in gh.releases(repo, first_page_only=True)] == ["beta"]
        assert [row.tag for row in gh.releases(repo)] == ["beta", "v1"]
    assert len(calls) == 3
    assert all(request.headers["Authorization"] == "Bearer unit-token" for request in calls)


@pytest.mark.parametrize(
    "status, headers, expected",
    [
        (404, {}, "could not find"),
        (401, {}, "rejected GITHUB_TOKEN"),
        (429, {"retry-after": "20"}, "Retry in 20 seconds"),
        (403, {"x-ratelimit-remaining": "0"}, "rate limit"),
        (403, {}, "HTTP 403"),
    ],
)
def test_api_error_messages(status, headers, expected):
    with (
        httpx.Client(
            transport=httpx.MockTransport(lambda request: httpx.Response(status, headers=headers))
        ) as http,
        pytest.raises(GitHubError, match=expected),
    ):
        GitHub(http, "unit-secret").latest(Repository("example", "project"))


def test_api_retry_and_untrusted_pagination(monkeypatch):
    monkeypatch.setattr(module.time, "sleep", lambda delay: None)
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ConnectTimeout("fake")
        if len(calls) == 2:
            return httpx.Response(503)
        return httpx.Response(
            200, json=[], headers={"Link": '<https://elsewhere.test/>; rel="next"'}
        )

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as http,
        pytest.raises(GitHubError, match="untrusted pagination"),
    ):
        list(GitHub(http, "unit-secret").releases(Repository("example", "project")))
    assert len(calls) == 3
    assert all(request.url.host == "api.github.com" for request in calls)


def test_private_rejected_and_invalid_json():
    responses = iter(
        [httpx.Response(200, json={"private": True}), httpx.Response(200, text="broken")]
    )
    repo = Repository("example", "project")
    with httpx.Client(transport=httpx.MockTransport(lambda request: next(responses))) as http:
        client = GitHub(http, "unit-secret")
        with pytest.raises(GitHubError, match="public repository"):
            client.require_public(repo)
        with pytest.raises(GitHubError, match="invalid JSON"):
            client.latest(repo)
