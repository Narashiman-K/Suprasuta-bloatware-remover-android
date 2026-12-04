"""Automated unit tests for Suprasuta Android Provisioner."""

from __future__ import annotations

import hashlib
import io
import json
import platform
import struct
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from src import (
    APP_COPYRIGHT,
    APP_NAME,
    APP_VERSION,
    bootstrap,
    debloater,
    installer,
    pipeline,
    scanner,
    screen_mirror,
)
from src.adb_client import ADBClient, CommandResult, DeviceInfo

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_TMP = WORKSPACE_ROOT / ".tmp"


class TestCoreProvisioner(unittest.TestCase):
    def setUp(self) -> None:
        WORKSPACE_TMP.mkdir(parents=True, exist_ok=True)

    def test_bootstrap_and_adb_client_use_workspace_paths(self) -> None:
        adb_path = bootstrap.ensure_adb(WORKSPACE_ROOT)
        expected_name = "adb.exe" if platform.system().lower() == "windows" else "adb"
        self.assertEqual(adb_path, WORKSPACE_ROOT / "platform-tools" / expected_name)
        self.assertTrue(adb_path.is_file())
        if platform.system().lower() == "windows":
            self.assertTrue(str(adb_path).upper().startswith("D:"))

        client = ADBClient(workspace_root=WORKSPACE_ROOT)
        self.assertEqual(client.adb_path, adb_path)
        self.assertEqual(
            Path(client.env["ANDROID_USER_HOME"]).resolve(),
            (WORKSPACE_ROOT / ".android").resolve(),
        )
        self.assertEqual(
            Path(client.env["TEMP"]).resolve(),
            (WORKSPACE_ROOT / ".tmp").resolve(),
        )

    def test_debloater_skips_all_protected_packages(self) -> None:
        with tempfile.TemporaryDirectory(dir=WORKSPACE_TMP) as tmpdir:
            tmp = Path(tmpdir)
            profile_path = tmp / "profile.json"
            profile_path.write_text(
                json.dumps(
                    {
                        "name": "Test Profile",
                        "categories": {
                            "bad_mix": [
                                "com.android.systemui",
                                "com.android.settings",
                                "com.android.bluetooth",
                                "com.facebook.katana",
                            ]
                        },
                        "protected": [
                            "com.android.systemui",
                            "com.android.settings",
                            "com.android.bluetooth",
                        ],
                    }
                ),
                encoding="utf-8",
            )

            mock_adb = MagicMock(spec=ADBClient)

            def shell_side_effect(args, serial, timeout=60):
                if args == ["pm", "list", "packages"]:
                    return CommandResult(
                        0,
                        "\n".join(
                            [
                                "package:com.android.systemui",
                                "package:com.android.settings",
                                "package:com.android.bluetooth",
                                "package:com.facebook.katana",
                            ]
                        ),
                        "",
                    )
                if args[:3] == ["pm", "uninstall", "-k"]:
                    return CommandResult(0, "Success", "")
                raise AssertionError(f"Unexpected shell call: {args}")

            mock_adb.shell.side_effect = shell_side_effect

            result = debloater.debloat_device(
                adb=mock_adb,
                serial="TAB001",
                profile_path=profile_path,
                dry_run=False,
                logs_dir=tmp / "logs",
            )

            removed_pkgs = [entry["package"] for entry in result.removed]
            self.assertEqual(removed_pkgs, ["com.facebook.katana"])
            self.assertEqual(
                set(result.skipped_protected),
                {
                    "com.android.systemui",
                    "com.android.settings",
                    "com.android.bluetooth",
                },
            )
            uninstall_calls = [
                call.args[0]
                for call in mock_adb.shell.call_args_list
                if call.args[0][:2] == ["pm", "uninstall"]
            ]
            self.assertEqual(
                uninstall_calls,
                [["pm", "uninstall", "-k", "--user", "0", "com.facebook.katana"]],
            )

    def test_debloater_dry_run_executes_zero_uninstall_commands(self) -> None:
        with tempfile.TemporaryDirectory(dir=WORKSPACE_TMP) as tmpdir:
            tmp = Path(tmpdir)
            profile_path = tmp / "profile.json"
            profile_path.write_text(
                json.dumps(
                    {
                        "name": "Dry Run Profile",
                        "categories": {"google": ["com.google.android.youtube"]},
                        "protected": ["com.android.systemui"],
                    }
                ),
                encoding="utf-8",
            )

            mock_adb = MagicMock(spec=ADBClient)
            mock_adb.shell.return_value = CommandResult(
                0, "package:com.google.android.youtube\npackage:com.android.systemui", ""
            )

            result = debloater.debloat_device(
                adb=mock_adb,
                serial="TAB002",
                profile_path=profile_path,
                dry_run=True,
                logs_dir=tmp / "logs",
            )

            self.assertTrue(result.dry_run)
            self.assertEqual(result.matched, [("com.google.android.youtube", "google")])
            self.assertEqual(result.removed, [])
            self.assertIsNone(result.log_path)
            self.assertEqual(mock_adb.shell.call_count, 1)
            self.assertEqual(
                mock_adb.shell.call_args_list[0].args[0],
                ["pm", "list", "packages"],
            )

    def test_installer_falls_back_when_bypass_flag_unsupported(self) -> None:
        with tempfile.TemporaryDirectory(dir=WORKSPACE_TMP) as tmpdir:
            apk = Path(tmpdir) / "sample.apk"
            apk.write_bytes(b"not-a-real-apk")

            mock_adb = MagicMock(spec=ADBClient)
            mock_adb.run.side_effect = [
                CommandResult(
                    1,
                    "",
                    "adb.exe: unknown option --bypass-low-target-sdk-block",
                ),
                CommandResult(0, "Success", ""),
            ]
            mock_adb.shell.side_effect = [
                CommandResult(0, "", ""),
                CommandResult(
                    255,
                    "",
                    "java.lang.IllegalArgumentException: Unknown permission: android.permission.BLUETOOTH_CONNECT",
                ),
            ]

            res = installer.install_apk(
                adb=mock_adb,
                serial="OLDTAB",
                apk_path=apk,
                permissions=[
                    "android.permission.RECORD_AUDIO",
                    "android.permission.BLUETOOTH_CONNECT",
                ],
                package_name="com.example.suprasuta",
                dry_run=False,
            )

            self.assertTrue(res.installed)
            self.assertTrue(res.used_fallback)
            self.assertEqual(
                mock_adb.run.call_args_list[0].args[0],
                ["install", "-r", "--bypass-low-target-sdk-block", str(apk)],
            )
            self.assertEqual(
                mock_adb.run.call_args_list[1].args[0],
                ["install", "-r", str(apk)],
            )
            self.assertEqual(res.granted_permissions, ["android.permission.RECORD_AUDIO"])
            self.assertEqual(len(res.ignored_permissions), 1)
            self.assertEqual(
                res.ignored_permissions[0]["permission"],
                "android.permission.BLUETOOTH_CONNECT",
            )

    def test_restore_device_reads_log_and_calls_install_existing(self) -> None:
        with tempfile.TemporaryDirectory(dir=WORKSPACE_TMP) as tmpdir:
            logs_dir = Path(tmpdir) / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            log_file = logs_dir / "SER123_removed.json"
            log_file.write_text(
                json.dumps(
                    {
                        "serial": "SER123",
                        "removed": [
                            {"package": "com.facebook.katana", "category": "social"},
                            {"package": "com.google.android.youtube", "category": "google"},
                        ],
                    }
                ),
                encoding="utf-8",
            )

            mock_adb = MagicMock(spec=ADBClient)
            mock_adb.shell.return_value = CommandResult(
                0, "Package com.example installed for user: 0", ""
            )

            res = debloater.restore_device(
                adb=mock_adb,
                serial="SER123",
                dry_run=False,
                logs_dir=logs_dir,
            )

            self.assertEqual(
                res.restored,
                ["com.facebook.katana", "com.google.android.youtube"],
            )
            self.assertEqual(res.failed, [])
            self.assertEqual(
                [call.args[0] for call in mock_adb.shell.call_args_list],
                [
                    ["cmd", "package", "install-existing", "com.facebook.katana"],
                    ["cmd", "package", "install-existing", "com.google.android.youtube"],
                ],
            )

    def test_pipeline_fires_progress_callbacks_in_order(self) -> None:
        with tempfile.TemporaryDirectory(dir=WORKSPACE_TMP) as tmpdir:
            tmp = Path(tmpdir)
            apk = tmp / "app.apk"
            apk.write_bytes(b"apk")
            profile = tmp / "profile.json"
            profile.write_text(
                json.dumps(
                    {
                        "name": "Pipeline Test",
                        "categories": {"google": ["com.google.android.youtube"]},
                        "protected": ["com.android.systemui"],
                    }
                ),
                encoding="utf-8",
            )

            mock_adb = MagicMock(spec=ADBClient)
            mock_adb.list_devices.return_value = [
                DeviceInfo(
                    serial="DEV999",
                    status="device",
                    model="Tab A7",
                    manufacturer="Samsung",
                    android_version="12",
                )
            ]
            mock_adb.shell.side_effect = [
                CommandResult(0, "package:com.google.android.youtube", ""),
                CommandResult(0, "Success", ""),
                CommandResult(0, "", ""),
                CommandResult(0, "", ""),
            ]
            mock_adb.run.return_value = CommandResult(0, "Success", "")

            events = []

            def on_progress(step_name: str, percent: int, message: str) -> None:
                events.append((step_name, percent, message))

            with patch("src.installer.extract_package_name", return_value="com.example.app"):
                res = pipeline.run_provisioning_pipeline(
                    serial="DEV999",
                    apk_path=apk,
                    profile_path=profile,
                    permissions=[
                        "android.permission.RECORD_AUDIO",
                        "android.permission.BLUETOOTH_CONNECT",
                    ],
                    dry_run=False,
                    workspace_root=WORKSPACE_ROOT,
                    progress_callback=on_progress,
                    adb_client=mock_adb,
                )

            self.assertEqual(res.device.serial, "DEV999")
            self.assertEqual(
                [step for step, _, _ in events],
                [
                    "bootstrap",
                    "device_check",
                    "debloat",
                    "debloat",
                    "install_apk",
                    "grant_permissions",
                    "complete",
                ],
            )
            percents = [pct for _, pct, _ in events]
            self.assertEqual(percents, sorted(percents))
            self.assertEqual(percents[-1], 100)

    def test_selected_packages_never_allows_protected_or_unlisted_packages(self) -> None:
        with tempfile.TemporaryDirectory(dir=WORKSPACE_TMP) as tmpdir:
            tmp = Path(tmpdir)
            profile_path = tmp / "profile.json"
            profile_path.write_text(
                json.dumps(
                    {
                        "name": "Strict Guardrail Profile",
                        "categories": {
                            "social": ["com.facebook.katana", "com.instagram.android"]
                        },
                        "protected": ["com.android.systemui"],
                    }
                ),
                encoding="utf-8",
            )

            mock_adb = MagicMock(spec=ADBClient)

            def shell_side_effect(args, serial, timeout=60):
                if args == ["pm", "list", "packages"]:
                    return CommandResult(
                        0,
                        "\n".join(
                            [
                                "package:com.android.systemui",
                                "package:com.some.unknown.app",
                                "package:com.facebook.katana",
                                "package:com.instagram.android",
                            ]
                        ),
                        "",
                    )
                if args[:3] == ["pm", "uninstall", "-k"]:
                    return CommandResult(0, "Success", "")
                raise AssertionError(f"Unexpected shell call: {args}")

            mock_adb.shell.side_effect = shell_side_effect

            # Even if caller injects a protected or unlisted package, only safe selected ones run
            res = debloater.debloat_device(
                adb=mock_adb,
                serial="GUARD01",
                profile_path=profile_path,
                dry_run=False,
                logs_dir=tmp / "logs",
                selected_packages=[
                    "com.android.systemui",
                    "com.some.unknown.app",
                    "com.facebook.katana",
                ],
            )

            self.assertEqual([e["package"] for e in res.removed], ["com.facebook.katana"])
            self.assertEqual(res.kept_by_user, ["com.instagram.android"])
            uninstall_calls = [
                call.args[0]
                for call in mock_adb.shell.call_args_list
                if call.args[0][:2] == ["pm", "uninstall"]
            ]
            self.assertEqual(
                uninstall_calls,
                [["pm", "uninstall", "-k", "--user", "0", "com.facebook.katana"]],
            )

    def test_basic_vs_advanced_mode_and_android_version_protections(self) -> None:
        dev_a5 = DeviceInfo(serial="A5", status="device", android_version="5.1.1")
        dev_a12 = DeviceInfo(serial="A12", status="device", android_version="12")
        dev_a15 = DeviceInfo(serial="A15", status="device", android_version="15")

        prof_a5_adv = debloater.resolve_profile_for_device(
            device=dev_a5, workspace_root=WORKSPACE_ROOT, mode="advanced"
        )
        all_a5_targets = {p for pkgs in prof_a5_adv.categories.values() for p in pkgs}
        self.assertNotIn("com.google.android.apps.wearables.maestro.companion", all_a5_targets)

        prof_a12_basic = debloater.resolve_profile_for_device(
            device=dev_a12, workspace_root=WORKSPACE_ROOT, mode="basic"
        )
        self.assertIn("com.google.android.apps.wellbeing", prof_a12_basic.protected)
        all_a12_basic_targets = {
            p for pkgs in prof_a12_basic.categories.values() for p in pkgs
        }
        self.assertNotIn("com.google.android.apps.wellbeing", all_a12_basic_targets)

        prof_a15_adv = debloater.resolve_profile_for_device(
            device=dev_a15, workspace_root=WORKSPACE_ROOT, mode="advanced"
        )
        self.assertIn("com.google.android.overlay.gmsconfig.photos", prof_a15_adv.protected)

        mock_adb = MagicMock(spec=ADBClient)
        mock_adb.shell.return_value = CommandResult(
            0,
            "\n".join(
                [
                    "package:com.android.systemui",
                    "package:com.facebook.katana",
                    "package:com.google.android.adservices.api",
                    "package:com.google.android.apps.wellbeing",
                ]
            ),
            "",
        )
        cands_basic, _ = debloater.scan_safe_candidates(
            adb=mock_adb,
            serial="A15",
            device=dev_a15,
            mode="basic",
            workspace_root=WORKSPACE_ROOT,
        )
        basic_pkgs = [c.package for c in cands_basic]
        self.assertEqual(basic_pkgs, ["com.facebook.katana"])
        self.assertNotIn("com.google.android.apps.wellbeing", basic_pkgs)
        self.assertNotIn("com.android.systemui", basic_pkgs)

        cands_adv, _ = debloater.scan_safe_candidates(
            adb=mock_adb,
            serial="A15",
            device=dev_a15,
            mode="advanced",
            workspace_root=WORKSPACE_ROOT,
        )
        adv_pkgs = [c.package for c in cands_adv]
        self.assertIn("com.facebook.katana", adv_pkgs)
        self.assertIn("com.google.android.adservices.api", adv_pkgs)
        self.assertNotIn("com.android.systemui", adv_pkgs)
        self.assertNotIn("com.google.android.apps.wellbeing", adv_pkgs)

    def test_restore_device_falls_back_on_android_5_and_6(self) -> None:
        with tempfile.TemporaryDirectory(dir=WORKSPACE_TMP) as tmpdir:
            logs_dir = Path(tmpdir) / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            (logs_dir / "A5SER_removed.json").write_text(
                json.dumps(
                    {
                        "serial": "A5SER",
                        "removed": [
                            {"package": "com.facebook.katana", "category": "social"},
                            {"package": "com.twitter.android", "category": "social"},
                        ],
                    }
                ),
                encoding="utf-8",
            )

            mock_adb = MagicMock(spec=ADBClient)
            mock_adb.shell.side_effect = [
                # First package: cmd missing on Android 5/6, pm install-existing succeeds
                CommandResult(127, "", "/system/bin/sh: cmd: not found"),
                CommandResult(0, "Package com.facebook.katana installed for user: 0", ""),
                # Second package: cmd missing AND pm install-existing unsupported -> pm path + pm install
                CommandResult(127, "", "/system/bin/sh: cmd: not found"),
                CommandResult(1, "", "Unknown command: install-existing"),
                CommandResult(0, "package:/system/app/Twitter/Twitter.apk", ""),
                CommandResult(0, "Success", ""),
            ]

            res = debloater.restore_device(
                adb=mock_adb, serial="A5SER", dry_run=False, logs_dir=logs_dir
            )
            self.assertEqual(res.restored, ["com.facebook.katana", "com.twitter.android"])
            self.assertEqual(res.failed, [])
            self.assertEqual(
                [call.args[0] for call in mock_adb.shell.call_args_list],
                [
                    ["cmd", "package", "install-existing", "com.facebook.katana"],
                    ["pm", "install-existing", "com.facebook.katana"],
                    ["cmd", "package", "install-existing", "com.twitter.android"],
                    ["pm", "install-existing", "com.twitter.android"],
                    ["pm", "path", "com.twitter.android"],
                    ["pm", "install", "-r", "--user", "0", "/system/app/Twitter/Twitter.apk"],
                ],
            )

    def test_screen_mirror_bootstrap_and_session(self) -> None:
        scrcpy_path = screen_mirror.ensure_scrcpy(WORKSPACE_ROOT)
        expected_name = "scrcpy.exe" if platform.system().lower() == "windows" else "scrcpy"
        self.assertEqual(scrcpy_path, WORKSPACE_ROOT / "scrcpy" / expected_name)
        self.assertTrue(scrcpy_path.is_file())

        env = screen_mirror.build_scrcpy_env(WORKSPACE_ROOT)
        self.assertEqual(
            Path(env["ADB"]).resolve(),
            bootstrap.get_adb_path(WORKSPACE_ROOT).resolve(),
        )
        self.assertEqual(
            Path(env["ANDROID_USER_HOME"]).resolve(),
            (WORKSPACE_ROOT / ".android").resolve(),
        )

        mock_proc = MagicMock()
        mock_proc.poll.return_value = None
        with patch("src.screen_mirror.subprocess.Popen", return_value=mock_proc) as popen_mock:
            session = screen_mirror.ScreenMirrorSession(WORKSPACE_ROOT)
            session.start(
                serial="MOTO9",
                title="Phone Mirror",
                android_version="9",
                turn_screen_off=True,
            )
            self.assertTrue(session.is_running())
            cmd = popen_mock.call_args.args[0]
            self.assertIn("-s", cmd)
            self.assertIn("MOTO9", cmd)
            self.assertIn("--turn-screen-off", cmd)
            self.assertIn("--no-audio", cmd)
            session.stop()
            mock_proc.terminate.assert_called_once()

    def test_screen_mirror_pure_adb_controls_and_png(self) -> None:
        fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + struct.pack(">II", 1080, 2400)
        self.assertEqual(screen_mirror.parse_png_dimensions(fake_png), (1080, 2400))

        mock_adb = MagicMock(spec=ADBClient)
        mock_adb.workspace_root = WORKSPACE_ROOT
        mock_adb.run_bytes.return_value = fake_png
        mock_adb.shell.return_value = CommandResult(0, "", "")

        captured = screen_mirror.capture_screen_png(mock_adb, "SER1")
        self.assertEqual(captured, fake_png)

        screen_mirror.tap(mock_adb, "SER1", 500, 1200)
        screen_mirror.swipe(mock_adb, "SER1", 500, 1500, 500, 500, 250)
        screen_mirror.send_key(mock_adb, "SER1", "home")
        screen_mirror.send_text(mock_adb, "SER1", "hello world")
        screen_mirror.send_text(mock_adb, "SER1", "p@ss;rm -rf /$(id)")

        self.assertEqual(
            [call.args[0] for call in mock_adb.shell.call_args_list],
            [
                ["input", "tap", "500", "1200"],
                ["input", "swipe", "500", "1500", "500", "500", "250"],
                ["input", "keyevent", "3"],
                ["input", "text", "hello%sworld"],
                ["input", "text", "'p@ss;rm%s-rf%s/$(id)'"],
            ],
        )

    def test_security_zip_tar_slip_sha256_and_serial_validation(self) -> None:
        # 1. Zip-Slip rejected
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("../../evil.txt", b"boom")
        buf.seek(0)
        with tempfile.TemporaryDirectory(dir=WORKSPACE_TMP) as tmpdir:
            with zipfile.ZipFile(buf, "r") as zf:
                with self.assertRaises(ValueError):
                    bootstrap.safe_extract_zip(zf, Path(tmpdir))

            # 2. Tar-Slip & symlink rejected
            tar_buf = io.BytesIO()
            with tarfile.open(fileobj=tar_buf, mode="w:gz") as tf:
                info = tarfile.TarInfo("evil_link")
                info.type = tarfile.SYMTYPE
                info.linkname = "/etc/passwd"
                tf.addfile(info)
            tar_buf.seek(0)
            with tarfile.open(fileobj=tar_buf, mode="r:gz") as tf:
                with self.assertRaises(ValueError):
                    screen_mirror.safe_extract_tar(tf, Path(tmpdir))

            # 3. SHA-256 verification
            sample = Path(tmpdir) / "payload.bin"
            sample.write_bytes(b"trusted-binary")
            good_hash = hashlib.sha256(b"trusted-binary").hexdigest()
            screen_mirror.verify_file_sha256(sample, good_hash)
            with self.assertRaises(ValueError):
                screen_mirror.verify_file_sha256(sample, "0" * 64)

        # 4. Invalid ADB serial & package IDs rejected
        with self.assertRaises(ValueError):
            ADBClient._validate_serial("-s evil")
        with self.assertRaises(ValueError):
            ADBClient._validate_serial("abc def")
        self.assertFalse(debloater._is_valid_package_id("com.foo;rm -rf /"))
        self.assertFalse(debloater._is_valid_package_id("-flag"))

    def test_axml_extract_package_name_with_20_byte_attribute_struct(self) -> None:
        # Build a minimal valid Android binary XML (AXML) with a UTF-16 string pool and <manifest package="com.suprasuta.app">
        strings = ["manifest", "package", "com.suprasuta.app"]
        encoded_strs = bytearray()
        offsets = []
        for s in strings:
            offsets.append(len(encoded_strs))
            encoded_strs.extend(struct.pack("<H", len(s)))
            encoded_strs.extend(s.encode("utf-16le"))
            encoded_strs.extend(b"\x00\x00")
        while len(encoded_strs) % 4:
            encoded_strs.append(0)

        sp_header_size = 28
        strings_start = sp_header_size + len(offsets) * 4
        sp_chunk_size = strings_start + len(encoded_strs)
        sp_chunk = bytearray()
        sp_chunk.extend(struct.pack("<HHI", 0x0001, sp_header_size, sp_chunk_size))
        sp_chunk.extend(struct.pack("<IIIII", len(strings), 0, 0, strings_start, 0))
        for off in offsets:
            sp_chunk.extend(struct.pack("<I", off))
        sp_chunk.extend(encoded_strs)

        # START_ELEMENT (0x0102): header=16, node=20+attr_header, attr_start=20, attr_size=20, attr_count=1
        attr_entry = struct.pack(
            "<IIIHBBI",
            0xFFFFFFFF,  # namespace
            1,           # name -> "package"
            0xFFFFFFFF,  # rawValue unset -> forces reading typed_data!
            8,           # typedValueSize
            0,           # res0
            0x03,        # TYPE_STRING
            2,           # typed_data -> "com.suprasuta.app"
        )
        elem_chunk = bytearray()
        elem_size = 36 + len(attr_entry)
        elem_chunk.extend(struct.pack("<HHI", 0x0102, 16, elem_size))
        elem_chunk.extend(struct.pack("<IIII", 1, 0xFFFFFFFF, 0xFFFFFFFF, 0))
        elem_chunk.extend(struct.pack("<HHHHHH", 20, 20, 1, 0, 0, 0))
        elem_chunk.extend(attr_entry)

        xml_size = 8 + len(sp_chunk) + len(elem_chunk)
        axml = struct.pack("<HHI", 0x0003, 8, xml_size) + sp_chunk + elem_chunk

        with tempfile.TemporaryDirectory(dir=WORKSPACE_TMP) as tmpdir:
            apk = Path(tmpdir) / "test.apk"
            with zipfile.ZipFile(apk, "w") as zf:
                zf.writestr("AndroidManifest.xml", axml)
            self.assertEqual(installer.extract_package_name(apk), "com.suprasuta.app")

    def test_android_5_pm_grant_error_ignored_and_pipeline_keep_packages(self) -> None:
        mock_adb = MagicMock(spec=ADBClient)
        # Android 5 returns exit 0 with "Unknown command: grant" or error text
        mock_adb.shell.return_value = CommandResult(0, "Error: unknown command 'grant'", "")
        granted, ignored = installer.grant_permissions(
            adb=mock_adb,
            serial="A5DEV",
            package_name="com.example.app",
            permissions=["android.permission.RECORD_AUDIO"],
            dry_run=False,
        )
        self.assertEqual(granted, [])
        self.assertEqual(len(ignored), 1)

        # Pipeline keep_packages filters safe list cleanly
        with tempfile.TemporaryDirectory(dir=WORKSPACE_TMP) as tmpdir:
            tmp = Path(tmpdir)
            profile = tmp / "profile.json"
            profile.write_text(
                json.dumps(
                    {
                        "name": "Keep Test",
                        "categories": {
                            "social": ["com.facebook.katana", "com.instagram.android"]
                        },
                        "protected": ["com.android.systemui"],
                    }
                ),
                encoding="utf-8",
            )
            mock_adb.list_devices.return_value = [
                DeviceInfo(serial="A5DEV", status="device", android_version="5.1")
            ]
            mock_adb.shell.side_effect = [
                CommandResult(
                    0,
                    "package:com.facebook.katana\npackage:com.instagram.android",
                    "",
                ),
                CommandResult(
                    0,
                    "package:com.facebook.katana\npackage:com.instagram.android",
                    "",
                ),
                CommandResult(0, "Success", ""),
            ]
            res = pipeline.run_provisioning_pipeline(
                serial="A5DEV",
                profile_path=profile,
                dry_run=False,
                workspace_root=WORKSPACE_ROOT,
                adb_client=mock_adb,
                keep_packages=["com.instagram.android"],
            )
            self.assertEqual([e["package"] for e in res.debloat.removed], ["com.facebook.katana"])
            self.assertEqual(res.debloat.kept_by_user, ["com.instagram.android"])

    def test_branding_version_copyright_and_logo_asset(self) -> None:
        self.assertEqual(APP_NAME, "Suprasuta-Bloatware-remover")
        self.assertEqual(APP_VERSION, "202612.1.0")
        self.assertEqual(
            APP_COPYRIGHT,
            "@2026 Suprasuta, developed by Narashiman Krishnamurthy",
        )
        logo = WORKSPACE_ROOT / "assets" / "logo_64.png"
        self.assertTrue(logo.is_file())
        self.assertTrue(logo.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))

    def test_scanner_detects_adware_malware_and_user_apps_separately(self) -> None:
        mock_adb = MagicMock(spec=ADBClient)

        def shell_side_effect(args, serial, timeout=60):
            if args == ["pm", "list", "packages", "-3", "-i"]:
                return CommandResult(
                    0,
                    "\n".join(
                        [
                            "package:com.evil.trojan  installer=null",
                            "package:com.popup.adware  installer=null",
                            "package:com.clean.notes  installer=com.android.vending",
                            "package:com.android.systemui  installer=null",
                        ]
                    ),
                    "",
                )
            if args == ["pm", "list", "packages", "-s"]:
                return CommandResult(
                    0,
                    "package:com.miui.msa.global\npackage:com.android.systemui",
                    "",
                )
            if args == ["ps", "-A"]:
                return CommandResult(1, "", "bad pid '-A'")
            if args == ["ps"]:
                return CommandResult(0, "u0_a123 456 1 0 0 S com.evil.trojan:bg", "")
            if args == ["dumpsys", "activity", "services"]:
                return CommandResult(0, "ServiceRecord{abc u0 com.evil.trojan/.BgSvc}", "")
            if args == ["settings", "get", "secure", "enabled_accessibility_services"]:
                return CommandResult(0, "com.evil.trojan/.AccSvc", "")
            if args == ["dumpsys", "device_policy"]:
                return CommandResult(
                    0,
                    "admin=ComponentInfo{com.evil.trojan/.AdminReceiver}",
                    "",
                )
            if args[:3] == ["cmd", "package", "query-activities"]:
                return CommandResult(0, "packageName=com.clean.notes", "")
            if args[:3] == ["cmd", "appops", "query-op"] and "SYSTEM_ALERT_WINDOW" in args:
                return CommandResult(0, "com.popup.adware", "")
            if args[:3] == ["cmd", "appops", "query-op"]:
                return CommandResult(0, "", "")
            if args == ["dumpsys", "package", "com.evil.trojan"]:
                return CommandResult(0, "installerPackageName=null\n", "")
            if args == ["dumpsys", "package", "com.popup.adware"]:
                return CommandResult(
                    0,
                    "installerPackageName=null\nandroid.permission.SYSTEM_ALERT_WINDOW: granted=true\n",
                    "",
                )
            if args == ["dumpsys", "package", "com.clean.notes"]:
                return CommandResult(
                    0,
                    "installerPackageName=com.android.vending\nandroid.intent.category.LAUNCHER\n",
                    "",
                )
            raise AssertionError(f"Unexpected shell args: {args}")

        mock_adb.shell.side_effect = shell_side_effect
        results = scanner.scan_user_and_suspicious_apps(
            adb=mock_adb,
            serial="SCAN01",
            protected_packages={"com.android.systemui"},
            workspace_root=WORKSPACE_ROOT,
        )

        by_pkg = {a.package: a for a in results}
        self.assertNotIn("com.android.systemui", by_pkg)

        # System adware & sideloaded overlay adware both classified as ADWARE
        self.assertEqual(by_pkg["com.miui.msa.global"].classification, "ADWARE")
        self.assertEqual(by_pkg["com.miui.msa.global"].provider, "Phone Maker (Xiaomi)")
        self.assertEqual(by_pkg["com.popup.adware"].classification, "ADWARE")

        # Hidden Accessibility + Device Admin trojan classified as HIGH MALWARE_RISK
        trojan = by_pkg["com.evil.trojan"]
        self.assertEqual(trojan.classification, "MALWARE_RISK")
        self.assertEqual(trojan.risk_level, "HIGH")
        self.assertTrue(trojan.is_sideloaded)
        self.assertTrue(trojan.is_running)
        self.assertFalse(trojan.has_launcher_icon)
        self.assertTrue(trojan.has_accessibility)
        self.assertTrue(trojan.is_device_admin)

        # Clean Play Store app classified as LOW USER_APP
        clean = by_pkg["com.clean.notes"]
        self.assertEqual(clean.classification, "USER_APP")
        self.assertEqual(clean.risk_level, "LOW")
        self.assertFalse(clean.is_sideloaded)
        self.assertTrue(clean.has_launcher_icon)

    def test_app_descriptions_and_switch_to_wireless(self) -> None:
        descs = debloater.load_app_descriptions(WORKSPACE_ROOT)
        self.assertGreater(len(descs), 3000)
        name, provider, desc = debloater.describe_package(
            "com.google.android.youtube", descriptions=descs
        )
        self.assertEqual(provider, "Google")
        self.assertTrue(len(name) > 0 and len(desc) > 0)

        client = ADBClient(workspace_root=WORKSPACE_ROOT)
        with patch.object(
            client,
            "shell",
            return_value=CommandResult(0, "default via 192.168.1.1 dev wlan0 src 192.168.1.42", ""),
        ):
            with patch.object(
                client,
                "run",
                side_effect=[
                    CommandResult(0, "restarting in TCP mode port: 5555", ""),
                    CommandResult(0, "connected to 192.168.1.42:5555", ""),
                ],
            ):
                target = client.switch_to_wireless("SER123")
                self.assertEqual(target, "192.168.1.42:5555")

    def test_scanner_remove_suspicious_apps_guards_and_dry_run(self) -> None:
        with tempfile.TemporaryDirectory(dir=WORKSPACE_TMP) as tmpdir:
            logs_dir = Path(tmpdir) / "logs"
            mock_adb = MagicMock(spec=ADBClient)

            # Dry run makes zero destructive calls
            dry = scanner.remove_suspicious_apps(
                adb=mock_adb,
                serial="SCAN02",
                packages=["com.evil.spyware", "com.android.systemui", "bad;pkg"],
                protected_packages={"com.android.systemui"},
                dry_run=True,
                logs_dir=logs_dir,
            )
            self.assertEqual(dry.removed, ["com.evil.spyware"])
            self.assertEqual(dry.skipped_protected, ["com.android.systemui"])
            mock_adb.shell.assert_not_called()

            # Real removal force-stops, clears admin if any, and uninstalls
            mock_adb.shell.side_effect = [
                CommandResult(0, "admin=ComponentInfo{com.evil.spyware/.Adm}", ""),
                CommandResult(0, "", ""),  # am force-stop
                CommandResult(0, "", ""),  # dpm remove-active-admin
                CommandResult(0, "Success", ""),  # pm uninstall
            ]
            res = scanner.remove_suspicious_apps(
                adb=mock_adb,
                serial="SCAN02",
                packages=["com.evil.spyware", "com.android.systemui"],
                protected_packages={"com.android.systemui"},
                dry_run=False,
                logs_dir=logs_dir,
            )
            self.assertEqual(res.removed, ["com.evil.spyware"])
            self.assertEqual(res.skipped_protected, ["com.android.systemui"])
            self.assertTrue(res.log_path is not None and res.log_path.is_file())

    def test_wireless_adb_validation_and_fastboot_diagnostic(self) -> None:
        client = ADBClient(workspace_root=WORKSPACE_ROOT)
        with self.assertRaises(ValueError):
            client.connect_wireless("192.168.1.10;rm")
        with self.assertRaises(ValueError):
            client.pair_wireless("192.168.1.10:37000", "bad-code")

        with patch.object(client, "run", return_value=CommandResult(0, "connected to 192.168.1.10:5555", "")) as run_mock:
            res = client.connect_wireless("192.168.1.10:5555")
            self.assertTrue(res.ok)
            self.assertEqual(run_mock.call_args_list[-1].args[0], ["connect", "192.168.1.10:5555"])

        fb_proc = MagicMock(returncode=0, stdout="ZD222MVPNX\tfastboot\n", stderr="")
        with patch("src.adb_client.subprocess.run", return_value=fb_proc):
            hint = client.diagnose_usb_state()
            self.assertIsNotNone(hint)
            self.assertIn("Fastboot", hint)

        # Windows MTP-only fallback diagnostic
        no_fb = MagicMock(returncode=0, stdout="", stderr="")
        mtp_ps = MagicMock(returncode=0, stdout="MTP|Redmi Note 10 Pro|USB\\VID_0A9D&PID_FF40\n", stderr="")
        with patch("src.adb_client.platform.system", return_value="Windows"):
            with patch("src.adb_client.subprocess.run", side_effect=[no_fb, mtp_ps]):
                hint2 = client.diagnose_usb_state()
                self.assertIsNotNone(hint2)
                self.assertIn("Redmi Note 10 Pro", hint2)
                self.assertIn("MTP", hint2)


if __name__ == "__main__":
    unittest.main()
