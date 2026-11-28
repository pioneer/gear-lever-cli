from dataclasses import replace
from fnmatch import fnmatchcase

import pytest
from conftest import asset

from gear_cli.assets import candidates, is_appimage
from gear_cli.errors import InputError
from gear_cli.models import Release
from gear_cli.patterns import infer_pattern, validate_pattern
from gear_cli.platforms import filename_architectures, host_architecture


@pytest.mark.parametrize(
    ("machine", "arch"),
    [
        ("AMD64", "x86_64"),
        ("x64", "x86_64"),
        ("aarch64", "aarch64"),
        ("arm64", "aarch64"),
        ("armv7l", "armv7l"),
    ],
)
def test_host_aliases(machine, arch):
    assert host_architecture(machine) == arch


def test_unknown_and_mixed_architecture():
    with pytest.raises(InputError, match="Unsupported"):
        host_architecture("unknown")
    assert filename_architectures("Example-aarch64_x86-64.AppImage") == {"x86_64", "aarch64"}
    assert filename_architectures("Example-linux-arm-64.AppImage") == {"aarch64"}
    assert filename_architectures("Max64Tool-1.0.AppImage") == set()


@pytest.mark.parametrize(
    "name",
    [
        "Example.AppImage.zsync",
        "Example.AppImage.asc",
        "Example.AppImage.sha256",
        "Example.zip",
        "Example-delta.AppImage",
        "../Example.AppImage",
        "Example\n.AppImage",
    ],
)
def test_exclude_auxiliary_and_unsafe_filenames(name):
    assert not is_appimage(name)


def test_rank_architectures_explicit_override_and_ties():
    generic = asset("Example.AppImage")
    amd = asset("Example_1.2.3_amd64.APPIMAGE")
    x64 = asset("Example-Linux-x64.AppImage")
    arm = asset("Example-aarch64.AppImage")
    old_arm = asset("Example-armv7l.AppImage")
    release = Release("v1.2.3", False, (generic, amd, x64, arm, old_arm))
    assert candidates(release, "x86_64") == [amd, x64]
    assert candidates(release, "aarch64") == [arm]
    assert candidates(release, "armv7l") == [old_arm]
    assert candidates(release, "x86_64", "Example.AppImage") == [generic]
    assert not candidates(release, "x86_64", "*aarch64*")


def test_historical_localsend_pattern_stays_in_family():
    release_history = [
        Release(
            f"v1.{minor}.0",
            False,
            (
                asset(f"LocalSend-1.{minor}.0-linux-x86-64.AppImage"),
                asset(f"LocalSend-1.{minor}.0-linux-x86-64.AppImage.zsync"),
                asset(f"LocalSend-1.{minor}.0-linux-arm-64.deb"),
            ),
        )
        for minor in (19, 18, 17)
    ]
    latest, *older = release_history
    selected = latest.assets[0]
    pattern = infer_pattern(latest.tag, selected.name)
    assert fnmatchcase("LocalSend-2.20.1-linux-x86-64.AppImage", pattern)
    assert not fnmatchcase("LocalSend-1.20.0-beta-linux-x86-64.AppImage", pattern)
    assert not fnmatchcase("LocalSend-1.20.0-linux-aarch64.AppImage", pattern)
    assert validate_pattern(pattern, latest, selected, [latest], older, "x86_64", automatic=True)


def test_version_before_extension_and_literal_glob_characters():
    assert infer_pattern("v1.2.3", "Example-1.2.3.AppImage") == (
        "Example-[0-9].[0-9].[0-9].AppImage"
    )
    pattern = infer_pattern("v1", "Example [?]*.AppImage")
    assert fnmatchcase("Example [?]*.AppImage", pattern)
    assert not fnmatchcase("Example [x]y.AppImage", pattern)


@pytest.mark.parametrize(
    "conflict",
    [
        "Example-x64.AppImage",
        "Example-aarch64.AppImage",
        "Example-delta.AppImage",
    ],
)
def test_pattern_matching_all_assets_rejects_conflicts(conflict):
    selected = asset("Example-x86_64.AppImage")
    current = Release("v1", False, (selected,))
    previous = Release("v0", False, (selected, asset(conflict)))
    with pytest.raises(InputError, match="conflicting or incompatible"):
        validate_pattern(
            "Example-*.AppImage",
            current,
            selected,
            [current],
            [previous],
            "x86_64",
            automatic=False,
        )


def test_pattern_requires_current_target_and_reports_missing_history():
    selected = asset("Example.AppImage")
    current = Release("v1", False, (selected,))
    assert not validate_pattern(
        selected.name, current, selected, [current], [], "x86_64", automatic=True
    )
    with pytest.raises(InputError, match="cannot match"):
        validate_pattern(
            selected.name,
            current,
            selected,
            [Release("v2", False, ())],
            [],
            "x86_64",
            automatic=True,
        )


def test_unfinished_upload_cannot_be_selected_and_still_conflicts():
    available = asset("Example-x64.AppImage")
    unfinished = replace(asset("Example-qt-x64.AppImage"), uploaded=False)
    release = Release("v1", False, (available, unfinished))
    assert candidates(release, "x86_64") == [available]
    with pytest.raises(InputError, match="conflicting"):
        validate_pattern(
            "Example-*.AppImage", release, available, [release], [], "x86_64", automatic=False
        )
