"""Render a static Overview wallpaper and manage its Blur my Shell setting."""
import fcntl
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

from gi.repository import Gio, GLib

from theme_settings import CONFIG_DIR, atomic_write
import managed_glass
import operation_lock

CACHE = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "yaru-glass/overview"
MANIFEST = CACHE / "current.json"
BACKUP = CONFIG_DIR / "overview-blur-backup.json"
LIGHT = "Yaru-Glass"
DARK = "Yaru-Glass-dark"
OVERVIEW_KEY = "overview/blur"


class RetryUpdate(RuntimeError):
    pass


def css_rule():
    if not MANIFEST.exists():
        return ""
    data = json.loads(MANIFEST.read_text())
    if not isinstance(data, dict) or set(data) != {"image"}:
        raise ValueError(f"Invalid Overview wallpaper record: {MANIFEST}")
    name = data["image"]
    if not isinstance(name, str) or not re.fullmatch(r"wallpaper-[0-9a-f]{24}\.png", name):
        raise ValueError(f"Invalid Overview wallpaper image in {MANIFEST}")
    image = CACHE / name
    if not image.is_file():
        raise FileNotFoundError(f"Overview wallpaper image is missing: {image}")
    return ('\n#overviewGroup {\n'
            '  background-color: #222222;\n'
            f'  background-image: url("{image.as_uri()}");\n'
            '  background-size: cover;\n'
            '}\n')


def monitors():
    connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    state = connection.call_sync(
        "org.gnome.Mutter.DisplayConfig", "/org/gnome/Mutter/DisplayConfig",
        "org.gnome.Mutter.DisplayConfig", "GetCurrentState", None, None,
        Gio.DBusCallFlags.NONE, 5000, None,
    ).unpack()
    physical = {tuple(item[0]): item[1] for item in state[1]}
    logical_mode = state[3].get("layout-mode") == 1
    result = []
    for x, y, scale, transform, _primary, outputs, _properties in state[2]:
        if not outputs or scale <= 0:
            raise ValueError("Invalid GNOME monitor layout.")
        modes = physical.get(tuple(outputs[0]), ())
        current = [mode for mode in modes if mode[-1].get("is-current")]
        if len(current) != 1:
            raise ValueError("Could not determine the current monitor resolution.")
        width, height = current[0][1:3]
        if transform in (1, 3, 5, 7):
            width, height = height, width
        if logical_mode:
            width, height = round(width / scale), round(height / scale)
        if width <= 0 or height <= 0:
            raise ValueError("Invalid GNOME monitor size.")
        result.append((x, y, width, height))
    if not result:
        raise ValueError("No active monitors available for the Overview wallpaper.")
    return result


def snapshot():
    interface = Gio.Settings.new("org.gnome.desktop.interface")
    background = Gio.Settings.new("org.gnome.desktop.background")
    theme = interface.get_string("gtk-theme")
    if theme not in (LIGHT, DARK):
        return None
    key = "picture-uri-dark" if interface.get_string("color-scheme") == "prefer-dark" else "picture-uri"
    uri = background.get_string(key)
    option = background.get_string("picture-options")
    image = None
    info = None
    if option != "none":
        path = Gio.File.new_for_uri(uri).get_path()
        if path is None:
            raise ValueError("Overview wallpaper requires a local image file.")
        image = Path(path)
        info = image.stat()
    return {
        "theme": theme,
        "uri": uri,
        "path": str(image) if image is not None else None,
        "mtime": info.st_mtime_ns if info is not None else None,
        "size": info.st_size if info is not None else None,
        "option": option,
        "color": background.get_string("primary-color"),
        "secondary_color": background.get_string("secondary-color"),
        "shading": background.get_string("color-shading-type"),
        "monitors": monitors(),
    }


def parse_color(value):
    if re.fullmatch(r"#[0-9a-fA-F]{9}|#[0-9a-fA-F]{12}", value):
        digits = (len(value) - 1) // 3
        maximum = (1 << (4 * digits)) - 1
        return tuple(round(int(value[1 + i * digits:1 + (i + 1) * digits], 16) * 255 / maximum)
                     for i in range(3))
    from PIL import ImageColor
    return ImageColor.getrgb(value)[:3]


