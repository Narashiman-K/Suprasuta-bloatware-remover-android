"""Fast Adware, Sideloaded, Hidden & Background Malware Scanner & Safe Remover."""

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
    "com.android.vending",              # Google Play Store
    "com.sec.android.app.samsungapps",  # Samsung Galaxy Store
    "com.amazon.venezia",               # Amazon Appstore
    "com.huawei.appmarket",             # Huawei AppGallery
    "com.xiaomi.mipicks",               # Xiaomi GetApps
}

# Known system & third-party adware / ad-pushers / popup-cleaners (never in protected)
KNOWN_ADWARE_PACKAGES: Set[str] = {
    "com.miui.msa.global",
    "com.miui.systemAdSolution",
    "com.miui.analytics",
    "com.xiaomi.joyose",
    "com.facebook.appmanager",
    "com.facebook.services",
    "com.facebook.system",
    "com.ironsource.appcloud.oobe",
    "com.ironsource.appcloud.oobe.huawei",
    "com.LogiaGroup.LogiaDeck",
    "com.logiagroup.logiadeck.att",
    "com.aura.oobe.motorola",
    "com.aura.oobe.samsung",
    "com.aura.oobe.samsung.gl",
    "com.taboola.mip",
    "com.glance.internet",
    "com.glance.lockscreenM",
    "com.cleanmaster.mguard",
    "com.cleanmaster.security",
    "com.dianxinos.optimizer.duplay",
    "com.duapps.cleaner",
    "com.apusapps.launcher",
    "com.qihoo360.mobilesafe",
}

ADWARE_PACKAGE_KEYWORDS: tuple[str, ...] = (
    "systemadsolution",
    "msa.global",
    "adservice",
    "adservices",
    "adware",
    "appcloud",
    "ironsource",
    "logiadeck",
    "dtignite",
    "taboola",
    "applovin",
    "cleanmaster",
    "duapps",
    "apusapps",
    "rambooster",
    "junkcleaner",
    "batterybooster",
    "lockscreenad",
    "popads",
)

