"""APK installer with older-Android flag fallback and runtime permission granting."""

from __future__ import annotations

import re
import struct
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from src.adb_client import ADBClient

_VALID_ANDROID_ID = re.compile(r"^[A-Za-z0-9_.-]+$")

DEFAULT_PERMISSIONS: List[str] = [
    "android.permission.RECORD_AUDIO",
    "android.permission.BLUETOOTH_CONNECT",
]

_RES_STRING_POOL_TYPE = 0x0001
_RES_XML_START_ELEMENT_TYPE = 0x0102


@dataclass
class InstallResult:
    """Outcome of APK installation and optional runtime permission grants."""

    apk_path: Path
    package_name: Optional[str]
    installed: bool
    used_fallback: bool
    dry_run: bool
    granted_permissions: List[str] = field(default_factory=list)
    ignored_permissions: List[Dict[str, str]] = field(default_factory=list)
    message: str = ""


def _read_axml_strings(data: bytes) -> List[str]:
    """Read the string pool from Android binary XML (AXML) bytes."""
    if len(data) < 8:
        return []
    pos = 8  # Skip XML chunk header (type, header_size, file_size)
    while pos + 8 <= len(data):
        chunk_type, header_size, chunk_size = struct.unpack_from("<HHI", data, pos)
        if chunk_size < 8 or pos + chunk_size > len(data):
            break
        if chunk_type == _RES_STRING_POOL_TYPE and pos + 28 <= len(data):
            string_count, _, flags, strings_start, _ = struct.unpack_from("<IIIII", data, pos + 8)
            is_utf8 = bool(flags & (1 << 8))
            offsets_pos = pos + header_size
            pool_base = pos + strings_start
            strings: List[str] = []
            for idx in range(string_count):
                if offsets_pos + (idx + 1) * 4 > len(data):
                    break
                rel_offset = struct.unpack_from("<I", data, offsets_pos + idx * 4)[0]
                str_pos = pool_base + rel_offset
                if str_pos >= len(data):
                    strings.append("")
                    continue
                if is_utf8:
                    # Skip char length (1 or 2 bytes) then read byte length (1 or 2 bytes)
                    u16len = data[str_pos]
                    str_pos += 2 if (u16len & 0x80) else 1
                    if str_pos >= len(data):
                        strings.append("")
                        continue
                    b_len = data[str_pos]
                    if b_len & 0x80 and str_pos + 1 < len(data):
                        b_len = ((b_len & 0x7F) << 8) | data[str_pos + 1]
                        str_pos += 2
                    else:
                        str_pos += 1
                    strings.append(data[str_pos : str_pos + b_len].decode("utf-8", errors="replace"))
                else:
                    if str_pos + 2 > len(data):
                        strings.append("")
                        continue
                    c_len = struct.unpack_from("<H", data, str_pos)[0]
                    if c_len & 0x8000 and str_pos + 4 <= len(data):
                        c_len = ((c_len & 0x7FFF) << 16) | struct.unpack_from("<H", data, str_pos + 2)[0]
                        str_pos += 4
                    else:
                        str_pos += 2
                    raw = data[str_pos : str_pos + c_len * 2]
                    strings.append(raw.decode("utf-16le", errors="replace"))
            return strings
        pos += chunk_size
    return []


def extract_package_name(apk_path: Path) -> Optional[str]:
    """Extract the Android package name from an APK's binary AndroidManifest.xml."""
    path = Path(apk_path)
    if not path.is_file():
        return None
    try:
        with zipfile.ZipFile(path, "r") as zf:
            manifest_bytes = zf.read("AndroidManifest.xml")
    except (OSError, KeyError, zipfile.BadZipFile):
        return None

    strings = _read_axml_strings(manifest_bytes)
    if not strings:
        return None

    pos = 8
    while pos + 8 <= len(manifest_bytes):
        chunk_type, header_size, chunk_size = struct.unpack_from("<HHI", manifest_bytes, pos)
        if chunk_size < 8 or pos + chunk_size > len(manifest_bytes):
            break
        if chunk_type == _RES_XML_START_ELEMENT_TYPE and pos + 36 <= len(manifest_bytes):
            elem_name_idx = struct.unpack_from("<I", manifest_bytes, pos + 20)[0]
            elem_name = strings[elem_name_idx] if elem_name_idx < len(strings) else ""
            if elem_name == "manifest":
                attr_start, attr_size, attr_count = struct.unpack_from(
                    "<HHH", manifest_bytes, pos + 24
                )
                attrs_offset = pos + 16 + attr_start
                for idx in range(attr_count):
                    entry_pos = attrs_offset + idx * attr_size
                    if entry_pos + 20 > len(manifest_bytes):
                        break
                    _, name_idx, raw_value_idx, _, _, _, typed_data = struct.unpack_from(
                        "<IIIHBBI", manifest_bytes, entry_pos
                    )
                    attr_name = strings[name_idx] if name_idx < len(strings) else ""
                    if attr_name == "package":
                        val_idx = raw_value_idx if raw_value_idx != 0xFFFFFFFF else typed_data
                        if val_idx < len(strings):
                            return strings[val_idx]
        pos += chunk_size
    return None


