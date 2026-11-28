from dataclasses import dataclass


@dataclass(frozen=True)
class Repository:
    owner: str
    name: str

    def __str__(self) -> str:
        return f"{self.owner}/{self.name}"


@dataclass(frozen=True)
class Asset:
    name: str
    url: str
    size: int
    digest: str | None = None
    uploaded: bool = True


@dataclass(frozen=True)
class Release:
    tag: str
    prerelease: bool
    assets: tuple[Asset, ...]


@dataclass(frozen=True)
class InstalledApp:
    name: str
    path: str
    desktop_id: str | None
    current_version: str | None
    available_version: str | None
    download_size: int | None
    manager: str | None
    embedded_source: bool
    running: bool | None


@dataclass(frozen=True)
class InstallPlan:
    repository: Repository
    release: Release
    asset: Asset
    architecture: str
    pattern: str
    prereleases: bool
