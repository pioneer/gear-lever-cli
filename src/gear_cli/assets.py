import re
from fnmatch import fnmatchcase

from .errors import InputError
from .models import Asset, Release
from .platforms import filename_architectures

AUXILIARY = re.compile(
    r"(?<![a-z0-9])(?:delta|zsync|checksums?|sha(?:1|256|512)|sig(?:nature)?|patch)"
    r"(?![a-z0-9])",
    re.I | re.ASCII,
)


def is_appimage(name: str) -> bool:
    return (
        name.lower().endswith(".appimage")
        and len(name) > len(".appimage")
        and "/" not in name
        and "\\" not in name
        and name.isprintable()
        and not AUXILIARY.search(name)
    )


def compatible(name: str, architecture: str) -> bool:
    labels = filename_architectures(name)
    return not labels or labels == {architecture}


def candidates(release: Release, architecture: str, glob: str | None = None) -> list[Asset]:
    matches = [
        asset
        for asset in release.assets
        if asset.uploaded
        and is_appimage(asset.name)
        and compatible(asset.name, architecture)
        and (glob is None or fnmatchcase(asset.name, glob))
    ]
    if glob is not None:
        return matches
    labelled = [asset for asset in matches if filename_architectures(asset.name)]
    return labelled or matches


def no_asset(release: Release, architecture: str, glob: str | None) -> InputError:
    names = ", ".join(
        asset.name for asset in release.assets if asset.uploaded and is_appimage(asset.name)
    )
    pattern = f" matching {glob!r}" if glob else ""
    return InputError(
        f"Release {release.tag} has no compatible {architecture} AppImage{pattern}. "
        f"Published AppImages: {names or 'none'}."
    )