def _is_unsupported_bypass_flag_error(output: str) -> bool:
    lower = output.lower()
    indicators = (
        "unknown option",
        "unrecognized option",
        "invalid option",
        "bypass-low-target-sdk-block",
        "illegalargumentexception",
        "usage: adb install",
    )
    return any(token in lower for token in indicators)


def _is_unsupported_permission_error(output: str) -> bool:
    lower = output.lower()
    indicators = (
        "unknown permission",
        "not a changeable permission type",
        "neither user",
        "cannot grant",
        "illegalargumentexception",
        "securityexception",
        "unknown command",
        "usage: pm",
        "error:",
    )
    return any(token in lower for token in indicators)


def grant_permissions(
    adb: ADBClient,
    serial: str,
    package_name: str,
    permissions: Sequence[str],
    dry_run: bool = False,
) -> tuple[List[str], List[Dict[str, str]]]:
    """Grant runtime permissions to a package, ignoring unsupported ones on older Android."""
    if not _VALID_ANDROID_ID.match(package_name):
        raise ValueError(f"Invalid Android package name: {package_name!r}")

    granted: List[str] = []
    ignored: List[Dict[str, str]] = []

    for perm in permissions:
        perm = perm.strip()
        if not perm:
            continue
        if not _VALID_ANDROID_ID.match(perm):
            ignored.append({"permission": perm, "reason": "Invalid permission identifier."})
            continue
        if dry_run:
            granted.append(perm)
            continue

        res = adb.shell(["pm", "grant", package_name, perm], serial=serial, timeout=20)
        if (
            res.ok
            and "exception" not in res.combined_output.lower()
            and not _is_unsupported_permission_error(res.combined_output)
        ):
            granted.append(perm)
        else:
            ignored.append(
                {
                    "permission": perm,
                    "reason": res.combined_output or f"Exit code {res.returncode}",
                }
            )
    return granted, ignored


def install_apk(
    adb: ADBClient,
    serial: str,
    apk_path: Path,
    permissions: Optional[Sequence[str]] = None,
    package_name: Optional[str] = None,
    dry_run: bool = False,
) -> InstallResult:
    """Install an APK with automatic fallback for older Android versions and grant permissions."""
    path = Path(apk_path)
    if not path.is_file():
        raise FileNotFoundError(f"APK file not found: {path}")

    resolved_package = package_name or extract_package_name(path)

    if dry_run:
        granted, ignored = (
            grant_permissions(adb, serial, resolved_package or "<from-apk>", permissions, dry_run=True)
            if permissions
            else ([], [])
        )
        return InstallResult(
            apk_path=path,
            package_name=resolved_package,
            installed=True,
            used_fallback=False,
            dry_run=True,
            granted_permissions=granted,
            ignored_permissions=ignored,
            message=f"Dry run: would install {path.name}",
        )

    used_fallback = False
    res = adb.run(
        ["install", "-r", "--bypass-low-target-sdk-block", str(path)],
        serial=serial,
        timeout=180,
    )
    if not res.ok and _is_unsupported_bypass_flag_error(res.combined_output):
        used_fallback = True
        res = adb.run(["install", "-r", str(path)], serial=serial, timeout=180)

    if not res.ok:
        raise RuntimeError(f"Failed to install {path.name}: {res.combined_output}")

    granted: List[str] = []
    ignored: List[Dict[str, str]] = []
    if permissions and resolved_package:
        granted, ignored = grant_permissions(
            adb, serial, resolved_package, permissions, dry_run=False
        )
    elif permissions and not resolved_package:
        ignored = [
            {
                "permission": perm,
                "reason": "Could not determine package name from APK manifest.",
            }
            for perm in permissions
        ]

    return InstallResult(
        apk_path=path,
        package_name=resolved_package,
        installed=True,
        used_fallback=used_fallback,
        dry_run=False,
        granted_permissions=granted,
        ignored_permissions=ignored,
        message=res.combined_output or f"Installed {path.name}",
    )
