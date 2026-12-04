"""Portable scrcpy screen mirror + pure-ADB remote control for Windows and Linux."""

from __future__ import annotations

import hashlib
import json
import platform
import shlex
import shutil
import stat
import struct
import subprocess
import tarfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from src import bootstrap
from src.adb_client import ADBClient, CommandResult

SCRCPY_FALLBACK_VERSION = "v5.0.1"
SCRCPY_LATEST_API = "https://api.github.com/repos/Genymobile/scrcpy/releases/latest"

KEYCODE_MAP: Dict[str, int] = {
    "home": 3,
    "back": 4,
    "power": 26,
    "menu": 82,
    "enter": 66,
    "recents": 187,
    "wake": 224,
    "volume_up": 24,
    "volume_down": 25,
}

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
StatusCallback = Optional[Callable[[str], None]]


def get_scrcpy_dir(workspace_root: Optional[Path] = None) -> Path:
    """Return the workspace-local ./scrcpy directory."""
    root = Path(workspace_root) if workspace_root else bootstrap.get_workspace_root()
    return root / "scrcpy"


def get_scrcpy_path(workspace_root: Optional[Path] = None) -> Path:
    """Return the expected portable scrcpy executable path inside the workspace."""
    binary_name = "scrcpy.exe" if platform.system().lower() == "windows" else "scrcpy"
    return get_scrcpy_dir(workspace_root) / binary_name


def _select_scrcpy_asset_pattern() -> Tuple[str, str]:
    system = platform.system().lower()
    machine = platform.machine().lower()
    if system == "windows":
        if "arm64" in machine or "aarch64" in machine:
            return "scrcpy-winarm64-", ".zip"
        if machine in ("x86", "i386", "i686"):
            return "scrcpy-win32-", ".zip"
        return "scrcpy-win64-", ".zip"
    if system == "linux":
        return "scrcpy-linux-x86_64-", ".tar.gz"
    raise RuntimeError(
        f"Automatic scrcpy bootstrap is not configured for OS '{platform.system()}'."
    )


