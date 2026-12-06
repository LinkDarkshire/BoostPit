<p align="center">
  <img src=".github/assets/banner.svg" alt="BoostPit - Mod Manager for Sonic Racing CrossWorlds" width="720">
</p>

<p align="center">
  <img alt="License: GPL-3.0" src="https://img.shields.io/badge/license-GPL--3.0-blue">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776AB">
  <img alt="Platform: Linux tested, Windows untested" src="https://img.shields.io/badge/platform-Linux%20(tested)%20%7C%20Windows%20(untested)-lightgrey">
  <img alt="Version 0.1.0" src="https://img.shields.io/badge/version-0.1.0-informational">
  <img alt="Status: pre-release" src="https://img.shields.io/badge/status-pre--release-orange">
</p>

# BoostPit

BoostPit is a mod manager for **Sonic Racing CrossWorlds**, written in Python 3.11+ with PySide6 (Qt) and developed Linux-first. It finds the Steam installation of the game, keeps your mods in a folder of your own, lets you switch them on and off in profiles, installs them from GameBanana (including 1-Click links) and starts the game.

BoostPit is an independent continuation of [CrossPatch](https://github.com/nockcs/CrossPatch) (see [Credits](#based-on-crosspatch-by-nockcs)).

> **Pre-release, version 0.1.0.** There is no GitHub release and no binary package yet. BoostPit has to be [built and started from source](#installation-from-source). Until 1.0 the version number stays at 0.x and things may change.

## Screenshots

All screenshots show BoostPit running against a throw-away dummy game folder with made-up mods and placeholder images (no real mods, no game graphics).

**QML interface** (new, opt-in via `BOOSTPIT_UI=qml`), card view and list view:

![Installed mods, card view (QML interface)](.github/assets/screenshots/qml-installed-grid.png)

![Installed mods, list view (QML interface)](.github/assets/screenshots/qml-installed-list.png)

**Legacy interface** (the current default, derived from CrossPatch):

![Installed mods (legacy interface)](.github/assets/screenshots/legacy-installed.png)

## Features

Only what exists in the code today is listed here. See the [roadmap](#roadmap) for what is still missing.

**Game and folders**
- Automatic detection of the game in Steam: native Steam, Flatpak Steam, Snap Steam and additional Steam libraries (for example on an SD card or a second drive). Steam Deck is supported in Desktop Mode (measured, see [Performance](#performance-and-steam-deck)).
- If nothing is found, you choose the game folder by hand. On first start you also choose a mods folder; it must be separate from the game folder, and the dialog can create a new folder for you.
- Existing CrossPatch data (settings, profiles) is taken over once on first start.

**Managing installed mods**
- Pak mods and UE4SS mods (script and logic mods; the type comes from `info.json`, default `pak`).
- Enable and disable mods, change their order (drag and drop), keep several **profiles** (add, rename, delete), then apply the result to the game folder with *Apply* or *Save & Launch*. BoostPit copies the enabled mods into the game's mod folders; the mods folder itself stays as it is.
- Per mod: edit name, author, version and page (`info.json`), open the folder, configure mods that offer options, view the contents of a `.pak`, delete.
- QML interface: category chips, type filter, card view and list view.
- Launch the game from BoostPit.
- Conflict detection between mods and the pak contents view use a separate parser (see [Pak parser](#optional-pak-parser-conflict-detection)). Without it BoostPit still works and says so in the status bar.

**Getting mods**
- GameBanana browser: Mods, Sounds and WiPs, search, sorting and paging. The browser needs no GameBanana account; there is no login in BoostPit.
- **1-Click install**: the GameBanana 1-Click button installs a mod through BoostPit. On Linux the handler is registered through a `.desktop` file by the QML interface; on Windows it is registered in the registry by the legacy interface (untested). The URL scheme is still `crosspatch:` because that is what GameBanana delivers.
- Archives: `.zip` and `.7z` are handled internally. `.rar` needs an external tool (`unrar`, `unar`, 7-Zip or `bsdtar`) on your `PATH`.
- Update check for installed GameBanana mods and for BoostPit itself (GitHub releases of this repository). Both can be turned off, see [Privacy](#privacy).

**Not implemented yet** (so do not look for it): Nexus Mods, character filter, detail page, download queue, watchlist, home page, roster, performance profiles, the settings page of the QML interface. Details in the [roadmap](#roadmap).

## Platform support

| Platform | Status |
|---|---|
| Linux (Fedora, KDE Plasma, Wayland and XWayland, Python 3.12) | ✅ tested |
| Steam Deck (SteamOS, Desktop Mode, running from source) | ⚠️ performance measurements only (source mode, on battery); not a full functional test |
| Windows 10/11 | ⚠️ untested – written to be compatible, but not verified |

BoostPit is written to run on Windows and Linux, but only the Linux system above is actually tested. Windows parts that may be affected:

- Steam detection through the registry and library paths with drive letters or UNC paths
- 1-Click handler registration in the Windows registry and the `"%1"` argument hand-over
- The Windows self-updater
- File locking and atomic replace (`os.replace`) on files held by virus scanners or open programs, reserved names (`CON`, `NUL`), paths longer than 260 characters
- Single-instance forwarding through named pipes
- `UnRAR.exe` / `7z.exe` lookup and the `.exe` form of the pak parser
- Application data under `%APPDATA%` and portable mode
- Qt plugins, fonts and icons (ICO, SVG) of a Windows build
- Behaviour that depends on file permissions or symlinks/junctions

Feedback from Windows is very welcome: please open an [issue](https://github.com/LinkDarkshire/BoostPit/issues) with what worked and what did not.

## Installation (from source)

There is no installer, AppImage or other binary yet. You need Python 3.11 or newer and git. Python 3.12 is the tested version. Very new interpreters (for example 3.15) may lack wheels for some dependencies (`py7zr` needs compiled helpers); use 3.12 if the install fails.

Linux (bash):

```bash
git clone https://github.com/LinkDarkshire/BoostPit.git
cd BoostPit
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/python packaging/fetch_third_party.py --platform linux   # fonts (Inter, Exo 2), checked by SHA-256
BOOSTPIT_UI=qml .venv/bin/python -m boostpit                       # QML interface; leave out BOOSTPIT_UI for the legacy one
```

Windows (PowerShell), untested:

```powershell
git clone https://github.com/LinkDarkshire/BoostPit.git
cd BoostPit
py -3.12 -m venv .venv
.venv\Scripts\pip install -e .
.venv\Scripts\python packaging\fetch_third_party.py --platform windows
$env:BOOSTPIT_UI = "qml"; .venv\Scripts\python -m boostpit
```

The `boostpit` command in the virtual environment starts the same program as `python -m boostpit`. The font download step is optional for a first try; without the fonts the interface falls back to system fonts.

### Which interface starts?

| `BOOSTPIT_UI` | Interface |
|---|---|
| not set (default) | **Legacy** interface (Qt Widgets, derived from CrossPatch): installed mods, a GameBanana browser, settings tab |
| `qml` | **QML** interface ("Dark Racing Neon"): installed mods with cards or list, browser, but **no settings page yet** (the tab says so) |

The QML interface is still opt-in because it does not yet do everything the legacy one does. Settings such as game folder, mods folder, profile management and log output are only in the legacy interface for now.

### Optional: pak parser (conflict detection)

Conflict detection and "View pak contents" use a small .NET 8 program (`tools/BoostPitParser`, based on CUE4Parse). Build it once with the .NET 8 SDK installed:

```bash
packaging/build_parser.sh self-contained linux-x64
```

BoostPit finds it in the default output folder (or via `BOOSTPIT_PARSER=/path/to/parser`). Without it, everything else works.

## Usage

**First run.** BoostPit looks for the game in your Steam libraries. If it finds one installation it uses it; with several it asks; if it finds none you pick the folder. Then you choose (or create) your mods folder. The mods folder is yours: put one folder per mod into it.

**Mod folder layout.** Each mod is a folder with its files and an optional `info.json`:

```json
{
  "name": "My Mod",
  "version": "1.0",
  "author": "Example Author",
  "mod_page": "https://gamebanana.com/mods/12345",
  "mod_type": "pak"
}
```

`mod_type` is `pak` (default), `ue4ss-script` or `ue4ss-logic`.

**Daily use.** Tick or switch mods on and off, reorder them, choose a profile, then *Apply* (write to the game folder) or *Save & Launch* (apply and start the game).

**1-Click.** On GameBanana, press the 1-Click button of a mod. If BoostPit is registered as the handler for `crosspatch:` links, it opens and installs the mod. On Linux the QML interface registers BoostPit at start, but only if no other program (or only a stale entry) handles these links; a handler of another program is never replaced automatically, and there is no settings button for that yet. The legacy interface does not register the handler on Linux. `BOOSTPIT_NO_URL_HANDLER=1` prevents any registration.

**UE4SS mods under Proton.** UE4SS needs the Steam launch option `WINEDLLOVERRIDES="dwmapi=n,b" %command%`. BoostPit does not set it for you.

**Where data lives.** On Linux: `~/.config/BoostPit/config.json` (settings and profiles), cache and logs under the usual XDG folders. `BOOSTPIT_PORTABLE=1` keeps everything next to the program.

## Performance and Steam Deck

BoostPit tries to stay light: the interface does not run endless animations or timers while idle, and thumbnails are loaded only for visible cards. The following are single measurements, not guarantees, taken with the QML interface and a throw-away set of mods:

| System | Mods | Warm start | Memory (RSS, idle) | CPU idle |
|---|---|---|---|---|
| Steam Deck, Desktop Mode, from source, on battery | 100 | 1.81 s | 330 MB | 0.53 % |
| Fedora desktop, KDE Wayland / XWayland, from source | 100 | about 0.6 s | 287–328 MB | about 0 % |
| Same desktop, legacy interface | 100 | 0.22 s | 125–130 MB | about 0 % |

On the Steam Deck, 200 mods in the QML list scrolled with a 95th-percentile frame time of 26.8 ms and no UI stall above 200 ms. The memory goal of 250 MB for the QML interface is **not** met yet; the legacy interface is much smaller. Measurements from a packaged release, on mains power, are still to come.

Selectable **performance profiles (Light / Balanced / Full)** are planned but **not implemented**. Today you can set `BOOSTPIT_REDUCED_MOTION=1` to reduce animations in the QML interface.

## Privacy

No account, no tracking, no telemetry. BoostPit only talks to `gamebanana.com` (browsing and downloads) and `api.github.com` (update check for BoostPit). Set `BOOSTPIT_DISABLE_UPDATES=1` to disable update checks, or use the setting `check_app_updates` in `config.json`. See [PRIVACY.md](PRIVACY.md).

## Roadmap

Planned versions; the contents can still change. 1.0 is reached when all *must* requirements are met.

| Version | Planned |
|---|---|
| **0.1** (now) | Current state: game detection, installed mods with profiles, GameBanana browser and 1-Click, legacy and QML interface. Build from source only. |
| **0.2** | Character filter, detail page with changelog and statistics, full-screen gallery, watchlist, download queue, game-update detection, Nexus Mods as a second source |
| **0.3** | Home start page, roster (skins per character), update center, "Find the faulty mod", audio preview, comparison view |
| **1.0** | All must requirements met |

Notes:

- **Nexus Mods** is planned for 0.2 as a read-only source for browsing. It is not implemented. It depends on Nexus accepting the application and is entered with an API key in the settings; it will not be published without that approval.
- **GameBanana login** is not planned. BoostPit uses GameBanana's public data only.
- Performance profiles (Light / Balanced / Full), the settings page of the QML interface and packaging (AppImage) are planned but not assigned to a version yet.

## FAQ and troubleshooting

**The game is not found.** Choose the game folder by hand in the first-run dialog or later in the settings of the legacy interface. It is the folder `SonicRacingCrossWorlds` in `steamapps/common`.

**"Conflict detection unavailable" / "pak parser was not found".** The optional pak parser is not built. See [Optional: pak parser](#optional-pak-parser-conflict-detection).

**`.rar` mods do not install.** Install `unrar` (for example `sudo dnf install unrar` or `sudo apt install unrar`) or one of `unar`, 7-Zip, `bsdtar`.

**The install fails with a build error for `inflate64` or `pybcj`.** Your Python is too new for the prebuilt wheels. Use Python 3.12.

**The 1-Click button opens nothing.** Start BoostPit once with the QML interface (`BOOSTPIT_UI=qml`) so that it registers itself on Linux, and check that `BOOSTPIT_NO_URL_HANDLER` is not set. If another program already handles `crosspatch:` links, BoostPit does not replace it.

**The browser says "You are offline".** BoostPit cannot reach GameBanana. Managing installed mods works offline.

**The settings page of the QML interface is empty.** That is expected in 0.1; use the legacy interface (leave out `BOOSTPIT_UI`) for settings.

## Contributing

Bug reports, Windows test reports and pull requests are welcome at [github.com/LinkDarkshire/BoostPit](https://github.com/LinkDarkshire/BoostPit). Development setup:

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check src
.venv/bin/mypy
```

Code conventions: Python 3.11+, `src/` layout, `pathlib`, UTF-8, ruff and mypy as configured in `pyproject.toml`, and English docstrings with the sections `Function`, `Description`, `Args`, `Returns` (and `Raises` where it applies). The test suite is not part of this repository yet.

## Based on CrossPatch by nockcs

BoostPit started as a fork of [CrossPatch](https://github.com/nockcs/CrossPatch) by nockcs (GPL-3.0) and keeps its license and history. It is now an independent continuation: a large part of the code has been rewritten (project layout, QML interface, game detection for Linux and Steam Deck, browser, installer and archive handling, updater). Thanks to NockCS and RED1 for the original program. CrossPatch's original notice applies: parts of the code were written with the help of AI, and the same is true for BoostPit.

## License

[GPL-3.0](LICENSE). Fonts (Inter, Exo 2) are under the SIL Open Font License and are fetched at build time; the icons and logo in `src/boostpit/assets` are original work of this project (see `src/boostpit/assets/LICENSES.md`).

## Disclaimer

BoostPit is a fan-made tool. It is not affiliated with, endorsed by or connected to SEGA or Sonic Team. *Sonic Racing CrossWorlds*, *Sonic* and all related names and trademarks belong to their respective owners. Use mods at your own risk.
