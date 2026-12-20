# Yaru Glass 2.4.1

## What changed

- Replace the experimental transparent GNOME Overview background with a
  separately rendered, softly blurred wallpaper synchronized with the selected
  image and monitor layout.
- Style app-grid folders with the selected light/dark foreground and glass
  surface colors rather than Yaru's inherited dark-gray fill and light text.
  Hover, focus, active, selected and insensitive states follow the same palette.
- Make application tiles transparent and improve folder navigation arrows.
- Temporarily disable Blur my Shell's Overview blur while managing the cached
  backdrop, restoring its prior value conditionally on deactivation or uninstall.
- Accept Blur my Shell 80 on GNOME 46 and 50 and select approved extensions for
  the installed GNOME version.
- Wrap long wallpaper paths in Settings.

## Validation evidence and limits

- The owner manually accepted the GNOME 46 Overview and folder appearance and
  confirmed an automatic wallpaper change on the laptop.
- The earlier local full suite ran 226 tests with one Files rendering failure;
  that result predates the final changes. Current automated checks are reported
  separately by GitHub Actions; no current local test run is claimed.
- Monitor-layout changes and the Overview changes on GNOME 50 were not checked.
  Rendering on other hardware and wallpaper brightness remains unverified.
- Logo Menu remains omitted on GNOME 50; this release does not change or make a
  new compatibility claim for that extension.
- `MANUAL.html` was regenerated after `python3-markdown` became available.

## Distribution

The theme package uses curated repository profiles, without capturing live
desktop settings. The package checksum verifies archive integrity, not publisher
identity. Historical release archives remain unchanged.