def _resolve_scrcpy_download() -> Tuple[str, str, str, Optional[str]]:
    """Return (asset_url, asset_name, ext, sha256sums_url) using HTTPS-only GitHub releases."""
    prefix, ext = _select_scrcpy_asset_pattern()
    try:
        req = urllib.request.Request(
            SCRCPY_LATEST_API,
            headers={"User-Agent": "suprasuta-android-provisioner"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            release = json.loads(resp.read().decode("utf-8"))
        assets = release.get("assets", [])
        sha_url = next(
            (a["browser_download_url"] for a in assets if a.get("name") == "SHA256SUMS.txt"),
            None,
        )
        for asset in assets:
            name = asset.get("name", "")
            url = asset.get("browser_download_url", "")
            if name.startswith(prefix) and name.endswith(ext) and url.startswith("https://"):
                return url, name, ext, sha_url
    except Exception:
        pass

    fallback_name = f"{prefix}{SCRCPY_FALLBACK_VERSION}{ext}"
    base = (
        f"https://github.com/Genymobile/scrcpy/releases/download/{SCRCPY_FALLBACK_VERSION}"
    )
    return f"{base}/{fallback_name}", fallback_name, ext, f"{base}/SHA256SUMS.txt"


def verify_file_sha256(file_path: Path, expected_hex: str) -> None:
    """Verify a downloaded archive matches its expected SHA-256 digest."""
    digest = hashlib.sha256()
    with Path(file_path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    actual = digest.hexdigest().lower()
    if actual != expected_hex.strip().lower():
        raise ValueError(
            f"SHA-256 verification failed for {file_path.name}: expected {expected_hex}, got {actual}"
        )


def _fetch_expected_sha256(sha_url: Optional[str], asset_name: str) -> Optional[str]:
    if not sha_url or not sha_url.startswith("https://"):
        return None
    try:
        req = urllib.request.Request(
            sha_url, headers={"User-Agent": "suprasuta-android-provisioner"}
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            text = resp.read().decode("utf-8", errors="replace")
        for line in text.splitlines():
            parts = line.strip().split()
            if len(parts) >= 2 and Path(parts[-1]).name == asset_name:
                return parts[0]
    except Exception:
        return None
    return None


def safe_extract_tar(tf: tarfile.TarFile, dest_dir: Path) -> None:
    """Extract a TarFile while guarding against Tar-Slip path traversal and unsafe links."""
    dest_resolved = Path(dest_dir).resolve()
    members = tf.getmembers()
    for member in members:
        if member.issym() or member.islnk() or member.isdev() or member.ischr() or member.isblk():
            raise ValueError(f"Unsafe tar member type rejected: {member.name}")
        member_path = Path(member.name)
        if member_path.is_absolute() or ".." in member_path.parts:
            raise ValueError(f"Unsafe tar entry path rejected: {member.name}")
        target = (dest_resolved / member_path).resolve()
        if target != dest_resolved and dest_resolved not in target.parents:
            raise ValueError(f"Tar entry escapes destination directory: {member.name}")
    tf.extractall(dest_resolved, members=members)


def _set_linux_exec_bits(target_dir: Path) -> None:
    if platform.system().lower() == "windows":
        return
    for item in target_dir.iterdir():
        if item.is_file() and item.name in ("scrcpy", "adb"):
            mode = item.stat().st_mode
            item.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def ensure_scrcpy(
    workspace_root: Optional[Path] = None,
    status_callback: StatusCallback = None,
) -> Path:
    """Silently verify or download portable scrcpy into ./scrcpy/ with SHA-256 verification."""
    root = Path(workspace_root) if workspace_root else bootstrap.get_workspace_root()
    dirs = bootstrap.ensure_workspace_dirs(root)
    scrcpy_path = get_scrcpy_path(root)
    if scrcpy_path.is_file():
        return scrcpy_path

    if platform.system().lower() == "linux":
        system_scrcpy = shutil.which("scrcpy")
        if system_scrcpy:
            return Path(system_scrcpy)

    url, asset_name, ext, sha_url = _resolve_scrcpy_download()
    if not url.startswith("https://"):
        raise ValueError(f"Insecure scrcpy URL rejected: {url}")

    archive_path = dirs["tmp"] / f"scrcpy_download{ext}"
    extract_tmp = dirs["tmp"] / "scrcpy_extract"
    dest_dir = get_scrcpy_dir(root)

    if status_callback:
        status_callback("Downloading portable screen mirror (scrcpy) into workspace...")

    try:
        urllib.request.urlretrieve(url, archive_path)
        expected_sha = _fetch_expected_sha256(sha_url, asset_name)
        if expected_sha:
            if status_callback:
                status_callback("Verifying screen mirror SHA-256 checksum...")
            verify_file_sha256(archive_path, expected_sha)

        if status_callback:
            status_callback("Extracting portable screen mirror...")

        shutil.rmtree(extract_tmp, ignore_errors=True)
        extract_tmp.mkdir(parents=True, exist_ok=True)

        if ext == ".zip":
            with zipfile.ZipFile(archive_path, "r") as zf:
                bootstrap.safe_extract_zip(zf, extract_tmp)
        else:
            with tarfile.open(archive_path, "r:gz") as tf:
                safe_extract_tar(tf, extract_tmp)

        subdirs = [p for p in extract_tmp.iterdir() if p.is_dir()]
        source_dir = subdirs[0] if len(subdirs) == 1 else extract_tmp
        shutil.rmtree(dest_dir, ignore_errors=True)
        shutil.move(str(source_dir), str(dest_dir))
        _set_linux_exec_bits(dest_dir)
    finally:
        if archive_path.exists():
            archive_path.unlink()
        shutil.rmtree(extract_tmp, ignore_errors=True)

    if not scrcpy_path.is_file():
        raise FileNotFoundError(
            f"Portable scrcpy binary was not found after extraction: {scrcpy_path}"
        )
    return scrcpy_path


def build_scrcpy_env(workspace_root: Optional[Path] = None) -> Dict[str, str]:
    """Build subprocess environment pointing scrcpy to workspace ADB and .android."""
    root = Path(workspace_root) if workspace_root else bootstrap.get_workspace_root()
    env = bootstrap.build_adb_env(root)
    env["ADB"] = str(bootstrap.get_adb_path(root).resolve())
    return env


def _parse_major_version(android_version: str) -> Optional[int]:
    digits = "".join(ch for ch in (android_version or "").split(".", 1)[0] if ch.isdigit())
    return int(digits) if digits else None


class ScreenMirrorSession:
    """Manages a live scrcpy mirror process attached to the workspace ADB server."""

    def __init__(self, workspace_root: Optional[Path] = None) -> None:
        self.workspace_root = (
            Path(workspace_root) if workspace_root else bootstrap.get_workspace_root()
        )
        self._proc: Optional[subprocess.Popen] = None
        self.serial: Optional[str] = None

    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(
        self,
        serial: str,
        title: Optional[str] = None,
        android_version: str = "",
        turn_screen_off: bool = False,
        stay_awake: bool = True,
        max_size: int = 1024,
        window_x: Optional[int] = None,
        window_y: Optional[int] = None,
        window_height: Optional[int] = None,
    ) -> subprocess.Popen:
        """Launch scrcpy for the given serial, replacing any prior session."""
        ADBClient._validate_serial(serial)
        self.stop()
        scrcpy_bin = ensure_scrcpy(self.workspace_root)
        env = build_scrcpy_env(self.workspace_root)

        cmd: List[str] = [
            str(scrcpy_bin),
            "-s",
            serial,
            "--max-size",
            str(max_size),
        ]
        if title:
            cmd.extend(["--window-title", title])
        if stay_awake:
            cmd.append("--stay-awake")
        if turn_screen_off:
            cmd.append("--turn-screen-off")

        major = _parse_major_version(android_version)
        if major is not None and major < 11:
            cmd.append("--no-audio")

        if window_x is not None:
            cmd.extend(["--window-x", str(window_x)])
        if window_y is not None:
            cmd.extend(["--window-y", str(window_y)])
        if window_height is not None:
            cmd.extend(["--window-height", str(window_height)])

        popen_kwargs: dict = {
            "env": env,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.PIPE,
        }
        if platform.system().lower() == "windows" and hasattr(subprocess, "CREATE_NO_WINDOW"):
            popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

        self.serial = serial
        self._proc = subprocess.Popen(cmd, **popen_kwargs)
        return self._proc

    def start_otg(self, title: str = "Phone USB Mouse/Keyboard (OTG)") -> subprocess.Popen:
        """Launch scrcpy in OTG HID mode (works before USB Debugging is enabled)."""
        self.stop()
        scrcpy_bin = ensure_scrcpy(self.workspace_root)
        env = build_scrcpy_env(self.workspace_root)
        cmd = [str(scrcpy_bin), "--otg", "--window-title", title]

        popen_kwargs: dict = {
            "env": env,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.PIPE,
        }
        if platform.system().lower() == "windows" and hasattr(subprocess, "CREATE_NO_WINDOW"):
            popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

        self.serial = None
        self._proc = subprocess.Popen(cmd, **popen_kwargs)
        return self._proc

    def stop(self) -> None:
        """Stop any active scrcpy mirror process cleanly."""
        if self._proc is None:
            return
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        if self._proc.stderr is not None:
            try:
                self._proc.stderr.close()
            except OSError:
                pass
        self._proc = None
        self.serial = None


def parse_png_dimensions(png_bytes: bytes) -> Optional[Tuple[int, int]]:
    """Read (width, height) from a PNG IHDR chunk without third-party dependencies."""
    if len(png_bytes) < 24 or not png_bytes.startswith(_PNG_SIGNATURE):
        return None
    width, height = struct.unpack_from(">II", png_bytes, 16)
    return int(width), int(height)


def capture_screen_png(adb: ADBClient, serial: str) -> bytes:
    """Capture a PNG screenshot of the connected Android screen via ADB."""
    try:
        data = adb.run_bytes(["exec-out", "screencap", "-p"], serial=serial, timeout=15)
        if data.startswith(_PNG_SIGNATURE):
            return data
    except Exception:
        pass

    remote_tmp = "/data/local/tmp/_suprasuta_cap.png"
    local_tmp = bootstrap.get_temp_dir(adb.workspace_root) / "_suprasuta_cap.png"
    local_tmp.parent.mkdir(parents=True, exist_ok=True)
    try:
        cap_res = adb.shell(["screencap", "-p", remote_tmp], serial=serial, timeout=15)
        if not cap_res.ok:
            raise RuntimeError(f"Failed to capture screen: {cap_res.combined_output}")
        pull_res = adb.run(["pull", remote_tmp, str(local_tmp)], serial=serial, timeout=15)
        if not pull_res.ok or not local_tmp.is_file():
            raise RuntimeError(f"Failed to pull screenshot: {pull_res.combined_output}")
        return local_tmp.read_bytes()
    finally:
        adb.shell(["rm", "-f", remote_tmp], serial=serial, timeout=10)
        if local_tmp.exists():
            local_tmp.unlink()


def tap(adb: ADBClient, serial: str, x: int, y: int) -> CommandResult:
    """Simulate a screen tap at device coordinates (x, y)."""
    return adb.shell(["input", "tap", str(int(x)), str(int(y))], serial=serial, timeout=10)


def swipe(
    adb: ADBClient,
    serial: str,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    duration_ms: int = 250,
) -> CommandResult:
    """Simulate a swipe/drag gesture between two device coordinates."""
    return adb.shell(
        [
            "input",
            "swipe",
            str(int(x1)),
            str(int(y1)),
            str(int(x2)),
            str(int(y2)),
            str(int(duration_ms)),
        ],
        serial=serial,
        timeout=15,
    )


def send_key(adb: ADBClient, serial: str, key: str | int) -> CommandResult:
    """Send a hardware/navigation keyevent (e.g. 'home', 'back', 'recents', 'wake', 'power')."""
    if isinstance(key, int) or str(key).isdigit():
        code = int(key)
    else:
        normalized = key.strip().lower()
        if normalized not in KEYCODE_MAP:
            raise ValueError(f"Unknown key '{key}'. Supported: {sorted(KEYCODE_MAP)}")
        code = KEYCODE_MAP[normalized]
    return adb.shell(["input", "keyevent", str(code)], serial=serial, timeout=10)


def send_text(adb: ADBClient, serial: str, text: str) -> CommandResult:
    """Type text safely onto the Android device via POSIX-quoted ADB input."""
    sanitized = text.replace("\r", "").replace("\n", " ").replace("\x00", "")
    if not sanitized:
        return CommandResult(0, "", "")
    encoded = sanitized.replace(" ", "%s")
    quoted = shlex.quote(encoded)
    return adb.shell(["input", "text", quoted], serial=serial, timeout=15)
