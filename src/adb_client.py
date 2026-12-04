"""Subprocess wrapper around portable ADB with workspace-isolated keys and temp dirs."""

from __future__ import annotations

import platform
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence

from src import bootstrap


@dataclass(frozen=True)
class DeviceInfo:
    """Represents a connected Android device reported by ADB."""

    serial: str
    status: str
    model: str = ""
    manufacturer: str = ""
    android_version: str = ""

    @property
    def display_name(self) -> str:
        parts = [p for p in (self.manufacturer, self.model) if p]
        name = " ".join(parts) if parts else self.serial
        if self.android_version:
            return f"{name} (Android {self.android_version})"
        return name


@dataclass(frozen=True)
class CommandResult:
    """Result of an ADB command invocation."""

    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    @property
    def combined_output(self) -> str:
        return "\n".join(part for part in (self.stdout.strip(), self.stderr.strip()) if part)


class ADBClient:
    """Manages ADB commands using portable workspace binaries and isolated config."""

    def __init__(self, workspace_root: Optional[Path] = None) -> None:
        self.workspace_root = (
            Path(workspace_root) if workspace_root else bootstrap.get_workspace_root()
        )
        self.adb_path = bootstrap.ensure_adb(self.workspace_root)
        self.env = bootstrap.build_adb_env(self.workspace_root)

    def _subprocess_kwargs(self) -> dict:
        kwargs: dict = {
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "env": self.env,
        }
        if platform.system().lower() == "windows" and hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        return kwargs

    @staticmethod
    def _validate_serial(serial: Optional[str]) -> None:
        if serial is None:
            return
        if not serial or serial.startswith("-") or any(c.isspace() for c in serial):
            raise ValueError(f"Invalid ADB device serial: {serial!r}")

    def run(
        self,
        args: Sequence[str],
        serial: Optional[str] = None,
        timeout: int = 60,
    ) -> CommandResult:
        """Execute an ADB command, optionally targeting a specific device serial."""
        self._validate_serial(serial)
        cmd: List[str] = [str(self.adb_path)]
        if serial:
            cmd.extend(["-s", serial])
        cmd.extend(args)

        completed = subprocess.run(cmd, timeout=timeout, **self._subprocess_kwargs())
        return CommandResult(
            returncode=completed.returncode,
            stdout=completed.stdout or "",
            stderr=completed.stderr or "",
        )

    def run_bytes(
        self,
        args: Sequence[str],
        serial: Optional[str] = None,
        timeout: int = 30,
    ) -> bytes:
        """Execute an ADB command and return raw stdout bytes (for binary streams like screencap)."""
        self._validate_serial(serial)
        cmd: List[str] = [str(self.adb_path)]
        if serial:
            cmd.extend(["-s", serial])
        cmd.extend(args)

        kwargs: dict = {
            "capture_output": True,
            "env": self.env,
        }
        if platform.system().lower() == "windows" and hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

        completed = subprocess.run(cmd, timeout=timeout, **kwargs)
        if completed.returncode != 0:
            err = (completed.stderr or b"").decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"ADB binary command failed: {err or completed.returncode}")
        return completed.stdout or b""

    def shell(
        self,
        command_args: Sequence[str],
        serial: str,
        timeout: int = 60,
    ) -> CommandResult:
        """Execute an `adb -s <serial> shell ...` command."""
        return self.run(["shell", *command_args], serial=serial, timeout=timeout)

    def start_server(self) -> CommandResult:
        """Silently ensure the ADB server daemon is running."""
        return self.run(["start-server"], timeout=30)

    def connect_wireless(self, host_port: str) -> CommandResult:
        """Connect ADB over Wi-Fi to `ip:port`."""
        cleaned = host_port.strip()
        if not re.match(r"^[A-Za-z0-9._-]+:\d{1,5}$", cleaned):
            raise ValueError(f"Invalid Wi-Fi ADB address (expected ip:port): {host_port!r}")
        self.start_server()
        return self.run(["connect", cleaned], timeout=15)

    def pair_wireless(self, host_port: str, pairing_code: str) -> CommandResult:
        """Pair Wireless Debugging (`ip:port` + 6-digit pairing code) on Android 11+."""
        cleaned = host_port.strip()
        code = pairing_code.strip()
        if not re.match(r"^[A-Za-z0-9._-]+:\d{1,5}$", cleaned):
            raise ValueError(f"Invalid pairing address (expected ip:port): {host_port!r}")
        if not re.match(r"^\d{4,10}$", code):
            raise ValueError("Invalid wireless pairing code.")
        self.start_server()
        return self.run(["pair", cleaned, code], timeout=20)

    def switch_to_wireless(self, serial: str, port: int = 5555) -> str:
        """Enable ADB over TCP/IP on a USB-connected phone and connect to its Wi-Fi IP."""
        ip_res = self.shell(["ip", "route"], serial=serial, timeout=10)
        ip_addr = ""
        for match in re.finditer(r"src\s+(\d+\.\d+\.\d+\.\d+)", ip_res.stdout):
            ip_addr = match.group(1)
            break
        if not ip_addr:
            addr_res = self.shell(["ip", "addr", "show", "wlan0"], serial=serial, timeout=10)
            m = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)/", addr_res.stdout)
            if m:
                ip_addr = m.group(1)
        if not ip_addr:
            raise RuntimeError("Could not detect phone's Wi-Fi IP address. Ensure phone is on Wi-Fi.")

        tcp_res = self.run(["tcpip", str(port)], serial=serial, timeout=15)
        if not tcp_res.ok:
            raise RuntimeError(f"Failed to enable TCP/IP mode: {tcp_res.combined_output}")

        target = f"{ip_addr}:{port}"
        conn_res = self.run(["connect", target], timeout=15)
        if not conn_res.ok or "unable" in conn_res.combined_output.lower():
            raise RuntimeError(f"Could not connect to {target}: {conn_res.combined_output}")
        return target

    def diagnose_usb_state(self) -> Optional[str]:
        """Return a helpful diagnostic hint if a phone is in Fastboot or missing a USB driver."""
        fastboot_bin = self.adb_path.with_name(
            "fastboot.exe" if platform.system().lower() == "windows" else "fastboot"
        )
        if fastboot_bin.is_file():
            try:
                fb = subprocess.run(
                    [str(fastboot_bin), "devices"],
                    timeout=5,
                    **self._subprocess_kwargs(),
                )
                if fb.returncode == 0 and fb.stdout.strip():
                    return (
                        "Device detected in Fastboot/Bootloader mode (not normal Android). "
                        "Hold the Power button for ~12 seconds to reboot into Android OS."
                    )
            except Exception:
                pass

        if platform.system().lower() == "windows":
            try:
                ps_cmd = (
                    "Get-PnpDevice -PresentOnly | "
                    "Where-Object { $_.Status -eq 'Error' -or $_.Class -eq 'WPD' } | "
                    "ForEach-Object { "
                    "$p = $_ | Get-PnpDeviceProperty -KeyName 'DEVPKEY_Device_CompatibleIds','DEVPKEY_Device_ProblemCode' -ErrorAction SilentlyContinue; "
                    "$c = ($p | Where-Object KeyName -eq 'DEVPKEY_Device_CompatibleIds').Data -join ','; "
                    "$code = ($p | Where-Object KeyName -eq 'DEVPKEY_Device_ProblemCode').Data; "
                    "if ($_.Status -eq 'Error' -and $c -match 'SubClass_42') { Write-Output ('ERR|' + $_.FriendlyName + '|' + $c + '|' + $code) } "
                    "elseif ($_.Class -eq 'WPD' -and $c -match 'MTP') { Write-Output ('MTP|' + $_.FriendlyName + '|' + $_.InstanceId) } "
                    "}"
                )
                kwargs = self._subprocess_kwargs()
                res = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", ps_cmd],
                    timeout=8,
                    **kwargs,
                )
                for line in (res.stdout or "").splitlines():
                    parts = line.strip().split("|")
                    if len(parts) >= 4 and parts[0] == "ERR":
                        _, name, compat, code = parts[:4]
                        if "Prot_03" in compat:
                            return (
                                f"Detected '{name}' in Fastboot/Bootloader mode (Windows driver missing, code {code}). "
                                "Hold the phone's Power button for ~12 seconds to reboot normally into Android OS."
                            )
                        return (
                            f"Detected '{name}' in Android USB mode without a Windows driver (code {code}). "
                            "Install the manufacturer/Google ADB USB driver and ensure the phone is unlocked."
                        )
                    if len(parts) >= 3 and parts[0] == "MTP":
                        name = parts[1]
                        return (
                            f"Detected '{name}' in File Transfer (MTP) mode only — USB Debugging is not active on USB yet. "
                            "On Xiaomi/MIUI: turn ON 'USB debugging' (wait for the 10s warning countdown and tap OK) "
                            "+ 'USB debugging (Security settings)', then replug — or connect via Wi-Fi ADB above."
                        )
            except Exception:
                pass
        return None

    def get_prop(self, serial: str, prop_name: str) -> str:
        """Read a single Android system property safely."""
        res = self.shell(["getprop", prop_name], serial=serial, timeout=15)
        return res.stdout.strip() if res.ok else ""

    def list_devices(self) -> List[DeviceInfo]:
        """Return all connected devices with status, model, manufacturer, and Android version."""
        self.start_server()
        res = self.run(["devices", "-l"], timeout=20)
        if not res.ok:
            raise RuntimeError(f"Failed to list ADB devices: {res.combined_output}")

        devices: List[DeviceInfo] = []
        for raw_line in res.stdout.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("List of devices attached") or line.startswith("*"):
                continue

            parts = line.split()
            if len(parts) < 2:
                continue

            serial, status = parts[0], parts[1]
            model = ""
            manufacturer = ""
            android_version = ""

            for token in parts[2:]:
                if token.startswith("model:"):
                    model = token.split(":", 1)[1].replace("_", " ")

            if status == "device":
                prop_model = self.get_prop(serial, "ro.product.model")
                if prop_model:
                    model = prop_model
                manufacturer = self.get_prop(serial, "ro.product.manufacturer")
                android_version = self.get_prop(serial, "ro.build.version.release")

            devices.append(
                DeviceInfo(
                    serial=serial,
                    status=status,
                    model=model,
                    manufacturer=manufacturer,
                    android_version=android_version,
                )
            )
        return devices
