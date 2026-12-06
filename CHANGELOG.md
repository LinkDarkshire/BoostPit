# Changelog

BoostPit counts versions 0.x until 1.0.0. 1.0.0 is released once all must requirements
are met and accepted. The CrossPatch tags 1.1.x stay in the repository as history; they
are not BoostPit releases and the update check ignores them.

## 0.1.0 - unreleased

First BoostPit version, based on the CrossPatch 1.1.5 code base.

- Version scheme 0.x until 1.0 (ADR-056); `boostpit.__version__` is the only place
  that holds the version literal.
- Update check counts only BoostPit releases: a release needs a package asset named
  `BoostPit-<version>-x86_64.AppImage` (Linux) or `BoostPit-<version>-windows*.zip`
  (Windows). Old CrossPatch releases without such an asset are ignored.
- Version comparison handles 0.x (`0.10.0` is newer than `0.9.1`) and cuts pre-release
  suffixes such as `-beta` or `-rc1` before comparing.
- User-Agent is `BoostPit/0.1.0 (+https://github.com/LinkDarkshire/BoostPit)`.
