# Asset licenses

Every file under `src/crosspatch/assets/` is listed here (checked by `tests/unit/test_assets.py`).

| File | Origin | License |
|---|---|---|
| `LICENSES.md` | This list | GPL-3.0-only |
| `icons/*.svg` (38 icons) | Own work, drawn for this project (24x24 grid, stroke 2, currentColor) | GPL-3.0-only |
| `logo/crosspatch-mark.svg`, `logo/crosspatch-mark-small.svg` | Own work (gear with speed chevrons), drawn for this project | GPL-3.0-only |
| `logo/crosspatch-wordmark.svg` | Own work, hand-built letterforms (no font data, no third-party outlines) | GPL-3.0-only |
| `logo/boostpit-wordmark.svg`, `logo/boostpit-logo.svg` | Own work, BoostPit wordmark from hand-built letterforms (no font data, no third-party outlines, no Exo 2 contours); the logo combines it with the gear mark | GPL-3.0-only |
| `fonts/Exo2-*.ttf`, `fonts/OFL-Exo2.txt` | Exo 2 by Natanael Gama, fetched at build time via `packaging/fetch_third_party.py` (not in the repository) | SIL OFL 1.1 |
| `fonts/Inter-*.ttf`, `fonts/OFL-Inter.txt` | Inter by Rasmus Andersson, fetched at build time via `packaging/fetch_third_party.py` (not in the repository) | SIL OFL 1.1 |
| `UnRAR.exe` | RARLAB (unrar command line tool), fetched by the Windows build, not in the repository | RARLAB UnRAR license (freeware for extraction, no re-creation of the RAR compression algorithm) |
| (build output) PNG/ICO | Generated at build time into `build/icons` by `packaging/icons/render_icons.py`, not committed | GPL-3.0-only |

The icons and the logo contain no SEGA or Sonic Team material, no GameBanana
material and no third-party icon sets.