def render(data):
    from PIL import Image, ImageFilter, ImageOps

    layout = data["monitors"]
    left = min(x for x, _y, _w, _h in layout)
    top = min(y for _x, y, _w, _h in layout)
    right = max(x + w for x, _y, w, _h in layout)
    bottom = max(y + h for _x, y, _w, h in layout)
    if (right - left) * (bottom - top) > 100_000_000:
        raise ValueError("Monitor layout is too large for the Overview wallpaper.")
    option = data["option"]
    if option not in {"zoom", "scaled", "stretched", "centered", "wallpaper", "spanned", "none"}:
        raise ValueError(f"Unsupported wallpaper placement: {option}")
    color = parse_color(data["color"])
    secondary = parse_color(data["secondary_color"])
    shading = data["shading"]
    if shading not in {"solid", "horizontal", "vertical"}:
        raise ValueError(f"Unsupported wallpaper shading: {shading}")

    def background(size):
        if shading == "solid":
            return Image.new("RGB", size, color)
        length = size[0] if shading == "horizontal" else size[1]
        ramp = Image.new("RGB", (length, 1) if shading == "horizontal" else (1, length))
        ramp.putdata([tuple(round(a + (b - a) * index / max(length - 1, 1))
                            for a, b in zip(color, secondary)) for index in range(length)])
        return ramp.resize(size)

    canvas = Image.new("RGB", (right - left, bottom - top), color)
    source = None
    if option != "none":
        with Image.open(data["path"]) as original:
            source = ImageOps.exif_transpose(original).convert("RGBA")
    if option == "spanned":
        canvas = background(canvas.size)
        image = ImageOps.fit(source, canvas.size, method=Image.Resampling.LANCZOS)
        canvas.paste(image, (0, 0), image)
    else:
        for x, y, width, height in layout:
            surface = background((width, height))
            if option == "zoom":
                image = ImageOps.fit(source, surface.size, method=Image.Resampling.LANCZOS)
                surface.paste(image, (0, 0), image)
            elif option == "stretched":
                image = source.resize(surface.size, Image.Resampling.LANCZOS)
                surface.paste(image, (0, 0), image)
            elif option == "wallpaper":
                for tile_y in range(0, height, source.height):
                    for tile_x in range(0, width, source.width):
                        surface.paste(source, (tile_x, tile_y), source)
            elif option in {"scaled", "centered"}:
                image = (ImageOps.contain(source, surface.size, Image.Resampling.LANCZOS)
                         if option == "scaled" else source)
                surface.paste(image, ((width - image.width) // 2, (height - image.height) // 2), image)
            canvas.paste(surface, (x - left, y - top))
    return canvas.filter(ImageFilter.GaussianBlur(radius=12))


def read_backup():
    if not BACKUP.exists():
        return None
    data = json.loads(BACKUP.read_text())
    if (not isinstance(data, dict) or set(data) != {"original"}
            or data["original"] not in (None, "true", "false")):
        raise ValueError(f"Invalid Overview blur restoration record: {BACKUP}")
    return data


def disable_overview_blur():
    current = managed_glass.read_key(OVERVIEW_KEY)
    backup = read_backup()
    if backup is not None:
        if current != "false":
            raise ValueError("Blur my Shell Overview blur was changed externally; leaving it unchanged.")
        return False
    if current == "false":
        return False
    atomic_write(BACKUP, json.dumps({"original": current}) + "\n")
    try:
        managed_glass.write_key(OVERVIEW_KEY, "false")
    except managed_glass.ERRORS as error:
        try:
            if managed_glass.read_key(OVERVIEW_KEY) == "false":
                managed_glass.write_key(OVERVIEW_KEY, current)
        except managed_glass.ERRORS as rollback:
            raise RuntimeError(
                f"Could not disable Overview blur: {error}; "
                f"restoration failed, backup retained: {rollback}"
            ) from error
        BACKUP.unlink()
        raise
    return True


def restore():
    backup = read_backup()
    if backup is None:
        return
    if managed_glass.read_key(OVERVIEW_KEY) == "false":
        managed_glass.write_key(OVERVIEW_KEY, backup["original"])
    BACKUP.unlink()


def remove_cache():
    if not CACHE.exists():
        return
    with (CACHE / "refresh.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        MANIFEST.unlink(missing_ok=True)
        for image in CACHE.glob("wallpaper-*.png"):
            if re.fullmatch(r"wallpaper-[0-9a-f]{24}\.png", image.name):
                image.unlink()


def refresh():
    CACHE.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (CACHE / "refresh.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        refresh_locked()


def refresh_locked():
    data = snapshot()
    if data is None:
        return
    digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:24]
    image = CACHE / f"wallpaper-{digest}.png"
    image_cached = image.exists()
    if not image_cached:
        rendered = render(data)
        fd, filename = tempfile.mkstemp(prefix=".wallpaper-", suffix=".png", dir=CACHE)
        os.close(fd)
        temporary = Path(filename)
        try:
            rendered.save(temporary, format="PNG")
            temporary.replace(image)
        finally:
            temporary.unlink(missing_ok=True)

    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "scripts"))
    import build

    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with operation_lock.locked(), (CONFIG_DIR / "build.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = snapshot()
        if current is None:
            return
        if current != data:
            raise RetryUpdate("Wallpaper or monitor layout changed while rendering.")
        before_manifest = MANIFEST.read_bytes() if MANIFEST.exists() else None
        desired_manifest = json.dumps({"image": image.name}) + "\n"
        previous = {}
        for variant in build.VARIANTS:
            path = build.THEMES_DIR / variant["name"] / "gnome-shell/gnome-shell.css"
            previous[path] = path.read_bytes()
        rule = ('background-image: url("' + image.as_uri() + '");').encode()
        read_backup()
        if (before_manifest == desired_manifest.encode()
                and managed_glass.read_key(OVERVIEW_KEY) == "false"
                and all(rule in content for content in previous.values())):
            if not image_cached and not build.reload_shell_theme():
                raise RuntimeError("Yaru Glass Shell theme is not active; Overview was not reloaded.")
            return
        newly_owned = False
        try:
            newly_owned = disable_overview_blur()
            atomic_write(MANIFEST, desired_manifest)
            settings = build.load_settings()
            for variant in build.VARIANTS:
                build.build_shell(variant, build.THEMES_DIR / variant["name"],
                                  settings["transparency"], css_only=True,
                                  glass_mode=settings["glass_mode"], solid=settings["solid"],
                                  readability_boost=settings["readability_boost"],
                                  overview_css=css_rule())
            if not build.reload_shell_theme():
                raise RuntimeError("Yaru Glass Shell theme is not active; Overview was not reloaded.")
        except (*managed_glass.ERRORS, RuntimeError) as error:
            errors = []
            for path, content in previous.items():
                try:
                    atomic_write(path, content)
                except OSError as rollback:
                    errors.append(str(rollback))
            try:
                if before_manifest is None:
                    MANIFEST.unlink(missing_ok=True)
                else:
                    atomic_write(MANIFEST, before_manifest)
            except OSError as rollback:
                errors.append(str(rollback))
            if newly_owned:
                try:
                    restore()
                except (*managed_glass.ERRORS, RuntimeError) as rollback:
                    errors.append(str(rollback))
            try:
                build.reload_shell_theme()
            except (*managed_glass.ERRORS, RuntimeError) as rollback:
                errors.append(str(rollback))
            suffix = "; restoration errors: " + "; ".join(errors) if errors else "; previous appearance restored"
            raise RuntimeError(f"Overview wallpaper update failed: {error}{suffix}") from error
        previous_name = None
        if before_manifest is not None:
            try:
                record = json.loads(before_manifest)
                previous_name = record.get("image") if isinstance(record, dict) else None
            except ValueError as error:
                print(f"yaru-glass-overview: invalid previous cache record: {error}", file=sys.stderr)
        for old_image in CACHE.glob("wallpaper-*.png"):
            if (old_image.name not in {image.name, previous_name}
                    and re.fullmatch(r"wallpaper-[0-9a-f]{24}\.png", old_image.name)):
                try:
                    old_image.unlink()
                except OSError as error:
                    print(f"yaru-glass-overview: could not remove old cache: {error}", file=sys.stderr)


if __name__ == "__main__":
    try:
        refresh()
    except (operation_lock.BusyError, RetryUpdate) as error:
        print(f"yaru-glass-overview: {error}", file=sys.stderr)
        sys.exit(75)
    except (*managed_glass.ERRORS, ImportError, RuntimeError) as error:
        print(f"yaru-glass-overview: {error}", file=sys.stderr)
        sys.exit(1)
