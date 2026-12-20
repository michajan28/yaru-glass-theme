# Yaru Glass 2.4.2

## What changed

- Replace the dark, clipped Shell modal-dialog shadow with a subtler compact
  shadow and space around the surface.
- Restore a matching outer shadow to Shell popup menus, including Quick Settings.
- Disable gradients on these surfaces to avoid the square shadow halo.

## Validation evidence and limits

- An isolated headless Mutter/St regression checks shadow opacity, size,
  margins and gradient for light and dark Frost, Crystal and Solid variants.
- The full local suite passed 234 tests after the desktop was unlocked.
- The owner confirmed the Quick Settings and end-session dialog shadows on
  GNOME 46 after a Shell theme reload. GNOME 50 has not been visually checked.
- Logo Menu remains omitted on GNOME 50; no new compatibility claim is made.

## Distribution

The theme package uses curated repository profiles, without capturing live
desktop settings. Its checksum verifies archive integrity, not publisher identity.
