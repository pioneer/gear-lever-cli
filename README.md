# Gear CLI

Gear CLI is an independent, open-source command-line frontend for Gear Lever. It finds AppImages on GitHub Releases and hands installation, desktop integration, update sources, updates, and removal to Gear Lever's public CLI. Apps installed through the GUI and through Gear CLI share the same Gear Lever inventory. [Gear Lever documentation](https://gearlever.mijorus.it/)

## Install

Use Linux, Python 3.12 or later, and a Gear Lever build that exposes schema-1 JSON. Gear Lever **4.6.2** is the verified compatibility baseline. The Flathub package is the default when installed. Native packages exposing the same CLI also work.

```sh
flatpak install flathub it.mijorus.gearlever
uv tool install .
# or
pipx install .
```

Run the install commands from a local checkout. To get the source, run `git clone https://github.com/pioneer/gear-lever-cli.git` and enter the `gear-lever-cli` directory. If pipx chooses an older Python, use `pipx install --python python3.12 .`. Select a backend explicitly when both are installed. The selected backend should be the one you use for the Gear Lever GUI.

```sh
gl --backend flatpak list
gl --backend native list
gl --gear-lever /path/to/gearlever list
```

`GEAR_LEVER_EXECUTABLE` also accepts a single executable path. Initialize Gear Lever once through the GUI if your distribution requires first-run setup, and keep the safe extraction preference enabled.

## Quick start

```sh
gl install github:localsend/localsend --dry-run
gl install https://github.com/localsend/localsend
gl list
gl info localsend
gl outdated
gl update --yes
gl remove localsend
```

The LocalSend example applies to x86-64. At the verified release, LocalSend's ARM Linux downloads were deb and tar archives.

## Commands

| Command | Options and behavior |
| --- | --- |
| `gl install REPO` | Accepts `github:OWNER/REPO` or `https://github.com/OWNER/REPO`. `--asset GLOB` selects the downloaded file. `--version TAG` selects the initial release. `--prerelease` allows both stable releases and prereleases. `--update-pattern GLOB` sets the future filename pattern. `--yes` or `-y` skips installation confirmation. `--dry-run` resolves and displays a plan without downloading the asset or invoking Gear Lever. |
| `gl list [--json]` | Shows all installed apps known to Gear Lever, including GUI installations. Runs without querying for updates. |
| `gl info APP [--json]` | Shows an app's path, desktop ID, installed version, running state, and updater type. |
| `gl outdated [--json]` | Lists available updates reported by Gear Lever. |
| `gl update [APP] [--yes]` | Updates one app or every app with a reported update. Running apps are skipped and can be retried after closing them. |
| `gl remove APP [--yes]` | Moves an app to the trash using Gear Lever. |
| `gl --help`, `gl COMMAND --help`, `gl --version` | Shows usage or the Gear CLI version. Global backend options go before the command. |
| `gl --install-completion`, `gl --show-completion` | Installs or prints Typer shell completion. |

`APP` accepts an installed name, desktop ID, filename, or absolute path. Use the full path to resolve ambiguous names. JSON listings use schema version 1 with `installed` or `updates` arrays. `info` uses the same fields in an `app` object. Unknown fields such as upstream available versions or download sizes are emitted as `null`.

Exit codes are 0 for a completed operation or declined confirmation, 1 for local validation or I/O errors and canceled prompts, 2 for invalid or ambiguous input, 3 for backend failures or incomplete updates, 4 for GitHub/API/download transport errors, and 5 for an installation whose result or source could only be partially verified.

### Asset and release selection

Gear CLI prefers filenames explicitly labeled for the host CPU. It checks the downloaded ELF architecture even when a filename has no label. An ambiguous choice requires a narrower `--asset` glob or a selection in a terminal. `--yes` never picks among ties.

```sh
gl install github:owner/repo --asset '*x86_64.AppImage' --version v1.2.3
gl install github:owner/repo --update-pattern 'Example-*-x86_64.AppImage' --yes
```

