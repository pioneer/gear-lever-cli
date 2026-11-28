# Gear Lever 4.6.2 compatibility

On 28 November 2026, GitHub's latest stable release and Flathub identify 4.6.2. The Flathub manifest builds commit a2917f2adafc78e0478e47d5843de9ede6c1aa3f. The tagged CLI and updater are the compatibility reference. A native 4.6.2 distribution was also examined and exercised.

- [Release](https://github.com/mijorus/gearlever/releases/tag/4.6.2)
- [Official documentation](https://gearlever.mijorus.it/)
- [Tagged CLI](https://github.com/mijorus/gearlever/blob/4.6.2/src/Cli.py)
- [Tagged GitHub updater](https://github.com/mijorus/gearlever/blob/4.6.2/src/models/GithubUpdater.py)
- [Flathub listing](https://flathub.org/apps/it.mijorus.gearlever) and [build manifest](https://github.com/flathub/it.mijorus.gearlever/blob/master/it.mijorus.gearlever.json)

| Public CLI | Verified behavior |
| --- | --- |
| `--help`, `--list-update-managers` | Text capability discovery. Put the operation first. Stable native Gear Lever exposes no CLI version flag. Use Flatpak package metadata where available and check capabilities and schema at runtime. |
| `--integrate PATH --yes --keep-both` | Integrates an absolute local file path without a prompt. Gear Lever installs the file and generates a desktop entry. It can rename the file and move the input. Its output is textual. A path snapshot and byte identity can identify the newly registered copy. The advertised integration `--update-url` is unused in this implementation. |
| `--set-update-source PATH --manager GithubUpdater repo=OWNER/REPO repo_filename=GLOB allow_prereleases=false` | All three keys are required, with boolean values `0`, `1`, `false` or `true`. The setter has no prompt and overwrites the custom source. There is no getter. Exit 0 plus a fresh JSON listing confirms a registered custom GitHub manager. Only the GUI exposes the exact saved options. |
| `--list-installed --json`, `--list-updates --json` | A JSON object with `schema_version: 1` and respectively an `installed` or `updates` array. Rows contain `name`, `path`, `desktop_id`, `current_version`, `available_version`, `download_size`, `manager`, `embedded_source` and `running`. This release always emits null for available version and download size. Update checks can suppress per-app errors, returning a partial or empty list. |
| `--update PATH --yes`, `--update --all --yes` | Applies the installed source. Single-app update does not first check availability. Bulk calls list and rechecks availability. A running application may be skipped with exit 0. A missing manager or declined prompt can also exit 0. Gear CLI uses the structured update list and invokes individual updates so it can report per-app results. |
| `--remove PATH --yes` | Uses the trash. `--delete` and `--remove-all` have destructive semantics and are outside Gear CLI's interface. |

Handled operations normally exit 0. An invalid file, missing installed target, invalid setter arguments, or failed connectivity check can exit 1. Uncaught backend failures can also exit 1. A successful process exit alone is insufficient to verify a mutation. Gear CLI checks public listings and, when applicable, file identity. Gear Lever can omit network and provider failures from otherwise successful update listings.

The updater uses case-sensitive Python filename globs on Linux. It matches against **all** assets in a release, including signatures and non-AppImages. It can choose the first plausible x86 result when multiple assets match, and can fail to choose on ARM. Stable follows GitHub's /releases/latest endpoint. The prerelease switch scans GitHub's default /releases page in order and uses the first release with a matching name, including stable releases. It is an opt-in mixed channel. Specific tags select the initial install only. The upstream updater uses digests or byte size for its update decision and does not order versions semantically.

The Flathub build grants host filesystem and /tmp access, plus network access. Gear CLI stages under /tmp for that backend and checks visibility through Flatpak before integration. Overrides can remove directory access. Gear CLI leaves permissions to the user's Flatpak configuration. Gear Lever can fall back to executing the AppImage runtime if its unsafe extractor is allowed. The default blocks this fallback. Gear CLI checks the setting through GSettings (read-only) before invoking integration or updates.

A native smoke test with an isolated home and XDG directories integrated a generated ELF/SquashFS fixture with desktop metadata and an icon. JSON reported a desktop ID and the renamed installed path, then the custom GitHub manager after the setter ran, then an empty list after removal. A separate live test in an isolated native profile installed LocalSend v1.18.0 from GitHub, verified its GitHub manager and desktop file, found and applied the v1.19.0 update, then removed the app and confirmed both the listing and desktop file were cleared. In a disposable Flathub installation, the same v1.18.0-to-v1.19.0 workflow passed with backend auto-detection and the bulk update command. A fresh Flathub install of the latest release also reported a custom GitHub source, generated a desktop entry, reported no pending update, and removed cleanly. The Flatpak could read the staged file using its standard permissions.

The GUI loads the installed list from the same provider. An already-open Gear Lever window may need reopening because the CLI does not send a UI refresh notification. Graphical launch and desktop menu rendering were not exercised. [Gear Lever window source](https://github.com/mijorus/gearlever/blob/4.6.2/src/GearleverWindow.py)

LocalSend v1.17.0, v1.18.0 and v1.19.0 publish the matching x86-64 AppImage family. Those releases publish an ARM Linux deb and tar archive but no ARM AppImage.

- [LocalSend v1.17.0 assets](https://github.com/localsend/localsend/releases/expanded_assets/v1.17.0)
- [LocalSend v1.18.0 assets](https://github.com/localsend/localsend/releases/expanded_assets/v1.18.0)
- [LocalSend v1.19.0 assets](https://github.com/localsend/localsend/releases/expanded_assets/v1.19.0)

## Upstream improvements

An integration command that returns the installed path and desktop ID as JSON, optionally accepts a source transactionally, and exposes duplicate-conflict policy would remove snapshot inference. A JSON source getter could verify repository, exact pattern and channel after writing. Per-app update outcomes and failures would distinguish an up-to-date app from a failed check. A public version option and a per-invocation safe-extraction flag would make capability and policy checks independent of packaging. Gear CLI uses supported commands in the meantime.
