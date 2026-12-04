"""Subprocess wrapper around portable ADB with workspace-isolated keys and temp dirs."""

from __future__ import annotations

import platform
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