Quote globs to keep the shell from expanding them. Patterns are case-sensitive. The proposed pattern preserves the filename, variant, architecture and extension, and can replace version digits with digit classes. Gear CLI checks the selected release, Gear Lever's current target release or release window, and up to ten recent published releases in the channel. It rejects observed conflicting matches. Automatic patterns with only one matching release require interactive confirmation or an explicit pattern. A change to filename structure, extension capitalization, version digit widths, or available architecture can require a new pattern. For explicit patterns, retain the variant and architecture in the literal parts of the filename.

Stable follows the repository's GitHub latest release. If that release lacks the desired AppImage, the stable Gear Lever updater cannot fall back to an older release. `--version` selects the initial install and leaves updates enabled. With `--prerelease`, Gear Lever checks the first page of releases for the first matching asset. This channel can include stable releases. Gear Lever may pick a different release based on the pattern and compares bytes or size, without semantic version ordering.

### GitHub authentication

Public assets download without credentials. Set `GITHUB_TOKEN` in the environment to authenticate API requests and increase the metadata request quota. A read-only token is sufficient for public repositories. A token supplied to Gear CLI does not change Gear Lever's update requests. Private release updates are outside the supported workflow.

## Troubleshooting

- If the backend is unavailable or returns invalid JSON, check `flatpak info it.mijorus.gearlever` or run `gearlever --list-installed --json` for your native package. Use a supported build and select the backend used by your GUI. Native Gear Lever 4.6.2 has no public CLI version flag.
- If Flatpak cannot read the staged AppImage, check its access to the private directory Gear CLI creates in `/tmp`. Review overrides if your Gear Lever package cannot read it.
- After a source setup failure, exit 5 includes the known installed path and a retry command when available. In Gear Lever, open that app's Update Source, choose GitHub and enter the proposed repository, pattern, and prerelease preference. Check `gl info APP` for the registered updater. Inspect the existing application before retrying installation.
- If the app is missing from an already-open Gear Lever window, reopen the window to refresh its inventory. For desktop menu or launch problems, check its desktop entry and the AppImage runtime requirements, such as FUSE.
- If you expected an update, Gear Lever 4.6.2 can suppress individual provider failures. Check the app's Update Source in the GUI, including its exact pattern, connectivity and GitHub rate limits. Gear Lever's listing confirms the custom manager type. Exact repository, glob and channel readback is available in the GUI.
- If a copy is already integrated, Gear CLI detects matching bytes in readable managed files. Gear Lever can keep different builds with the same name side by side, and its CLI does not expose repository identity for additional deduplication.

## Development and testing

```sh
uv sync
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv build
```

`uv run invoke check` runs lint, formatting checks, and unit tests. Routine tests use mocks and temporary files. Opt-in tests query a real backend, with an optional isolated native workflow:

```sh
GEAR_CLI_INTEGRATION=native uv run pytest -m integration
GEAR_CLI_INTEGRATION=flatpak uv run pytest -m integration
GEAR_CLI_INTEGRATION=native GEAR_CLI_TEST_NATIVE_INSTALL=1 uv run pytest -m integration
```

The isolated install test requires x86-64, a local `mksquashfs` command and a native Gear Lever build. It creates its own benign fixture and cleans its temporary profile. See the [backend research and upstream gaps](docs/gear-lever-4.6.2.md) for exact Gear Lever commands and verification limits.

## Security and scope

Gear CLI validates public HTTPS download destinations, byte size, the AppImage format and architecture, and GitHub's SHA-256 asset digest when available. A matching digest verifies integrity against GitHub metadata. It does not authenticate the publisher or validate a publisher signature. Gear Lever owns update downloads and validation. Gear CLI requires its safe extractor for installations and updates, uses argument arrays, and runs without root.

Gear CLI uses Gear Lever as the source of truth and leaves its internal storage to Gear Lever. A per-user operation lock serializes Gear CLI changes. The initial release supports GitHub Releases, Linux, and interactive or explicitly confirmed terminal operations. It has no daemon, scheduled updater, or separate app registry.

MIT licensed.
