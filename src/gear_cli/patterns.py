"""Choose and check patterns using Gear Lever's case-sensitive glob semantics."""

import re
from fnmatch import fnmatchcase

from .assets import compatible, is_appimage
from .errors import InputError
from .models import Asset, Release

VERSION = re.compile(r"(?<![A-Za-z0-9])v?(\d+(?:\.\d+){1,3})(?![A-Za-z0-9]|\.\d)", re.ASCII)


def _escape_glob(name: str) -> str:
    return "".join({"[": "[[]", "*": "[*]", "?": "[?]"}.get(char, char) for char in name)


def infer_pattern(tag: str, name: str) -> str:
    """Wildcard only the digits of a version found in both tag and filename."""
    version = VERSION.search(tag)
    if version:
        numeric = version[1]
        instances = list(
            re.finditer(rf"(?<![A-Za-z0-9.])v?({re.escape(numeric)})(?![A-Za-z0-9]|\.\d)", name)
        )
        if len(instances) == 1:
            start, end = instances[0].span(1)
            return (
                _escape_glob(name[:start])
                + numeric.translate({ord(c): "[0-9]" for c in "0123456789"})
                + _escape_glob(name[end:])
            )
    return _escape_glob(name)


def validate_pattern(
    pattern: str,
    selected: Release,
    asset: Asset,
    target_releases: list[Release],
    history: list[Release],
    architecture: str,
    *,
    automatic: bool,
) -> bool:
    """Reject unsafe observed matches, and report whether history confirms the pattern."""
    if not pattern.isprintable() or not pattern.lower().endswith(".appimage"):
        raise InputError("Use an update pattern ending in the literal AppImage extension.")

    matched_tags = set()
    selected_checked = False
    target_found = False
    target_tags = {release.tag for release in target_releases}
    for release in [selected, *target_releases, *history]:
        matches = [item for item in release.assets if fnmatchcase(item.name, pattern)]
        if not matches:
            continue
        if len(matches) != 1 or not (
            matches[0].uploaded
            and is_appimage(matches[0].name)
            and compatible(matches[0].name, architecture)
        ):
            raise InputError(
                f"Update pattern {pattern!r} matches conflicting or incompatible assets "
                f"in {release.tag}. Supply a narrower --update-pattern."
            )
        match = matches[0]
        if release.tag == selected.tag:
            if match.name != asset.name:
                raise InputError("The update pattern selects a different installation asset.")
            selected_checked = True
        if automatic and infer_pattern(release.tag, match.name) != pattern:
            raise InputError(
                f"The inferred pattern matches a differently versioned asset in {release.tag}. "
                "Supply an explicit --update-pattern."
            )
        if release.tag in target_tags:
            target_found = True
        matched_tags.add(release.tag)

    if not selected_checked:
        raise InputError("The update pattern does not match the installation asset.")
    if not target_found:
        raise InputError(
            "The update pattern cannot match the releases Gear Lever checks for this channel. "
            "Choose a release with a compatible future update source or supply --update-pattern."
        )
    return len(matched_tags) >= 2
