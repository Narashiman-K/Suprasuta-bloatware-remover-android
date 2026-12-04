"""End-to-end provisioning orchestration pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Collection, Optional, Sequence

from src import bootstrap, debloater, installer
from src.adb_client import ADBClient, DeviceInfo

ProgressCallback = Optional[Callable[[str, int, str], None]]


@dataclass
class PipelineResult:
    """Aggregated outcome of running the provisioning pipeline."""

    device: DeviceInfo
    dry_run: bool
    debloat: debloater.DebloatResult
    install: Optional[installer.InstallResult] = None


def _emit(callback: ProgressCallback, step_name: str, percent: int, message: str) -> None:
    if callback:
        callback(step_name, percent, message)


def _select_device(devices: Sequence[DeviceInfo], serial: Optional[str]) -> DeviceInfo:
    if serial:
        for dev in devices:
            if dev.serial == serial:
                if dev.status != "device":
                    raise RuntimeError(
                        f"Device '{serial}' is '{dev.status}'. Please authorize USB debugging on the device."
                    )
                return dev
        raise RuntimeError(f"Requested device '{serial}' is not connected.")

    ready = [dev for dev in devices if dev.status == "device"]
    if not ready:
        if any(dev.status == "unauthorized" for dev in devices):
            raise RuntimeError(
                "Connected device is unauthorized. Tap 'Allow' on your Android screen."
            )
        raise RuntimeError("No authorized Android device detected.")
    if len(ready) > 1:
        serials = ", ".join(dev.serial for dev in ready)
        raise RuntimeError(
            f"Multiple authorized devices connected ({serials}). Specify --serial."
        )
    return ready[0]


def run_provisioning_pipeline(
    serial: Optional[str] = None,
    apk_path: Optional[Path] = None,
    profile_path: Optional[Path] = None,
    permissions: Optional[Sequence[str]] = None,
    dry_run: bool = False,
    workspace_root: Optional[Path] = None,
    progress_callback: ProgressCallback = None,
    adb_client: Optional[ADBClient] = None,
    mode: str = "basic",
    selected_packages: Optional[Collection[str]] = None,
    keep_packages: Optional[Collection[str]] = None,
) -> PipelineResult:
    """Orchestrate bootstrap -> device check -> debloat -> APK install -> permission grants."""
    root = Path(workspace_root) if workspace_root else bootstrap.get_workspace_root()

    _emit(progress_callback, "bootstrap", 10, "Checking portable Android tools...")
    bootstrap.ensure_adb(root)
    adb = adb_client or ADBClient(workspace_root=root)

    _emit(progress_callback, "device_check", 25, "Checking connected Android device...")
    devices = adb.list_devices()
    device = _select_device(devices, serial)

    active_profile = (
        debloater.load_profile(Path(profile_path))
        if profile_path is not None
        else debloater.resolve_profile_for_device(
            device=device, workspace_root=root, mode=mode
        )
    )

    effective_selected = selected_packages
    if effective_selected is None and keep_packages:
        keep_set = set(keep_packages)
        cands, _ = debloater.scan_safe_candidates(
            adb=adb,
            serial=device.serial,
            device=device,
            mode=mode,
            profile=active_profile,
            workspace_root=root,
        )
        effective_selected = [c.package for c in cands if c.package not in keep_set]

    _emit(
        progress_callback,
        "debloat",
        40,
        f"{'Previewing' if dry_run else 'Removing'} selected safe bloatware on {device.display_name}...",
    )

    def _on_debloat_item(idx: int, total: int, msg: str) -> None:
        if total > 0:
            pct = 40 + int((idx / total) * 30)
            _emit(progress_callback, "debloat", pct, msg)

    debloat_res = debloater.debloat_device(
        adb=adb,
        serial=device.serial,
        profile=active_profile,
        dry_run=dry_run,
        logs_dir=bootstrap.get_logs_dir(root),
        progress_callback=_on_debloat_item,
        selected_packages=effective_selected,
    )

    install_res: Optional[installer.InstallResult] = None
    if apk_path is not None:
        _emit(
            progress_callback,
            "install_apk",
            75,
            f"{'Previewing' if dry_run else 'Installing'} {Path(apk_path).name}...",
        )
        perms = (
            list(permissions)
            if permissions is not None
            else list(installer.DEFAULT_PERMISSIONS)
        )
        install_res = installer.install_apk(
            adb=adb,
            serial=device.serial,
            apk_path=Path(apk_path),
            permissions=None,
            dry_run=dry_run,
        )

        if perms:
            _emit(
                progress_callback,
                "grant_permissions",
                90,
                "Granting app permissions...",
            )
            if install_res.package_name:
                granted, ignored = installer.grant_permissions(
                    adb=adb,
                    serial=device.serial,
                    package_name=install_res.package_name,
                    permissions=perms,
                    dry_run=dry_run,
                )
                install_res.granted_permissions = granted
                install_res.ignored_permissions = ignored
            else:
                install_res.ignored_permissions = [
                    {
                        "permission": perm,
                        "reason": "Could not determine package name from APK manifest.",
                    }
                    for perm in perms
                ]

    _emit(
        progress_callback,
        "complete",
        100,
        "Dry run complete." if dry_run else "Device setup complete.",
    )
    return PipelineResult(
        device=device,
        dry_run=dry_run,
        debloat=debloat_res,
        install=install_res,
    )
