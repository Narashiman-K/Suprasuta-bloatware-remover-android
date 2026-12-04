"""Silent portable ADB bootstrap and D-drive workspace directory management."""

from __future__ import annotations

import os
import platform
import stat
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Dict, Optional

PLATFORM_TOOLS_URLS: Dict[str, str] = {
    "windows": "https://dl.google.com/android/repository/platform-tools-latest-windows.zip",
    "linux": "https://dl.google.com/android/repository/platform-tools-latest-linux.zip",
}

StatusCallback = Optional[Callable[[str], None]]


def get_workspace_root() -> Path:
    """Return the root directory of the project workspace."""
    return Path(__file__).resolve().parent.parent


def get_android_user_home(workspace_root: Optional[Path] = None) -> Path:
    """Return the workspace-local .android directory path."""
    root = Path(workspace_root) if workspace_root else get_workspace_root()
    return root / ".android"


def get_temp_dir(workspace_root: Optional[Path] = None) -> Path:
    """Return the workspace-local .tmp directory path."""
    root = Path(workspace_root) if workspace_root else get_workspace_root()
    return root / ".tmp"


def get_logs_dir(workspace_root: Optional[Path] = None) -> Path:
    """Return the workspace-local logs directory path."""
    root = Path(workspace_root) if workspace_root else get_workspace_root()
    return root / "logs"


def get_adb_path(workspace_root: Optional[Path] = None) -> Path:
    """Return the expected portable adb binary path inside the workspace."""
    root = Path(workspace_root) if workspace_root else get_workspace_root()
    binary_name = "adb.exe" if platform.system().lower() == "windows" else "adb"
    return root / "platform-tools" / binary_name


def ensure_workspace_dirs(workspace_root: Optional[Path] = None) -> Dict[str, Path]:
    """Ensure all workspace-local runtime directories exist."""
    root = Path(workspace_root) if workspace_root else get_workspace_root()
    dirs = {
        "android": get_android_user_home(root),
        "tmp": get_temp_dir(root),
        "logs": get_logs_dir(root),
        "apks": root / "apks",
    }
    for path in dirs.values():
        path.mkdir(parents=True, exist_ok=True)
    return dirs


def build_adb_env(workspace_root: Optional[Path] = None) -> Dict[str, str]:
    """Build subprocess environment dict keeping all ADB/temp state in the workspace."""
    root = Path(workspace_root) if workspace_root else get_workspace_root()
    dirs = ensure_workspace_dirs(root)
    env = os.environ.copy()
    env["ANDROID_USER_HOME"] = str(dirs["android"].resolve())
    env["TEMP"] = str(dirs["tmp"].resolve())
    env["TMP"] = str(dirs["tmp"].resolve())
    return env


def safe_extract_zip(zf: zipfile.ZipFile, dest_dir: Path) -> None:
    """Extract a ZipFile while guarding against Zip-Slip path traversal."""
    dest_resolved = Path(dest_dir).resolve()
    for info in zf.infolist():
        member_path = Path(info.filename)
        if member_path.is_absolute() or ".." in member_path.parts:
            raise ValueError(f"Unsafe zip entry path rejected: {info.filename}")
        target = (dest_resolved / member_path).resolve()
        if target != dest_resolved and dest_resolved not in target.parents:
            raise ValueError(f"Zip entry escapes destination directory: {info.filename}")
    zf.extractall(dest_resolved)


def _get_download_url() -> str:
    system = platform.system().lower()
    if system not in PLATFORM_TOOLS_URLS:
        raise RuntimeError(
            f"Unsupported operating system '{platform.system()}' for automatic ADB download."
        )
    url = PLATFORM_TOOLS_URLS[system]
    if not url.startswith("https://"):
        raise ValueError(f"Insecure download URL rejected: {url}")
    return url


def _set_executable_permissions(platform_tools_dir: Path) -> None:
    if platform.system().lower() == "windows":
        return
    if not platform_tools_dir.is_dir():
        return
    for candidate in platform_tools_dir.iterdir():
        if candidate.is_file():
            mode = candidate.stat().st_mode
            candidate.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def ensure_adb(
    workspace_root: Optional[Path] = None,
    status_callback: StatusCallback = None,
) -> Path:
    """Silently verify or download portable ADB into ./platform-tools/."""
    root = Path(workspace_root) if workspace_root else get_workspace_root()
    dirs = ensure_workspace_dirs(root)
    adb_path = get_adb_path(root)

    if adb_path.is_file():
        return adb_path

    url = _get_download_url()
    zip_path = dirs["tmp"] / "platform-tools.zip"

    if status_callback:
        status_callback("Downloading portable Android tools into workspace...")

    try:
        urllib.request.urlretrieve(url, zip_path)
        if status_callback:
            status_callback("Extracting portable Android tools...")
        with zipfile.ZipFile(zip_path, "r") as zf:
            safe_extract_zip(zf, root)
        _set_executable_permissions(root / "platform-tools")
    finally:
        if zip_path.exists():
            zip_path.unlink()

    if not adb_path.is_file():
        raise FileNotFoundError(
            f"Portable ADB was not found at expected path after extraction: {adb_path}"
        )
    return adb_path
