import io
import json
import os
import runpy
import sys
import subprocess
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src/yaru_glass"))

import extension_compatibility as compatibility


def setUpModule():
    state = tempfile.TemporaryDirectory(prefix="yaru-extension-state-")
    unittest.addModuleCleanup(state.cleanup)
    environment = patch.dict(os.environ, {"XDG_STATE_HOME": state.name})
    environment.start()
    unittest.addModuleCleanup(environment.stop)


def schema_xml(schema_id, keys):
    key_nodes = "".join(f'<key name="{key}" type="s"/>' for key in sorted(keys))
    return f'<schemalist><schema id="{schema_id}">{key_nodes}</schema></schemalist>'


def package_query(version):
    """Fake the installed package version while keeping real dpkg comparisons."""
    run = subprocess.run

    def fake(command, **kwargs):
        if command[0] == "dpkg-query":
            return subprocess.CompletedProcess(command, 0, version, "")
        return run(command, **kwargs)

    return fake


class ExtensionCompatibilityTests(unittest.TestCase):
    def test_exact_release_candidates_are_pinned_per_shell(self):
        self.assertEqual(
            compatibility.RELEASES["46"]["blur-my-shell@aunetx"],
            {"version": 80, "version_tag": "80151"},
        )
        self.assertEqual(
            compatibility.RELEASES["46"]["just-perfection-desktop@just-perfection"],
            {"version": 38, "version_tag": "79677"},
        )
        self.assertEqual(
            compatibility.RELEASES["50"]["just-perfection-desktop@just-perfection"],
            {"version": 38, "version_tag": "79677"},
        )
        self.assertEqual(
            compatibility.RELEASES["50"]["user-theme@gnome-shell-extensions.gcampax.github.com"],
            {"version": 79, "version_tag": "75092"},
        )
        self.assertNotIn("logomenu@aryan_k", compatibility.RELEASES["50"])
        self.assertEqual(compatibility.UBUNTU_RELEASES["50"]["packages"][
            "ubuntu-dock@ubuntu.com"
        ], ("gnome-shell-ubuntu-extensions", "50.26.04.8ubuntu"))

    def test_policy_uuid_enumeration_is_complete_and_excludes_gnome50_logo_menu(self):
        self.assertEqual(
            compatibility.policy_extension_uuids("46"),
            (
                "user-theme@gnome-shell-extensions.gcampax.github.com",
                "blur-my-shell@aunetx",
                "just-perfection-desktop@just-perfection",
                "auto-theme-switcher@amritashan.github.io",
                "logomenu@aryan_k",
                "ubuntu-dock@ubuntu.com",
                "ubuntu-appindicators@ubuntu.com",
            ),
        )
        self.assertEqual(
            compatibility.policy_extension_uuids("50"),
            (
                "user-theme@gnome-shell-extensions.gcampax.github.com",
                "blur-my-shell@aunetx",
                "just-perfection-desktop@just-perfection",
                "auto-theme-switcher@amritashan.github.io",
                "ubuntu-dock@ubuntu.com",
                "ubuntu-appindicators@ubuntu.com",
            ),
        )
        with self.assertRaisesRegex(
            compatibility.ExtensionCompatibilityError, "no exact Yaru Glass extension policy",
        ):
            compatibility.policy_extension_uuids("49")

    def test_metadata_requires_uuid_minimum_version_and_shell(self):
        metadata = {
            "uuid": "blur-my-shell@aunetx",
            "version": 77,
            "shell-version": ["46", "47", "48", "49", "50", "51"],
        }
        compatibility.validate_extension_metadata(
            "blur-my-shell@aunetx", metadata, "46",
        )
        compatibility.validate_extension_metadata(
            "blur-my-shell@aunetx", {**metadata, "version": 81}, "46",
        )
        for field, value, message in (
            ("uuid", "other@example", "UUID"),
            ("version", 76, "requires version 77 or newer"),
            ("shell-version", ["50"], "does not declare GNOME Shell 46"),
        ):
            with self.subTest(field=field), self.assertRaisesRegex(
                compatibility.ExtensionCompatibilityError, message,
            ):
                compatibility.validate_extension_metadata(
                    "blur-my-shell@aunetx", {**metadata, field: value}, "46",
                )

    def test_running_extension_api_checks_version_and_active_state(self):
        compatibility.validate_running_extension(
            "blur-my-shell@aunetx",
            {"uuid": "blur-my-shell@aunetx", "version": 77, "state": 1},
            "50",
        )
        compatibility.validate_running_extension(
            "blur-my-shell@aunetx",
            {"uuid": "blur-my-shell@aunetx", "version": 81.0, "state": 1},
            "46",
        )
        with self.assertRaisesRegex(compatibility.ExtensionCompatibilityError, "77 or newer"):
            compatibility.validate_running_extension(
                "blur-my-shell@aunetx", {"version": 76}, "50",
            )
        with self.assertRaisesRegex(compatibility.ExtensionCompatibilityError, "not active"):
            compatibility.validate_running_extension(
                "blur-my-shell@aunetx", {"version": 77, "state": 2}, "50",
            )
        with self.assertRaisesRegex(compatibility.ExtensionCompatibilityError, "Logo Menu"):
            compatibility.validate_running_extension(
                "logomenu@aryan_k", {"version": 45}, "50",
            )

    def test_ubuntu_extension_accepts_newer_but_not_older_distro_package(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            extension = root / "system" / "ubuntu-dock@ubuntu.com"
            extension.mkdir(parents=True)
            (extension / "metadata.json").write_text(json.dumps({
                "uuid": "ubuntu-dock@ubuntu.com",
                "version": 105,
                "shell-version": ["45", "46", "47", "48", "49", "50"],
            }))
            with patch.object(compatibility, "USER_EXTENSIONS", root / "user"), \
                 patch.object(compatibility, "SYSTEM_EXTENSIONS", root / "system"):
                for version in ("50.26.04.8ubuntu", "50.26.04.10ubuntu"):
                    with patch.object(compatibility.subprocess, "run",
                                      side_effect=package_query(version)):
                        self.assertEqual(
                            compatibility.validate_ubuntu_extension("ubuntu-dock@ubuntu.com", "50"),
                            extension,
                        )
                with patch.object(compatibility.subprocess, "run",
                                  side_effect=package_query("50.26.04.7ubuntu")):
                    with self.assertRaisesRegex(
                        compatibility.ExtensionCompatibilityError, "8ubuntu or newer",
                    ):
                        compatibility.validate_ubuntu_extension("ubuntu-dock@ubuntu.com", "50")

    def test_running_ubuntu_extensions_check_minimum_package_and_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            system_extensions = root / "system"
            for uuid, version in (
                ("ubuntu-dock@ubuntu.com", 105),
                ("ubuntu-appindicators@ubuntu.com", None),
            ):
                extension = system_extensions / uuid
                extension.mkdir(parents=True)
                metadata = {
                    "uuid": uuid,
                    "shell-version": ["45", "46", "47", "48", "49", "50"],
                }
                if version is not None:
                    metadata["version"] = version
                (extension / "metadata.json").write_text(json.dumps(metadata))

            with patch.object(compatibility, "USER_EXTENSIONS", root / "user"), \
                 patch.object(compatibility, "SYSTEM_EXTENSIONS", system_extensions), \
                 patch.object(compatibility.subprocess, "run",
                              side_effect=package_query("50.26.04.8ubuntu")):
                compatibility.validate_running_extension(
                    "ubuntu-dock@ubuntu.com",
                    {"uuid": "ubuntu-dock@ubuntu.com", "version": 105, "state": 1},
                    "50",
                )
                compatibility.validate_running_extension(
                    "ubuntu-appindicators@ubuntu.com",
                    {"uuid": "ubuntu-appindicators@ubuntu.com", "state": 1},
                    "50",
                )
                with self.assertRaisesRegex(
                    compatibility.ExtensionCompatibilityError, "requires 105 or newer",
                ):
                    compatibility.validate_running_extension(
                        "ubuntu-dock@ubuntu.com",
                        {"version": 104, "state": 1},
                        "50",
                    )
                with self.assertRaisesRegex(
                    compatibility.ExtensionCompatibilityError, "not active",
                ):
                    compatibility.validate_running_extension(
                        "ubuntu-appindicators@ubuntu.com",
                        {"state": 2},
                        "50",
                    )

    def test_newest_release_is_used_with_fallback_to_tested(self):
        installer = runpy.run_path(str(ROOT / "bin/install-extensions.py"), run_name="installer_test")
        uuid = "blur-my-shell@aunetx"

        def archive(version, complete=True):
            contents = io.BytesIO()
            with zipfile.ZipFile(contents, "w") as package:
                package.writestr("metadata.json", json.dumps({
                    "uuid": uuid,
                    "version": version,
                    "shell-version": ["46", "50"],
                    "settings-schema": "org.gnome.shell.extensions.blur-my-shell",
                }))
                for schema_id, keys in compatibility.REQUIRED_SCHEMA_KEYS[uuid].items():
                    package.writestr(
                        f"schemas/{schema_id}.gschema.xml",
                        schema_xml(schema_id, keys if complete else set()),
                    )
            return contents.getvalue()

        lookup = json.dumps({"shell_version_map": {"46": {"pk": 999, "version": 81}}}).encode()
        for newest, expected in (
            (archive(81), 81),
            (archive(81, complete=False), 80),
            (None, 80),
        ):
            def open_url(request, timeout, newest=newest):
                url = request.full_url
                if "extension-info" in url:
                    if newest is None:
                        raise urllib.error.URLError("offline")
                    return io.BytesIO(lookup)
                return io.BytesIO(newest if url.endswith("=999") else archive(80))

            with self.subTest(expected=expected), \
                 patch.object(installer["urllib"].request, "urlopen", side_effect=open_url), \
                 patch("builtins.print"):
                contents = installer["fetch_release"](uuid, "46")
            with zipfile.ZipFile(io.BytesIO(contents)) as package:
                self.assertEqual(json.loads(package.read("metadata.json"))["version"], expected)

    def test_archive_url_and_metadata_are_checked(self):
        installer = runpy.run_path(str(ROOT / "bin/install-extensions.py"), run_name="installer_test")
        tested = compatibility.RELEASES["46"]["blur-my-shell@aunetx"]
        self.assertEqual(
            installer["release_url"]("blur-my-shell@aunetx", tested),
            "https://extensions.gnome.org/download-extension/"
            "blur-my-shell@aunetx.shell-extension.zip?version_tag=80151",
        )
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as package:
            package.writestr("metadata.json", json.dumps({
                "uuid": "blur-my-shell@aunetx",
                "version": 80,
                "shell-version": ["46", "50"],
                "settings-schema": "org.gnome.shell.extensions.blur-my-shell",
            }))
            for schema_id, keys in compatibility.REQUIRED_SCHEMA_KEYS[
                "blur-my-shell@aunetx"
            ].items():
                package.writestr(
                    f"schemas/{schema_id}.gschema.xml", schema_xml(schema_id, keys),
                )
        archive.seek(0)
        with patch.object(installer["urllib"].request, "urlopen", return_value=archive) as urlopen:
            installer["fetch_archive"]("blur-my-shell@aunetx", "46", tested)

        incomplete = io.BytesIO()
        with zipfile.ZipFile(incomplete, "w") as package:
            package.writestr("metadata.json", json.dumps({
                "uuid": "blur-my-shell@aunetx",
                "version": 80,
                "shell-version": ["46"],
                "settings-schema": "org.gnome.shell.extensions.blur-my-shell",
            }))
            package.writestr(
                "schemas/root.gschema.xml",
                schema_xml("org.gnome.shell.extensions.blur-my-shell", set()),
            )
        incomplete.seek(0)
        with patch.object(installer["urllib"].request, "urlopen", return_value=incomplete):
            with self.assertRaisesRegex(
                compatibility.ExtensionCompatibilityError, "lacks required integration keys",
            ):
                installer["fetch_archive"]("blur-my-shell@aunetx", "46", tested)

    def test_mismatched_existing_extension_is_queued_for_replacement(self):
        installer = runpy.run_path(str(ROOT / "bin/install-extensions.py"), run_name="installer_test")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            extension = root / "user" / "blur-my-shell@aunetx"
            extension.mkdir(parents=True)
            (extension / "metadata.json").write_text(json.dumps({
                "uuid": "blur-my-shell@aunetx",
                "version": 76,
                "shell-version": ["46", "50"],
            }))
            archive = b"validated archive"
            with patch.object(compatibility, "USER_EXTENSIONS", root / "user"), \
                 patch.object(compatibility, "SYSTEM_EXTENSIONS", root / "system"), \
                 patch.dict(installer["prepare_extensions"].__globals__, {
                     "validate_ubuntu_installs": lambda _version: None,
                     "USER_EXTENSIONS": root / "user",
                     "fetch_release": Mock(return_value=archive),
                 }):
                fetch = installer["prepare_extensions"].__globals__["fetch_release"]
                prepared = installer["prepare_extensions"](
                    ["blur-my-shell@aunetx"], "46",
                )
                fetch.assert_called_once_with("blur-my-shell@aunetx", "46")
            self.assertEqual(prepared["blur-my-shell@aunetx"], archive)

    def test_existing_bms_80_is_retained_without_download(self):
        installer = runpy.run_path(str(ROOT / "bin/install-extensions.py"), run_name="installer_test")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            extension = root / "user" / "blur-my-shell@aunetx"
            schemas = extension / "schemas"
            schemas.mkdir(parents=True)
            (extension / "metadata.json").write_text(json.dumps({
                "uuid": "blur-my-shell@aunetx",
                "version": 80,
                "shell-version": ["46", "50"],
                "settings-schema": "org.gnome.shell.extensions.blur-my-shell",
            }))
            for schema_id, keys in compatibility.REQUIRED_SCHEMA_KEYS[
                "blur-my-shell@aunetx"
            ].items():
                (schemas / f"{schema_id}.gschema.xml").write_text(schema_xml(schema_id, keys))
            with patch.object(compatibility, "USER_EXTENSIONS", root / "user"), \
                 patch.object(compatibility, "SYSTEM_EXTENSIONS", root / "system"), \
                 patch.dict(installer["prepare_extensions"].__globals__, {
                     "validate_ubuntu_installs": lambda _version: None,
                     "USER_EXTENSIONS": root / "user",
                     "fetch_release": Mock(),
                 }):
                prepared = installer["prepare_extensions"](["blur-my-shell@aunetx"], "46")
                installer["prepare_extensions"].__globals__["fetch_release"].assert_not_called()
            self.assertIsNone(prepared["blur-my-shell@aunetx"])
            self.assertEqual(json.loads((extension / "metadata.json").read_text())["version"], 80)

    def test_validate_only_leaves_incompatible_extension_unchanged(self):
        installer = runpy.run_path(str(ROOT / "bin/install-extensions.py"), run_name="installer_test")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            extension = root / "user" / "blur-my-shell@aunetx"
            extension.mkdir(parents=True)
            (extension / "metadata.json").write_text(json.dumps({
                "uuid": "blur-my-shell@aunetx",
                "version": 80,
                "shell-version": ["50"],
            }))
            with patch.object(compatibility, "USER_EXTENSIONS", root / "user"), \
                 patch.object(compatibility, "SYSTEM_EXTENSIONS", root / "system"), \
                 patch.dict(installer["prepare_extensions"].__globals__, {
                     "validate_ubuntu_installs": lambda _version: None,
                     "USER_EXTENSIONS": root / "user",
                     "fetch_release": Mock(),
                 }):
                prepared = installer["prepare_extensions"](
                    ["blur-my-shell@aunetx"], "46", validate_only=True,
                )
                installer["prepare_extensions"].__globals__["fetch_release"].assert_not_called()
            self.assertIsNone(prepared["blur-my-shell@aunetx"])
            self.assertEqual(json.loads((extension / "metadata.json").read_text())["version"], 80)

    def test_unavailable_optional_release_is_explicitly_skipped(self):
        installer = runpy.run_path(str(ROOT / "bin/install-extensions.py"), run_name="installer_test")
        with patch.dict(installer["prepare_extensions"].__globals__, {
             "validate_ubuntu_installs": lambda _version: None,
             "installed_extension_path": lambda _uuid: None,
             "fetch_release": Mock(side_effect=urllib.error.URLError("offline")),
        }), \
             patch("builtins.print") as report:
            result = installer["prepare_extensions"](
                ["just-perfection-desktop@just-perfection"], "46",
            )
        self.assertIsNone(result["just-perfection-desktop@just-perfection"])
        self.assertIn("optional integration remains skipped", report.call_args.args[0])

    def test_install_uses_no_force_and_records_user_owned_install(self):
        installer = runpy.run_path(str(ROOT / "bin/install-extensions.py"), run_name="installer_test")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            user_extensions = root / "user"
            with patch.dict(installer["install_prepared"].__globals__, {
                 "USER_EXTENSIONS": user_extensions,
                 "SYSTEM_EXTENSIONS": root / "system",
            }), \
                 patch.object(compatibility, "USER_EXTENSIONS", user_extensions), \
                 patch.object(compatibility, "SYSTEM_EXTENSIONS", root / "system"), \
                 patch.dict("os.environ", {"XDG_CACHE_HOME": str(root / "cache")}):
                def install(command, check):
                    if command[0] == "gnome-extensions":
                        extension = user_extensions / "blur-my-shell@aunetx"
                        (extension / "schemas").mkdir(parents=True)
                        (extension / "metadata.json").write_text(json.dumps({
                            "uuid": "blur-my-shell@aunetx",
                            "version": 77,
                            "shell-version": ["46", "50"],
                            "settings-schema": "org.gnome.shell.extensions.blur-my-shell",
                        }))
                        for schema_id, keys in compatibility.REQUIRED_SCHEMA_KEYS[
                            "blur-my-shell@aunetx"
                        ].items():
                            (extension / "schemas" / f"{schema_id}.gschema.xml").write_text(
                                schema_xml(schema_id, keys),
                            )

                state = root / "state" / "installed.txt"
                with patch.object(installer["subprocess"], "run", side_effect=install) as command:
                    installer["install_prepared"](
                        "blur-my-shell@aunetx", b"archive", "46", state,
                    )
            self.assertNotIn("--force", command.call_args_list[0].args[0])
            self.assertEqual(state.read_text(), "blur-my-shell@aunetx\n")
            self.assertFalse((root / "cache/yaru-glass/extensions").exists() and
                             any((root / "cache/yaru-glass/extensions").iterdir()))

    def test_install_forces_exact_release_over_incompatible_user_copy_without_claiming_ownership(self):
        installer = runpy.run_path(str(ROOT / "bin/install-extensions.py"), run_name="installer_test")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            user_extensions = root / "user"
            extension = user_extensions / "blur-my-shell@aunetx"
            extension.mkdir(parents=True)
            (extension / "metadata.json").write_text(json.dumps({
                "uuid": "blur-my-shell@aunetx",
                "version": 80,
                "shell-version": ["50"],
            }))
            with patch.dict(installer["install_prepared"].__globals__, {
                 "USER_EXTENSIONS": user_extensions,
                 "SYSTEM_EXTENSIONS": root / "system",
            }), \
                 patch.object(compatibility, "USER_EXTENSIONS", user_extensions), \
                 patch.object(compatibility, "SYSTEM_EXTENSIONS", root / "system"), \
                 patch.dict("os.environ", {"XDG_CACHE_HOME": str(root / "cache")}):
                def install(command, check):
                    if command[:3] == ["gnome-extensions", "install", "--force"]:
                        extension = user_extensions / "blur-my-shell@aunetx"
                        schemas = extension / "schemas"
                        schemas.mkdir(exist_ok=True)
                        (extension / "metadata.json").write_text(json.dumps({
                            "uuid": "blur-my-shell@aunetx",
                            "version": 77,
                            "shell-version": ["46", "50"],
                            "settings-schema": "org.gnome.shell.extensions.blur-my-shell",
                        }))
                        for schema_id, keys in compatibility.REQUIRED_SCHEMA_KEYS[
                            "blur-my-shell@aunetx"
                        ].items():
                            (schemas / f"{schema_id}.gschema.xml").write_text(
                                schema_xml(schema_id, keys),
                            )

                state = root / "state" / "installed.txt"
                with patch.object(installer["subprocess"], "run", side_effect=install) as command:
                    requires_relogin = installer["install_prepared"](
                        "blur-my-shell@aunetx", b"archive", "46", state,
                    )
            self.assertIn("--force", command.call_args_list[0].args[0])
            self.assertTrue(requires_relogin)
            self.assertFalse(state.exists())
            self.assertEqual(json.loads((extension / "metadata.json").read_text())["version"], 77)
            self.assertFalse((root / "cache/yaru-glass/extensions").exists() and
                             any((root / "cache/yaru-glass/extensions").iterdir()))

    def test_main_requests_relogin_after_replacing_incompatible_extension(self):
        installer = runpy.run_path(str(ROOT / "bin/install-extensions.py"), run_name="installer_test")
        main_globals = installer["main"].__wrapped__.__globals__
        with patch.dict(main_globals, {
            "running_shell_version": lambda: "46",
            "prepare_extensions": lambda _uuids, _version, validate_only=False: {
                "blur-my-shell@aunetx": b"archive",
            },
            "install_prepared": lambda _uuid, _contents, _version, _state: True,
        }), patch.object(sys, "argv", [
            "install-extensions.py", "/tmp/installed-extensions.txt", "blur-my-shell@aunetx",
        ]):
            self.assertEqual(installer["main"](), 2)

    def test_installer_options_keep_extension_mutations_scoped(self):
        installer = (ROOT / "scripts/install.sh").read_text()
        self.assertIn("--no-extensions) DO_EXT=0 ;;", installer)
        self.assertIn("--theme-only) DO_PROFILE=0 DO_EXT=0 ;;", installer)
        self.assertIn('if [[ $DO_EXT -eq 1 ]]; then', installer)
        self.assertIn("Log out and back in, then rerun this installer", installer)
        self.assertNotIn("dconf write \"$EXT_PATH/auto-theme-switcher/", installer)


if __name__ == "__main__":
    unittest.main()
