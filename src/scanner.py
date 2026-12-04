"""Sideloaded, hidden, and suspicious background app scanner & safe remover."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set

from src import bootstrap, debloater
from src.adb_client import ADBClient

TRUSTED_INSTALLERS: Set[str] = {
    "com.android.vending",           # Google Play Store
    "com.sec.android.app.samsungapps",  # Samsung Galaxy Store
    "com.amazon.venezia",            # Amazon Appstore
    "com.huawei.appmarket",          # Huawei AppGallery
    "com.xiaomi.mipicks",            # Xiaomi GetApps
}

RISKY_PERMISSIONS: Dict[str, str] = {
    "android.permission.SYSTEM_ALERT_WINDOW": "Draw overlays over other apps",
    "android.permission.REQUEST_INSTALL_PACKAGES": "Can silently install other APKs",
    "android.permission.READ_SMS": "Read SMS messages / OTPs",
    "android.permission.RECEIVE_SMS": "Intercept incoming SMS",
    "android.permission.RECORD_AUDIO": "Record microphone audio",
    "android.permission.CAMERA": "Access camera",
    "android.permission.ACCESS_FINE_LOCATION": "Track precise GPS location",
    "android.permission.READ_CONTACTS": "Read contacts",
    "android.permission.READ_CALL_LOG": "Read call history",
}


@dataclass
class ScannedApp:
    """Risk and provenance assessment for a user-installed/sideloaded package."""

    package: str
    installer: str
    is_sideloaded: bool
    is_running: bool
    has_launcher_icon: Optional[bool]
    is_device_admin: bool
    device_admin_components: List[str] = field(default_factory=list)
    has_accessibility: bool = False
    risky_permissions: List[str] = field(default_factory=list)
    risk_level: str = "LOW"
    reasons: List[str] = field(default_factory=list)


@dataclass
class MalwareRemovalResult:
    """Outcome of removing selected suspicious/sideloaded apps."""

    serial: str
    dry_run: bool
    removed: List[str] = field(default_factory=list)
    skipped_protected: List[str] = field(default_factory=list)
    needs_manual_admin_disable: List[str] = field(default_factory=list)
    failed: List[Dict[str, str]] = field(default_factory=list)
    log_path: Optional[Path] = None


def _parse_user_packages_with_installer(adb: ADBClient, serial: str) -> Dict[str, str]:
    """Return {package: installer_package_or_empty} for third-party (-3) apps."""
    res = adb.shell(["pm", "list", "packages", "-3", "-i"], serial=serial, timeout=30)
    if not res.ok:
        res = adb.shell(["pm", "list", "packages", "-3"], serial=serial, timeout=30)
        if not res.ok:
            raise RuntimeError(
                f"Failed to list user-installed apps on {serial}: {res.combined_output}"
            )

    packages: Dict[str, str] = {}
    for raw_line in res.stdout.splitlines():
        line = raw_line.strip()
        if not line.startswith("package:"):
            continue
        # Format: "package:com.foo.bar  installer=com.android.vending" or "installer=null"
        body = line[len("package:") :].strip()
        parts = body.split()
        pkg = parts[0].strip()
        if not debloater._is_valid_package_id(pkg):
            continue
        installer_name = ""
        for token in parts[1:]:
            if token.startswith("installer="):
                val = token.split("=", 1)[1].strip()
                installer_name = "" if val in ("null", "none", "") else val
        packages[pkg] = installer_name
    return packages


def _get_running_processes_and_services(adb: ADBClient, serial: str) -> Set[str]:
    """Collect package names currently running in processes or background services."""
    running: Set[str] = set()

    ps_res = adb.shell(["ps", "-A"], serial=serial, timeout=15)
    if not ps_res.ok or "bad pid" in ps_res.combined_output.lower():
        ps_res = adb.shell(["ps"], serial=serial, timeout=15)
    if ps_res.ok:
        for line in ps_res.stdout.splitlines():
            tokens = line.strip().split()
            if not tokens:
                continue
            proc_name = tokens[-1].split(":", 1)[0].strip()
            if "." in proc_name and debloater._is_valid_package_id(proc_name):
                running.add(proc_name)

    svc_res = adb.shell(["dumpsys", "activity", "services"], serial=serial, timeout=20)
    if svc_res.ok:
        for match in re.finditer(r"ServiceRecord\{[^\}]*\s([A-Za-z0-9_.-]+)/", svc_res.stdout):
            running.add(match.group(1))

    return running


def _get_accessibility_packages(adb: ADBClient, serial: str) -> Set[str]:
    """Return package names with an active Accessibility Service."""
    res = adb.shell(
        ["settings", "get", "secure", "enabled_accessibility_services"],
        serial=serial,
        timeout=10,
    )
    pkgs: Set[str] = set()
    if not res.ok:
        return pkgs
    raw = res.stdout.strip()
    if not raw or raw == "null":
        return pkgs
    for entry in raw.split(":"):
        pkg = entry.split("/", 1)[0].strip()
        if pkg and debloater._is_valid_package_id(pkg):
            pkgs.add(pkg)
    return pkgs


def _get_device_admin_components(adb: ADBClient, serial: str) -> Dict[str, List[str]]:
    """Return {package: [component, ...]} for active Device Administrators."""
    res = adb.shell(["dumpsys", "device_policy"], serial=serial, timeout=15)
    admins: Dict[str, List[str]] = {}
    if not res.ok:
        return admins
    for match in re.finditer(
        r"admin=ComponentInfo\{([A-Za-z0-9_.-]+)/([A-Za-z0-9_.$]+)\}",
        res.stdout,
    ):
        pkg, cls = match.group(1), match.group(2)
        admins.setdefault(pkg, []).append(f"{pkg}/{cls}")
    return admins


def _inspect_package_details(
    adb: ADBClient, serial: str, pkg: str
) -> tuple[Optional[bool], List[str], Optional[str]]:
    """Inspect a single package via dumpsys for launcher visibility, risky perms, and installer."""
    res = adb.shell(["dumpsys", "package", pkg], serial=serial, timeout=15)
    if not res.ok or not res.stdout.strip():
        return None, [], None

    text = res.stdout
    has_launcher = "android.intent.category.LAUNCHER" in text

    installer_override: Optional[str] = None
    inst_match = re.search(r"installerPackageName=([A-Za-z0-9_.-]+)", text)
    if inst_match:
        val = inst_match.group(1)
        installer_override = "" if val in ("null", "none") else val

    found_perms: List[str] = []
    for perm in RISKY_PERMISSIONS:
        # Match either granted=true lines or declared/requested permission blocks
        if re.search(rf"{re.escape(perm)}.*?granted=true", text):
            found_perms.append(perm)

    return has_launcher, found_perms, installer_override


def _score_risk(app: ScannedApp) -> tuple[str, List[str]]:
    reasons: List[str] = []
    score = 0

    if app.has_accessibility:
        score += 3
        reasons.append("Active Accessibility Service (can read screen / auto-tap)")
    if app.is_device_admin:
        score += 3
        reasons.append("Active Device Admin (blocks normal uninstall)")
    if app.has_launcher_icon is False:
        score += 2
        reasons.append("Hidden app (no home-screen launcher icon)")
    if app.is_sideloaded:
        score += 2
        source_label = app.installer or "unknown/local APK"
        reasons.append(f"Sideloaded (installer: {source_label})")
    if app.is_running:
        score += 1
        reasons.append("Currently running in background")
    if app.risky_permissions:
        if (
            "android.permission.REQUEST_INSTALL_PACKAGES" in app.risky_permissions
            or "android.permission.SYSTEM_ALERT_WINDOW" in app.risky_permissions
            or "android.permission.READ_SMS" in app.risky_permissions
        ):
            score += 2
        else:
            score += 1
        labels = [RISKY_PERMISSIONS[p] for p in app.risky_permissions if p in RISKY_PERMISSIONS]
        reasons.append("Sensitive permissions: " + ", ".join(labels[:4]))

    if score >= 4:
        return "HIGH", reasons
    if score >= 2:
        return "MEDIUM", reasons
    if not reasons:
        reasons.append("Installed from trusted store")
    return "LOW", reasons


def scan_user_and_suspicious_apps(
    adb: ADBClient,
    serial: str,
    protected_packages: Optional[Set[str]] = None,
    workspace_root: Optional[Path] = None,
) -> List[ScannedApp]:
    """Scan all third-party/sideloaded apps for hidden icons, background runs, and risky access."""
    root = Path(workspace_root) if workspace_root else bootstrap.get_workspace_root()
    protected = (
        set(protected_packages)
        if protected_packages is not None
        else debloater._load_global_protected(root)
    )

    user_pkgs = _parse_user_packages_with_installer(adb, serial)
    running_pkgs = _get_running_processes_and_services(adb, serial)
    accessibility_pkgs = _get_accessibility_packages(adb, serial)
    admin_map = _get_device_admin_components(adb, serial)

    results: List[ScannedApp] = []
    for pkg, installer_name in sorted(user_pkgs.items()):
        if pkg in protected:
            continue

        has_launcher, risky_perms, inst_detail = _inspect_package_details(adb, serial, pkg)
        effective_installer = inst_detail if inst_detail is not None else installer_name
        is_sideloaded = effective_installer not in TRUSTED_INSTALLERS

        app = ScannedApp(
            package=pkg,
            installer=effective_installer,
            is_sideloaded=is_sideloaded,
            is_running=pkg in running_pkgs,
            has_launcher_icon=has_launcher,
            is_device_admin=pkg in admin_map,
            device_admin_components=admin_map.get(pkg, []),
            has_accessibility=pkg in accessibility_pkgs,
            risky_permissions=risky_perms,
        )
        risk_level, reasons = _score_risk(app)
        app.risk_level = risk_level
        app.reasons = reasons
        results.append(app)

    rank = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    results.sort(key=lambda a: (rank.get(a.risk_level, 3), a.package))
    return results


def _write_malware_removal_log(
    serial: str,
    removed_pkgs: List[str],
    logs_dir: Optional[Path] = None,
) -> Path:
    target_dir = Path(logs_dir) if logs_dir else bootstrap.get_logs_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    log_path = target_dir / f"{debloater._sanitize_serial(serial)}_user_apps_removed.json"

    existing: List[Dict[str, str]] = []
    if log_path.is_file():
        try:
            existing = list(json.loads(log_path.read_text(encoding="utf-8")).get("removed", []))
        except (OSError, json.JSONDecodeError):
            existing = []

    now = datetime.now(timezone.utc).isoformat()
    for pkg in removed_pkgs:
        existing.append({"package": pkg, "timestamp": now})

    tmp_path = log_path.with_suffix(".json.tmp")
    tmp_path.write_text(
        json.dumps({"serial": serial, "updated_at": now, "removed": existing}, indent=2),
        encoding="utf-8",
    )
    tmp_path.replace(log_path)
    return log_path


def remove_suspicious_apps(
    adb: ADBClient,
    serial: str,
    packages: Sequence[str],
    protected_packages: Optional[Set[str]] = None,
    dry_run: bool = False,
    logs_dir: Optional[Path] = None,
    workspace_root: Optional[Path] = None,
) -> MalwareRemovalResult:
    """Force-stop and cleanly uninstall selected user-installed/sideloaded/malware apps."""
    root = Path(workspace_root) if workspace_root else bootstrap.get_workspace_root()
    protected = (
        set(protected_packages)
        if protected_packages is not None
        else debloater._load_global_protected(root)
    )

    result = MalwareRemovalResult(serial=serial, dry_run=dry_run)
    admin_map = _get_device_admin_components(adb, serial) if not dry_run else {}

    for pkg in packages:
        pkg = pkg.strip()
        if not debloater._is_valid_package_id(pkg) or pkg in protected:
            if pkg in protected:
                result.skipped_protected.append(pkg)
            continue

        if dry_run:
            result.removed.append(pkg)
            continue

        # 1. Stop active background processes immediately
        adb.shell(["am", "force-stop", pkg], serial=serial, timeout=15)

        # 2. Attempt to remove active device admin if present
        for comp in admin_map.get(pkg, []):
            adb.shell(["dpm", "remove-active-admin", comp], serial=serial, timeout=15)

        # 3. Full uninstall for user-installed/sideloaded APK (removes APK + payload)
        res = adb.shell(["pm", "uninstall", pkg], serial=serial, timeout=30)
        out_lower = res.combined_output.lower()
        if res.ok and "failure" not in out_lower:
            result.removed.append(pkg)
            continue

        if "device_policy" in out_lower or "admin" in out_lower:
            result.needs_manual_admin_disable.append(pkg)
            result.failed.append(
                {
                    "package": pkg,
                    "error": "Blocked by Device Admin. Deactivate it in Settings -> Security -> Device admin apps (using the live mirror), then retry.",
                }
            )
            continue

        # Fallback for stub/preloaded user-0 packages
        fallback_res = adb.shell(
            ["pm", "uninstall", "-k", "--user", "0", pkg], serial=serial, timeout=30
        )
        if fallback_res.ok and "failure" not in fallback_res.combined_output.lower():
            result.removed.append(pkg)
        else:
            result.failed.append(
                {
                    "package": pkg,
                    "error": res.combined_output or fallback_res.combined_output or f"Exit {res.returncode}",
                }
            )

    if not dry_run and result.removed:
        result.log_path = _write_malware_removal_log(
            serial, result.removed, logs_dir=logs_dir
        )
    return result
