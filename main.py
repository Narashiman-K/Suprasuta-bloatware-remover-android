"""CLI and Guided Wizard entry point for Suprasuta Android Provisioner."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional

from src import APP_NAME, APP_VERSION, debloater, installer, pipeline, scanner, screen_mirror, wizard_ui
from src.adb_client import ADBClient


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=APP_NAME,
        description=f"{APP_NAME} Version: {APP_VERSION} — Safe, portable Android bloatware remover, screen mirror, and APK provisioner (Android 5+).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"{APP_NAME} Version: {APP_VERSION}",
    )
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("devices", help="List connected Android devices.")

    scan = subparsers.add_parser(
        "scan",
        help="Scan user-installed, sideloaded, hidden, and background suspicious apps.",
    )
    scan.add_argument("--serial", type=str, default=None, help="Target device serial.")
    scan.add_argument(
        "--remove-high-risk",
        action="store_true",
        help="Force-stop and uninstall detected HIGH-risk suspicious apps.",
    )
    scan.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview suspicious removals without uninstalling.",
    )

    mirror = subparsers.add_parser(
        "mirror",
        help="Open live screen mirror & mouse/keyboard control (portable scrcpy).",
    )
    mirror.add_argument("--serial", type=str, default=None, help="Target device serial.")
    mirror.add_argument(
        "--turn-screen-off",
        action="store_true",
        help="Keep physical phone screen off while controlling from laptop.",
    )
    mirror.add_argument(
        "--otg",
        action="store_true",
        help="Launch USB OTG mouse/keyboard mode (for devices before USB debugging is enabled).",
    )

    prov = subparsers.add_parser(
        "provision",
        help="Debloat a device, install an APK, and grant runtime permissions.",
    )
    prov.add_argument("--apk", type=Path, default=None, help="Path to the APK to install.")
    prov.add_argument(
        "--profile",
        type=Path,
        default=None,
        help="Optional explicit JSON profile path (overrides --mode auto-selection).",
    )
    prov.add_argument(
        "--mode",
        choices=("basic", "advanced"),
        default="basic",
        help="Safety profile tier when --profile is omitted (default: basic).",
    )
    prov.add_argument("--serial", type=str, default=None, help="Target device serial.")
    prov.add_argument(
        "--keep",
        type=str,
        default=None,
        help="Comma-separated safe package IDs to keep even if listed for removal.",
    )
    prov.add_argument(
        "--permissions",
        type=str,
        default=None,
        help="Comma-separated runtime permissions to grant (e.g. android.permission.RECORD_AUDIO).",
    )
    prov.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview changes without uninstalling or installing anything.",
    )

    restore = subparsers.add_parser(
        "restore",
        help="Restore previously removed packages from logs/<serial>_removed.json.",
    )
    restore.add_argument("--serial", required=True, help="Target device serial.")
    restore.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview packages that would be restored without making changes.",
    )

    return parser


def _cmd_devices() -> int:
    adb = ADBClient()
    devices = adb.list_devices()
    if not devices:
        print("No Android devices detected.")
        return 0
    for dev in devices:
        print(f"{dev.serial}\t{dev.status}\t{dev.display_name}")
    return 0


def _cmd_provision(args: argparse.Namespace) -> int:
    perms: Optional[List[str]] = None
    if args.permissions is not None:
        perms = [p.strip() for p in args.permissions.split(",") if p.strip()]
    else:
        perms = list(installer.DEFAULT_PERMISSIONS)

    keep_packages: Optional[List[str]] = None
    if args.keep:
        keep_packages = [p.strip() for p in args.keep.split(",") if p.strip()]

    def _progress(_step: str, pct: int, msg: str) -> None:
        print(f"[{pct:3d}%] {msg}")

    res = pipeline.run_provisioning_pipeline(
        serial=args.serial,
        apk_path=args.apk,
        profile_path=args.profile,
        permissions=perms,
        dry_run=args.dry_run,
        progress_callback=_progress,
        mode=args.mode,
        keep_packages=keep_packages,
    )
    if args.dry_run:
        print(
            f"Dry run complete for {res.device.serial}: "
            f"{len(res.debloat.matched)} package(s) matched, "
            f"{len(res.debloat.kept_by_user)} kept, "
            f"{len(res.debloat.skipped_protected)} protected skipped."
        )
    else:
        print(
            f"Provisioning complete for {res.device.serial}: "
            f"{len(res.debloat.removed)} removed, "
            f"{len(res.debloat.kept_by_user)} kept, "
            f"{len(res.debloat.failed)} failed."
        )
        if res.debloat.log_path:
            print(f"Removal log: {res.debloat.log_path}")
    return 0


def _cmd_scan(args: argparse.Namespace) -> int:
    adb = ADBClient()
    devices = [d for d in adb.list_devices() if d.status == "device"]
    if not devices:
        print("No authorized Android devices detected.")
        return 1
    target = (
        next((d for d in devices if d.serial == args.serial), None)
        if args.serial
        else devices[0]
    )
    if target is None:
        print(f"Device '{args.serial}' not found or unauthorized.")
        return 1

    apps = scanner.scan_user_and_suspicious_apps(adb=adb, serial=target.serial)
    if not apps:
        print(f"No user-installed/sideloaded apps found on {target.display_name}.")
        return 0

    for app in apps:
        print(
            f"[{app.classification:12s} | {app.risk_level:6s}] {app.friendly_name} ({app.provider}) "
            f"[{app.package}] — {'; '.join(app.reasons)}"
        )

    if args.remove_high_risk:
        high_pkgs = [a.package for a in apps if a.risk_level == "HIGH"]
        if not high_pkgs:
            print("No HIGH-risk apps to remove.")
            return 0
        res = scanner.remove_suspicious_apps(
            adb=adb,
            serial=target.serial,
            packages=high_pkgs,
            dry_run=args.dry_run,
        )
        verb = "Would remove" if args.dry_run else "Removed"
        print(f"{verb} {len(res.removed)} HIGH-risk app(s).")
        if res.needs_manual_admin_disable:
            print(
                "Blocked by Device Admin (disable in Settings -> Device admin apps): "
                + ", ".join(res.needs_manual_admin_disable)
            )
    return 0


def _cmd_mirror(args: argparse.Namespace) -> int:
    session = screen_mirror.ScreenMirrorSession()
    if args.otg:
        proc = session.start_otg()
        return proc.wait()

    adb = ADBClient()
    devices = [d for d in adb.list_devices() if d.status == "device"]
    if not devices:
        print("No authorized Android devices detected.")
        return 1
    target = (
        next((d for d in devices if d.serial == args.serial), None)
        if args.serial
        else devices[0]
    )
    if target is None:
        print(f"Device '{args.serial}' not found or unauthorized.")
        return 1

    proc = session.start(
        serial=target.serial,
        title=f"Phone Mirror - {target.display_name}",
        android_version=target.android_version,
        turn_screen_off=args.turn_screen_off,
    )
    return proc.wait()


def _cmd_restore(args: argparse.Namespace) -> int:
    adb = ADBClient()
    res = debloater.restore_device(adb, serial=args.serial, dry_run=args.dry_run)
    action = "Would restore" if args.dry_run else "Restored"
    print(f"{action} {len(res.restored)} package(s) on {res.serial}.")
    if res.failed:
        print(f"Failed: {len(res.failed)} package(s).")
        return 1
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    args_list = sys.argv[1:] if argv is None else argv
    if not args_list:
        return wizard_ui.launch_wizard()

    parser = _build_parser()
    args = parser.parse_args(args_list)

    if args.command == "devices":
        return _cmd_devices()
    if args.command == "scan":
        return _cmd_scan(args)
    if args.command == "mirror":
        return _cmd_mirror(args)
    if args.command == "provision":
        return _cmd_provision(args)
    if args.command == "restore":
        return _cmd_restore(args)

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
