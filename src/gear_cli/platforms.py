import platform
import re

from .errors import InputError

ARCH_ALIASES = {
    "x86_64": ("x86_64", "x86-64", "x86.64", "amd64", "x64"),
    "aarch64": ("aarch64", "arm64", "arm-64", "arm_64", "arm64v8"),
    "armv7l": ("armv7l", "armv7", "armhf", "arm32v7"),
    "i686": ("i386", "i486", "i586", "i686", "x86", "x86-32", "ia32", "386"),
    "riscv64": ("riscv64",),
    "ppc64le": ("ppc64le", "powerpc64le"),
    "s390x": ("s390x",),
    "other-arm": ("arm", "arm32", "armv6", "armv6l", "aarch32"),
}
ELF_ARCH = {
    "x86_64": (2, 62),
    "aarch64": (2, 183),
    "armv7l": (1, 40),
    "i686": (1, 3),
    "riscv64": (2, 243),
    "ppc64le": (2, 21),
    "s390x": (2, 22),
}
ALIASES = {alias: key for key, values in ARCH_ALIASES.items() for alias in values}
LABELS = re.compile(
    r"(?<![a-z0-9])(?:"
    + "|".join(re.escape(alias) for alias in sorted(ALIASES, key=len, reverse=True))
    + r")(?![a-z0-9])",
    re.IGNORECASE | re.ASCII,
)


def host_architecture(machine: str | None = None) -> str:
    machine = (machine or platform.machine()).lower()
    architecture = ALIASES.get(machine)
    if architecture not in ELF_ARCH:
        raise InputError(f"Unsupported Linux CPU architecture: {machine!r}.")
    return architecture


def filename_architectures(name: str) -> set[str]:
    return {ALIASES[label.group().lower()] for label in LABELS.finditer(name)}
