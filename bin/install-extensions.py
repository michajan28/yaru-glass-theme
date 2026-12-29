#!/usr/bin/env python3
"""Install the newest compatible GNOME Shell extension releases for this Shell.

usage: install-extensions.py STATE_FILE UUID [UUID ...]
       install-extensions.py --validate-only UUID [UUID ...]
New user-owned installs are recorded in STATE_FILE for uninstall.sh.
Exit status 2 means an incompatible installed copy was replaced and a relogin
is required before the theme installer can finish.
"""
import io
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src/yaru_glass"))
from extension_compatibility import (  # noqa: E402
    UBUNTU_RELEASES,
    USER_EXTENSIONS,
    ExtensionCompatibilityError,
    installed_extension_path,
    read_installed_metadata,
    release_for,
    running_shell_version,
    validate_extension_metadata,
    validate_extension_schemas,
    validate_installed_extension,
    validate_ubuntu_extension,
)
import diagnostics
import companion_extension

EGO = "https://extensions.gnome.org"
REQUIRED_EXTENSIONS = {
    "user-theme@gnome-shell-extensions.gcampax.github.com",
    "blur-my-shell@aunetx",
}


def release_url(uuid: str, release: dict) -> str:
    return (
        f"{EGO}/download-extension/{uuid}.shell-extension.zip"
        f"?version_tag={release['version_tag']}"
    )


def download(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "yaru-glass-installer"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def latest_release(uuid: str, shell_version: str) -> dict | None:
    """Ask extensions.gnome.org for the newest release published for this Shell."""
    try:
        info = json.loads(download(
            f"{EGO}/extension-info/?uuid={uuid}&shell_version={shell_version}"
        ))
        entry = info["shell_version_map"][shell_version]
        return {"version": int(entry["version"]), "version_tag": str(int(entry["pk"]))}
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"  ! {uuid}: cannot look up the newest release ({error})")
        return None


def fetch_release(uuid: str, shell_version: str) -> bytes:
    tested = dict(release_for(uuid, shell_version))
    latest = latest_release(uuid, shell_version)
    if latest is not None and latest["version"] > tested["version"]:
        try:
            return fetch_archive(uuid, shell_version, latest)
        except (OSError, ExtensionCompatibilityError) as error:
            print(
                f"  ! {uuid}: newest release v{latest['version']} is not usable "
                f"({error}); using tested v{tested['version']}"
            )
    return fetch_archive(uuid, shell_version, tested)


def fetch_archive(uuid: str, shell_version: str, release: dict) -> bytes:
    contents = download(release_url(uuid, release))
    try:
        with zipfile.ZipFile(io.BytesIO(contents)) as package:
            metadata = json.loads(package.read("metadata.json"))
            if not isinstance(metadata, dict):
                raise ExtensionCompatibilityError(
                    f"{uuid}: downloaded metadata is not an object"
                )
            validate_extension_metadata(uuid, metadata, shell_version)
            if metadata.get("version") != release["version"]:
                raise ExtensionCompatibilityError(
                    f"{uuid}: downloaded archive does not match the selected release"
                )
            schema_id = metadata.get("settings-schema")
            if not isinstance(schema_id, str) or not schema_id:
                raise ExtensionCompatibilityError(
                    f"{uuid}: release does not declare its settings schema"
                )
            schemas = {
                name: package.read(name)
                for name in package.namelist()
                if name.startswith("schemas/") and name.endswith(".gschema.xml")
            }
            validate_extension_schemas(uuid, metadata, schemas)
    except (KeyError, json.JSONDecodeError, zipfile.BadZipFile) as error:
        raise ExtensionCompatibilityError(
            f"{uuid}: downloaded release archive is malformed: {error}"
        ) from error
    return contents


def validate_existing(
    uuid: str, shell_version: str, *, validate_only: bool = False,
) -> bool:
    user_path = USER_EXTENSIONS / uuid
    if user_path.is_symlink():
        raise ExtensionCompatibilityError(
            f"{uuid}: user extension path is a symlink; refusing to replace it"
        )
    if user_path.exists() and not user_path.is_dir():
        raise ExtensionCompatibilityError(
            f"{uuid}: user extension path is not a directory; refusing to replace it"
        )
    if user_path.is_dir() and not (user_path / "metadata.json").is_file():
        raise ExtensionCompatibilityError(
            f"{uuid}: user extension directory has no metadata.json; refusing to replace it"
        )
    extension_path = installed_extension_path(uuid)
    if extension_path is None:
        return False
    try:
        validate_installed_extension(uuid, shell_version)
    except ExtensionCompatibilityError as error:
        if extension_path == user_path:
            action = "normal installation will replace it"
        else:
            action = "normal installation will install a compatible user copy"
        if validate_only:
            action = "validation-only mode leaves it unchanged"
        print(f"  ! {uuid}: incompatible installed copy ({error}); {action}")
        return False
    _extension_path, metadata = read_installed_metadata(uuid)
    print(f"  ✓ {uuid} v{metadata['version']} (supported installed release)")
    return True


def validate_ubuntu_installs(shell_version: str) -> None:
    for uuid in UBUNTU_RELEASES[shell_version]["packages"]:
        extension_path = validate_ubuntu_extension(uuid, shell_version)
        if extension_path is None:
            print(f"  ! {uuid}: Ubuntu extension unavailable; optional integration remains skipped")
        else:
            print(f"  ✓ {uuid} (Ubuntu distro package release)")


