# Yaru Glass 2.4.3

## What changed

- Disable the startup Activities overview at login. Just Perfection's default
  `startup-status` overrode the dock's own setting.
- Accept newer compatible extension releases. Downloaded extensions install the
  latest release for the running Shell and fall back to the tested release.
  Ubuntu extension packages are checked against minimum versions.
- Skip reloading the Overview wallpaper when the cached image is unchanged.

## Validation evidence and limits

- The local suite ran 236 tests with one GTK frame-paint timeout in
  `test_files_appearance.py`; all 8 tests in that file passed on one rerun.
- The owner confirmed the login fix on GNOME 46. GNOME 50 has not been visually
  checked.
- Five extensions were downloaded successfully with the new release selection.
- Version and metadata checks cannot detect behavior changes in newer extension
  releases.
- The new minimum-version package path in `install.sh` has not been exercised by
  a real install.
- Logo Menu remains omitted on GNOME 50; no new compatibility claim is made.

## Distribution

The theme package uses curated repository profiles, without capturing live
desktop settings. Its checksum verifies archive integrity, not publisher identity.