RISKY_PERMISSIONS: Dict[str, str] = {
    "android.permission.SYSTEM_ALERT_WINDOW": "Draw popups/overlays over other apps",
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
    """Risk, adware classification, origin, and plain-English details for a scanned app."""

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
    classification: str = "USER_APP"  # "ADWARE" | "MALWARE_RISK" | "USER_APP"
    is_adware: bool = False
    is_system_adware: bool = False
    friendly_name: str = ""
    provider: str = ""
    description: str = ""
    reasons: List[str] = field(default_factory=list)


@dataclass
class MalwareRemovalResult:
    """Outcome of removing selected suspicious/adware/sideloaded apps."""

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


def _get_system_packages(adb: ADBClient, serial: str) -> Set[str]:
    """Return system (-s) package names to catch preinstalled OEM/carrier adware."""
    res = adb.shell(["pm", "list", "packages", "-s"], serial=serial, timeout=30)
    if not res.ok:
        return set()
    pkgs: Set[str] = set()
    for line in res.stdout.splitlines():
        line = line.strip()
        if line.startswith("package:"):
            pkg = line.split(":", 1)[1].strip()
            if debloater._is_valid_package_id(pkg):
                pkgs.add(pkg)
    return pkgs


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


def _bulk_query_launcher_packages(adb: ADBClient, serial: str) -> Optional[Set[str]]:
    """Fast single-call query for all packages with a home-screen launcher icon (Android 7+)."""
    res = adb.shell(
        [
            "cmd",
            "package",
            "query-activities",
            "-a",
            "android.intent.action.MAIN",
            "-c",
            "android.intent.category.LAUNCHER",
        ],
        serial=serial,
        timeout=20,
    )
    if not res.ok or "unknown" in res.combined_output.lower() or "not found" in res.combined_output.lower():
        return None
    launchers: Set[str] = set()
    for match in re.finditer(r"packageName=([A-Za-z0-9_.-]+)", res.stdout):
        launchers.add(match.group(1))
    return launchers if launchers else None


def _bulk_query_appop_allowed(adb: ADBClient, serial: str, op_name: str) -> Optional[Set[str]]:
    """Fast single-call query for packages granted a special AppOp (Android 8+)."""
    res = adb.shell(["cmd", "appops", "query-op", "--user", "0", op_name, "allow"], serial=serial, timeout=15)
    if not res.ok or "unknown" in res.combined_output.lower() or "not found" in res.combined_output.lower():
        return None
    allowed: Set[str] = set()
    for line in res.stdout.splitlines():
        pkg = line.strip()
        if pkg and "." in pkg and debloater._is_valid_package_id(pkg):
            allowed.add(pkg)
    return allowed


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
        if re.search(rf"{re.escape(perm)}.*?granted=true", text):
            found_perms.append(perm)

    return has_launcher, found_perms, installer_override


def _matches_adware_signature(pkg: str, desc_text: str) -> bool:
    if pkg in KNOWN_ADWARE_PACKAGES:
        return True
    lower_pkg = pkg.lower()
    if any(kw in lower_pkg for kw in ADWARE_PACKAGE_KEYWORDS):
        return True
    lower_desc = (desc_text or "").lower()
    ad_phrases = (
        "displays ads",
        "system ads",
        "shows ads",
        "adware",
        "in-app advertisements",
        "installs apps silently",
        "app recommendations",
    )
    return any(phrase in lower_desc for phrase in ad_phrases)


def _score_and_classify(app: ScannedApp) -> tuple[str, str, List[str]]:
    reasons: List[str] = []
    score = 0

    if app.is_adware:
        score += 3
        reasons.append("Adware / popup or silent app-recommender signature detected")
    if app.has_accessibility:
        score += 3
        reasons.append("Active Accessibility Service (can read screen / auto-tap)")
    if app.is_device_admin:
        score += 3
        reasons.append("Active Device Admin (blocks normal uninstall)")
    if app.has_launcher_icon is False:
        score += 2
        reasons.append("Hidden app (no home-screen launcher icon)")
    if app.is_sideloaded and not app.is_system_adware:
        score += 2
        source_label = app.installer or "unknown/local APK"
        reasons.append(f"Sideloaded outside Play Store (source: {source_label})")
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
        risk = "HIGH"
    elif score >= 2:
        risk = "MEDIUM"
    else:
        risk = "LOW"
        if not reasons:
            reasons.append("Installed from trusted store with normal behavior")

    if app.is_adware:
        classification = "ADWARE"
    elif risk in ("HIGH", "MEDIUM"):
        classification = "MALWARE_RISK"
    else:
        classification = "USER_APP"

    return risk, classification, reasons


def scan_user_and_suspicious_apps(
    adb: ADBClient,
    serial: str,
    protected_packages: Optional[Set[str]] = None,
    workspace_root: Optional[Path] = None,
) -> List[ScannedApp]:
    """Fast scan separating Adware, Malware/Hidden Risks, and Normal User Apps."""
    root = Path(workspace_root) if workspace_root else bootstrap.get_workspace_root()
    protected = (
        set(protected_packages)
        if protected_packages is not None
        else debloater._load_global_protected(root)
    )
    descriptions = debloater.load_app_descriptions(root)

    user_pkgs = _parse_user_packages_with_installer(adb, serial)
    system_pkgs = _get_system_packages(adb, serial)
    running_pkgs = _get_running_processes_and_services(adb, serial)
    accessibility_pkgs = _get_accessibility_packages(adb, serial)
    admin_map = _get_device_admin_components(adb, serial)

    bulk_launchers = _bulk_query_launcher_packages(adb, serial)
    bulk_overlays = _bulk_query_appop_allowed(adb, serial, "SYSTEM_ALERT_WINDOW")
    bulk_installers = _bulk_query_appop_allowed(adb, serial, "REQUEST_INSTALL_PACKAGES")
    have_bulk = bulk_launchers is not None

    # Include known preinstalled adware packages that are NOT protected
    system_adware_hits = {
        pkg
        for pkg in system_pkgs
        if pkg not in protected
        and _matches_adware_signature(pkg, descriptions.get(pkg, {}).get("desc", ""))
    }

    results: List[ScannedApp] = []
    all_targets: List[tuple[str, str, bool]] = [
        (pkg, inst, False) for pkg, inst in sorted(user_pkgs.items()) if pkg not in protected
    ] + [(pkg, "Pre-installed", True) for pkg in sorted(system_adware_hits) if pkg not in user_pkgs]

    for pkg, installer_name, is_sys_adware in all_targets:
        fname, provider, desc = debloater.describe_package(
            pkg, descriptions=descriptions, installer_pkg=installer_name
        )
        is_sideloaded = (not is_sys_adware) and (installer_name not in TRUSTED_INSTALLERS)

        risky_perms: List[str] = []
        has_launcher: Optional[bool]
        effective_installer = installer_name

        if have_bulk and not is_sys_adware:
            has_launcher = pkg in bulk_launchers  # type: ignore[operator]
            if bulk_overlays and pkg in bulk_overlays:
                risky_perms.append("android.permission.SYSTEM_ALERT_WINDOW")
            if bulk_installers and pkg in bulk_installers:
                risky_perms.append("android.permission.REQUEST_INSTALL_PACKAGES")
            # Deep dumpsys only for sideloaded / hidden / overlay / admin / accessibility candidates
            if (
                is_sideloaded
                or not has_launcher
                or pkg in accessibility_pkgs
                or pkg in admin_map
                or bool(risky_perms)
            ):
                dl_launcher, dl_perms, dl_inst = _inspect_package_details(adb, serial, pkg)
                if dl_launcher is not None:
                    has_launcher = dl_launcher
                if dl_inst is not None:
                    effective_installer = dl_inst
                    is_sideloaded = effective_installer not in TRUSTED_INSTALLERS
                for p in dl_perms:
                    if p not in risky_perms:
                        risky_perms.append(p)
        elif not is_sys_adware:
            has_launcher, risky_perms, dl_inst = _inspect_package_details(adb, serial, pkg)
            if dl_inst is not None:
                effective_installer = dl_inst
                is_sideloaded = effective_installer not in TRUSTED_INSTALLERS
        else:
            has_launcher = False

        adware_flag = is_sys_adware or _matches_adware_signature(pkg, desc) or (
            is_sideloaded and "android.permission.SYSTEM_ALERT_WINDOW" in risky_perms
        )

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
            is_adware=adware_flag,
            is_system_adware=is_sys_adware,
            friendly_name=fname,
            provider=provider,
            description=desc,
        )
        risk, classification, reasons = _score_and_classify(app)
        app.risk_level = risk
        app.classification = classification
        app.reasons = reasons
        results.append(app)

    cls_rank = {"ADWARE": 0, "MALWARE_RISK": 1, "USER_APP": 2}
    risk_rank = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    results.sort(
        key=lambda a: (
            cls_rank.get(a.classification, 3),
            risk_rank.get(a.risk_level, 3),
            a.package,
        )
    )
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
    """Force-stop and cleanly uninstall selected user-installed/adware/sideloaded apps."""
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

        adb.shell(["am", "force-stop", pkg], serial=serial, timeout=15)

        for comp in admin_map.get(pkg, []):
            adb.shell(["dpm", "remove-active-admin", comp], serial=serial, timeout=15)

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
                    "error": "Blocked by Device Admin. Deactivate it in Settings -> Security -> Device admin apps (using the Phone Mirror tab), then retry.",
                }
            )
            continue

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