def prepare_extensions(
    uuids: list[str], shell_version: str, *, validate_only: bool = False,
) -> dict[str, bytes | None]:
    """Validate all present extensions and fetch all needed archives before install."""
    validate_ubuntu_installs(shell_version)
    prepared: dict[str, bytes | None] = {}
    for uuid in uuids:
        if uuid == companion_extension.UUID:
            existing = companion_extension.installed(shell_version)
            if existing is None and not validate_only:
                companion_extension.validate_tree(companion_extension.SOURCE, shell_version)
            prepared[uuid] = None
            continue
        release_for(uuid, shell_version)
        existing_path = installed_extension_path(uuid)
        if validate_existing(uuid, shell_version, validate_only=validate_only):
            prepared[uuid] = None
            continue
        if validate_only:
            if existing_path is None:
                print(f"  ! {uuid}: not installed; validation-only mode leaves it skipped")
            prepared[uuid] = None
            continue
        try:
            prepared[uuid] = fetch_release(uuid, shell_version)
        except (OSError, urllib.error.URLError) as error:
            if uuid in REQUIRED_EXTENSIONS:
                raise ExtensionCompatibilityError(
                    f"{uuid}: no GNOME Shell {shell_version} release is available "
                    f"({error}); retry when online or use --no-extensions"
                ) from error
            print(
                f"  ! {uuid}: GNOME Shell {shell_version} release unavailable "
                f"({error}); optional integration remains skipped"
            )
            prepared[uuid] = None
    return prepared


def install_prepared(uuid: str, contents: bytes, shell_version: str, state: Path) -> bool:
    user_path = USER_EXTENSIONS / uuid
    if user_path.is_symlink():
        raise ExtensionCompatibilityError(
            f"{uuid}: user extension path is a symlink; refusing to replace it"
        )
    if user_path.exists() and not user_path.is_dir():
        raise ExtensionCompatibilityError(
            f"{uuid}: user extension path is not a directory; refusing to replace it"
        )
    if user_path.is_dir() and not (user_path / "metadata.json").is_file():
        raise ExtensionCompatibilityError(
            f"{uuid}: user extension directory has no metadata.json; refusing to replace it"
        )

    existing_path = installed_extension_path(uuid)
    requires_relogin = False
    if existing_path is not None:
        try:
            validate_installed_extension(uuid, shell_version)
        except ExtensionCompatibilityError:
            requires_relogin = True
        else:
            print(f"  ✓ {uuid}: compatible release is already installed; keeping it")
            return False
    replacing_user_copy = user_path.is_dir()
    if replacing_user_copy:
        print(f"  ! {uuid}: replacing the incompatible user copy with a compatible release")

    cache_home = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    cache_dir = cache_home / "yaru-glass/extensions"
    cache_dir.mkdir(parents=True, exist_ok=True)
    archive = cache_dir / f"{uuid.replace('@', '_')}-shell{shell_version}.zip"
    archive.write_bytes(contents)
    try:
        command = ["gnome-extensions", "install"]
        if replacing_user_copy:
            command.append("--force")
        command.append(str(archive))
        subprocess.run(command, check=True)
    finally:
        archive.unlink(missing_ok=True)

    extension_path = validate_installed_extension(uuid, shell_version)
    _extension_path, metadata = read_installed_metadata(uuid)
    if extension_path != USER_EXTENSIONS / uuid:
        raise ExtensionCompatibilityError(
            f"{uuid}: new install did not land in the user extension directory"
        )
    schema_dir = extension_path / "schemas"
    if schema_dir.is_dir() and any(schema_dir.glob("*.gschema.xml")):
        if not (schema_dir / "gschemas.compiled").exists():
            subprocess.run(["glib-compile-schemas", str(schema_dir)], check=True)
    if not replacing_user_copy:
        state.parent.mkdir(parents=True, exist_ok=True)
        with state.open("a", encoding="utf-8") as state_file:
            state_file.write(uuid + "\n")
    print(f"  + {uuid} v{metadata['version']} installed for GNOME Shell {shell_version}")
    return requires_relogin


@diagnostics.traced("extensions", "install")
def main() -> int:
    arguments = sys.argv[1:]
    validate_only = bool(arguments and arguments[0] == "--validate-only")
    if validate_only:
        if len(arguments) < 2:
            sys.exit(__doc__)
        state = None
        uuids = arguments[1:]
    else:
        if len(arguments) < 2:
            sys.exit(__doc__)
        state = Path(arguments[0])
        uuids = arguments[1:]

    try:
        shell_version = running_shell_version()
        prepared = prepare_extensions(uuids, shell_version, validate_only=validate_only)
        requires_relogin = False
        if state is not None:
            if companion_extension.UUID in uuids:
                companion_extension.install(shell_version, state)
            for uuid, contents in prepared.items():
                if contents is not None:
                    requires_relogin = (
                        install_prepared(uuid, contents, shell_version, state)
                        or requires_relogin
                    )
    except ExtensionCompatibilityError as error:
        diagnostics.event("extensions", "compatibility", "failure", level="ERROR", error=error)
        sys.exit(f"Extension compatibility error: {error}")
    if requires_relogin:
        print(
            "An incompatible extension was replaced. Log out and back in, then rerun "
            "the installer to activate the new release.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
