"""Safe, reversible, profile-driven Android bloatware debloater."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Collection, Dict, List, Optional, Set, Tuple

from src import bootstrap
from src.adb_client import ADBClient, DeviceInfo

ProgressHook = Optional[Callable[[int, int, str], None]]


@dataclass(frozen=True)
class BloatwareProfile:
    """Loaded debloat profile containing categorized targets and protected packages."""

    name: str
    categories: Dict[str, List[str]]
    protected: Set[str]


@dataclass(frozen=True)
class SafeCandidate:
    """An installed package verified safe to remove, ready for user selection."""

    package: str
    category: str
    is_basic_default: bool = True
    friendly_name: str = ""
    provider: str = ""
    description: str = ""


@dataclass
class DebloatResult:
    """Summary of a debloat or dry-run operation."""

    serial: str
    dry_run: bool
    matched: List[Tuple[str, str]] = field(default_factory=list)
    removed: List[Dict[str, str]] = field(default_factory=list)
    skipped_protected: List[str] = field(default_factory=list)
    kept_by_user: List[str] = field(default_factory=list)
    failed: List[Dict[str, str]] = field(default_factory=list)
    log_path: Optional[Path] = None


@dataclass
class RestoreResult:
    """Summary of restoring previously uninstalled packages."""

    serial: str
    dry_run: bool
    restored: List[str] = field(default_factory=list)
    failed: List[Dict[str, str]] = field(default_factory=list)
    log_path: Optional[Path] = None


_VALID_ANDROID_PKG = re.compile(r"^[A-Za-z0-9_.-]+$")


def _sanitize_serial(serial: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", serial)


def _is_valid_package_id(pkg: str) -> bool:
    return bool(pkg and not pkg.startswith("-") and _VALID_ANDROID_PKG.match(pkg))


def get_device_log_path(serial: str, logs_dir: Optional[Path] = None) -> Path:
    """Return the per-device removal log path."""
    target_dir = Path(logs_dir) if logs_dir else bootstrap.get_logs_dir()
    return target_dir / f"{_sanitize_serial(serial)}_removed.json"


def load_profile(profile_path: Path) -> BloatwareProfile:
    """Load and validate a debloat JSON profile."""
    path = Path(profile_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    categories: Dict[str, List[str]] = {
        cat: list(pkgs) for cat, pkgs in data.get("categories", {}).items()
    }
    protected: Set[str] = set(data.get("protected", []))
    return BloatwareProfile(
        name=data.get("name", path.stem),
        categories=categories,
        protected=protected,
    )


def _parse_android_major(android_version: str) -> Optional[int]:
    match = re.match(r"^\s*(\d+)", android_version or "")
    if not match:
        return None
    major = int(match.group(1))
    if major < 5:
        return 5
    if major > 15:
        return 15
    return major


def _load_global_protected(root: Path) -> Set[str]:
    protected: Set[str] = set()
    for rel in (
        Path("profiles/default_bloatware.json"),
        Path("profiles/brands/all_brands_recommended.json"),
    ):
        candidate = root / rel
        if candidate.is_file():
            protected.update(load_profile(candidate).protected)
    return protected


def resolve_profile_for_device(
    device: Optional[DeviceInfo] = None,
    workspace_root: Optional[Path] = None,
    mode: str = "basic",
) -> BloatwareProfile:
    """Build a strictly safe profile for Basic or Advanced mode, tailored to Android version."""
    root = Path(workspace_root) if workspace_root else bootstrap.get_workspace_root()
    normalized_mode = mode.strip().lower()
    if normalized_mode not in ("basic", "advanced"):
        raise ValueError(f"Unsupported mode '{mode}'. Use 'basic' or 'advanced'.")

    protected = _load_global_protected(root)
    major = _parse_android_major(device.android_version) if device else None

    version_profile: Optional[BloatwareProfile] = None
    if major is not None:
        ver_path = root / "profiles" / "android_versions" / f"android_{major}.json"
        if ver_path.is_file():
            version_profile = load_profile(ver_path)
            protected.update(version_profile.protected)

    if normalized_mode == "basic":
        default_path = root / "profiles" / "default_bloatware.json"
        base = load_profile(default_path)
        categories = {
            cat: [pkg for pkg in pkgs if pkg not in protected]
            for cat, pkgs in base.categories.items()
        }
        return BloatwareProfile(
            name=f"{base.name} (Basic Safe Mode)",
            categories=categories,
            protected=protected,
        )

    if version_profile is not None:
        return BloatwareProfile(
            name=f"{version_profile.name} (Advanced Safe List)",
            categories=version_profile.categories,
            protected=protected,
        )

    all_brands_path = root / "profiles" / "brands" / "all_brands_recommended.json"
    if all_brands_path.is_file():
        full = load_profile(all_brands_path)
        return BloatwareProfile(
            name=f"{full.name} (Advanced Safe List)",
            categories=full.categories,
            protected=protected | full.protected,
        )

    fallback = load_profile(root / "profiles" / "default_bloatware.json")
    return BloatwareProfile(
        name=fallback.name,
        categories=fallback.categories,
        protected=protected | fallback.protected,
    )


def get_installed_packages(adb: ADBClient, serial: str) -> Set[str]:
    """Query all installed packages for user 0 on the target device."""
    res = adb.shell(["pm", "list", "packages"], serial=serial, timeout=45)
    if not res.ok:
        raise RuntimeError(f"Unable to list packages on {serial}: {res.combined_output}")

    packages: Set[str] = set()
    for line in res.stdout.splitlines():
        line = line.strip()
        if line.startswith("package:"):
            packages.add(line.split(":", 1)[1].strip())
    return packages


def plan_debloat(
    installed_packages: Set[str],
    profile: BloatwareProfile,
) -> Tuple[List[Tuple[str, str]], List[str]]:
    """Compute safe packages to remove and any profile targets blocked by protection."""
    matched: List[Tuple[str, str]] = []
    skipped_protected: List[str] = []
    seen: Set[str] = set()

    for category, packages in profile.categories.items():
        for pkg in packages:
            if pkg in seen or not _is_valid_package_id(pkg):
                continue
            seen.add(pkg)
            if pkg in profile.protected:
                if pkg in installed_packages:
                    skipped_protected.append(pkg)
                continue
            if pkg in installed_packages:
                matched.append((pkg, category))

    return matched, skipped_protected


_DESC_CACHE: Optional[Dict[str, Dict[str, str]]] = None


def load_app_descriptions(workspace_root: Optional[Path] = None) -> Dict[str, Dict[str, str]]:
    """Load plain-English app names, providers, and descriptions from profiles/app_descriptions.json."""
    global _DESC_CACHE
    if _DESC_CACHE is not None and workspace_root is None:
        return _DESC_CACHE
    root = Path(workspace_root) if workspace_root else bootstrap.get_workspace_root()
    desc_path = root / "profiles" / "app_descriptions.json"
    if not desc_path.is_file():
        return {}
    try:
        loaded = json.loads(desc_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if workspace_root is None:
        _DESC_CACHE = loaded
    return loaded


def infer_provider_label(pkg: str, category: str = "", installer_pkg: str = "") -> str:
    """Return a clear, non-technical origin label (Google, Phone Maker, Carrier, or Outsider)."""
    p = pkg.lower()
    if p.startswith("com.google.") or category == "google":
        return "Google"
    if "carrier" in category or any(
        x in p for x in ("verizon", "vzw", ".att", "att.", "tmobile", "sprint", "orange", "vodafone", "docomo", "logiadeck")
    ):
        return "Mobile Carrier"
    if p.startswith(("com.samsung", "com.sec.", "com.osp.app", "com.knox")):
        return "Phone Maker (Samsung)"
    if p.startswith(("com.miui", "com.xiaomi", "com.mi.", "miui.", "com.redmi", "com.poco")):
        return "Phone Maker (Xiaomi)"
    if p.startswith(("com.oppo", "com.coloros", "com.oplus", "com.heytap", "com.nearme", "com.realme", "com.finshell")):
        return "Phone Maker (OPPO / Realme)"
    if p.startswith(("com.oneplus", "net.oneplus", "cn.oneplus")):
        return "Phone Maker (OnePlus)"
    if p.startswith(("com.vivo", "com.bbk", "com.iqoo")):
        return "Phone Maker (Vivo)"
    if p.startswith("com.motorola"):
        return "Phone Maker (Motorola)"
    if p.startswith(("com.lenovo", "com.zui")):
        return "Phone Maker (Lenovo)"
    if p.startswith(("com.huawei", "com.hihonor", "com.honor")):
        return "Phone Maker (Huawei / Honor)"
    if p.startswith("com.android."):
        return "Android System (AOSP)"
    if installer_pkg == "com.android.vending":
        return "Outsider / Play Store App"
    return "Outsider / Third-Party"


def describe_package(
    pkg: str,
    descriptions: Optional[Dict[str, Dict[str, str]]] = None,
    category: str = "",
    installer_pkg: str = "",
) -> Tuple[str, str, str]:
    """Return (friendly_name, provider, plain_english_description) for any package."""
    catalog = descriptions if descriptions is not None else load_app_descriptions()
    entry = catalog.get(pkg)
    tail = pkg.split(".")[-1].replace("_", " ").replace("-", " ").title()
    if entry:
        name = entry.get("name") or tail
        provider = entry.get("provider") or infer_provider_label(pkg, category, installer_pkg)
        desc = entry.get("desc") or f"Pre-installed component ({tail})."
        return name, provider, desc

    provider = infer_provider_label(pkg, category, installer_pkg)
    cat_note = f" ({category})" if category else ""
    return tail, provider, f"Installed app component{cat_note} from {provider}."


def scan_safe_candidates(
    adb: ADBClient,
    serial: str,
    device: Optional[DeviceInfo] = None,
    mode: str = "basic",
    profile: Optional[BloatwareProfile] = None,
    workspace_root: Optional[Path] = None,
) -> Tuple[List[SafeCandidate], List[str]]:
    """Return installed safe-to-remove candidates for user review, never risky packages."""
    root = Path(workspace_root) if workspace_root else bootstrap.get_workspace_root()
    active_profile = profile or resolve_profile_for_device(
        device=device, workspace_root=root, mode=mode
    )
    basic_profile = resolve_profile_for_device(
        device=device, workspace_root=root, mode="basic"
    )
    basic_pkgs = {
        pkg
        for pkgs in basic_profile.categories.values()
        for pkg in pkgs
        if pkg not in active_profile.protected
    }
    descriptions = load_app_descriptions(root)

    installed = get_installed_packages(adb, serial)
    matched, skipped_protected = plan_debloat(installed, active_profile)
    candidates: List[SafeCandidate] = []
    for pkg, cat in matched:
        fname, provider, desc = describe_package(pkg, descriptions=descriptions, category=cat)
        candidates.append(
            SafeCandidate(
                package=pkg,
                category=cat,
                is_basic_default=(mode == "basic" or pkg in basic_pkgs),
                friendly_name=fname,
                provider=provider,
                description=desc,
            )
        )
    return candidates, skipped_protected


def _write_removal_log(
    serial: str,
    newly_removed: List[Dict[str, str]],
    logs_dir: Optional[Path] = None,
) -> Path:
    log_path = get_device_log_path(serial, logs_dir)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    existing_entries: List[Dict[str, str]] = []
    if log_path.is_file():
        try:
            existing_data = json.loads(log_path.read_text(encoding="utf-8"))
            existing_entries = list(existing_data.get("removed", []))
        except (json.JSONDecodeError, OSError):
            existing_entries = []

    merged_by_pkg: Dict[str, Dict[str, str]] = {
        entry["package"]: entry for entry in existing_entries if "package" in entry
    }
    for entry in newly_removed:
        merged_by_pkg[entry["package"]] = entry

    payload = {
        "serial": serial,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "removed": list(merged_by_pkg.values()),
    }
    tmp_path = log_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp_path.replace(log_path)
    return log_path


def debloat_device(
    adb: ADBClient,
    serial: str,
    profile_path: Optional[Path] = None,
    dry_run: bool = False,
    logs_dir: Optional[Path] = None,
    progress_callback: ProgressHook = None,
    profile: Optional[BloatwareProfile] = None,
    selected_packages: Optional[Collection[str]] = None,
) -> DebloatResult:
    """Safely uninstall selected safe-list packages for user 0 and log removals."""
    if profile is not None:
        active_profile = profile
    elif profile_path is not None:
        active_profile = load_profile(profile_path)
    else:
        raise ValueError("Either profile_path or profile must be provided.")

    installed = get_installed_packages(adb, serial)
    safe_matched, skipped_protected = plan_debloat(installed, active_profile)

    if selected_packages is not None:
        allowed_selection = set(selected_packages)
        matched = [(pkg, cat) for pkg, cat in safe_matched if pkg in allowed_selection]
        kept_by_user = [pkg for pkg, _ in safe_matched if pkg not in allowed_selection]
    else:
        matched = safe_matched
        kept_by_user = []

    result = DebloatResult(
        serial=serial,
        dry_run=dry_run,
        matched=matched,
        skipped_protected=skipped_protected,
        kept_by_user=kept_by_user,
    )

    total = len(matched)
    for index, (pkg, category) in enumerate(matched, start=1):
        if pkg in active_profile.protected:
            result.skipped_protected.append(pkg)
            continue

        if progress_callback:
            action = "Previewing" if dry_run else "Removing"
            progress_callback(index, total, f"{action} {pkg} ({index}/{total})...")

        if dry_run:
            continue

        res = adb.shell(["pm", "uninstall", "-k", "--user", "0", pkg], serial=serial, timeout=30)
        output_lower = res.combined_output.lower()
        if res.ok and "failure" not in output_lower:
            result.removed.append(
                {
                    "package": pkg,
                    "category": category,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            )
        else:
            result.failed.append(
                {
                    "package": pkg,
                    "error": res.combined_output or f"Exit code {res.returncode}",
                }
            )

    if not dry_run and result.removed:
        result.log_path = _write_removal_log(serial, result.removed, logs_dir=logs_dir)

    return result


def _is_restore_success(res) -> bool:
    output_lower = res.combined_output.lower()
    return res.ok and "failure" not in output_lower and "unknown" not in output_lower


def _restore_single_package(adb: ADBClient, serial: str, pkg: str):
    """Restore a package on Android 7+ (`cmd`), falling back cleanly for Android 5/6."""
    res = adb.shell(["cmd", "package", "install-existing", pkg], serial=serial, timeout=30)
    if _is_restore_success(res):
        return res

    # Android 5/6 fallback 1: pm install-existing
    pm_res = adb.shell(["pm", "install-existing", pkg], serial=serial, timeout=30)
    if _is_restore_success(pm_res):
        return pm_res

    # Android 5/6 fallback 2: locate system APK path and install for user 0
    path_res = adb.shell(["pm", "path", pkg], serial=serial, timeout=15)
    for line in path_res.stdout.splitlines():
        line = line.strip()
        if line.startswith("package:"):
            apk_on_device = line.split(":", 1)[1].strip()
            inst_res = adb.shell(
                ["pm", "install", "-r", "--user", "0", apk_on_device],
                serial=serial,
                timeout=60,
            )
            if _is_restore_success(inst_res):
                return inst_res
            return inst_res

    return pm_res if pm_res.combined_output else res


def restore_device(
    adb: ADBClient,
    serial: str,
    dry_run: bool = False,
    logs_dir: Optional[Path] = None,
) -> RestoreResult:
    """Restore previously removed packages recorded in logs/<serial>_removed.json."""
    log_path = get_device_log_path(serial, logs_dir)
    if not log_path.is_file():
        raise FileNotFoundError(f"No removal log found for device '{serial}' at {log_path}")

    data = json.loads(log_path.read_text(encoding="utf-8"))
    entries = data.get("removed", [])

    result = RestoreResult(serial=serial, dry_run=dry_run, log_path=log_path)
    for entry in entries:
        pkg = entry.get("package")
        if not pkg or not _is_valid_package_id(pkg):
            continue
        if dry_run:
            result.restored.append(pkg)
            continue

        res = _restore_single_package(adb, serial, pkg)
        if _is_restore_success(res):
            result.restored.append(pkg)
        else:
            result.failed.append(
                {
                    "package": pkg,
                    "error": res.combined_output or f"Exit code {res.returncode}",
                }
            )

    return result
