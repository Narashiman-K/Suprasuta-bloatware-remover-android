"""Friendly Guided Setup Wizard with Auto-Mirror & Remote Control (Tkinter + CLI fallback)."""

from __future__ import annotations

import platform
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from src import (
    APP_COPYRIGHT,
    APP_NAME,
    APP_VERSION,
    bootstrap,
    debloater,
    pipeline,
    scanner,
    screen_mirror,
)
from src.adb_client import ADBClient, DeviceInfo


def _find_default_apk(workspace_root: Path) -> Optional[Path]:
    apks_dir = workspace_root / "apks"
    if not apks_dir.is_dir():
        return None
    candidates = sorted(apks_dir.glob("*.apk"))
    return candidates[0] if candidates else None


def _format_summary(result: pipeline.PipelineResult) -> str:
    lines: List[str] = []
    mode_label = "Preview (Dry Run — no changes made)" if result.dry_run else "Setup Complete"
    lines.append(f"{mode_label} for {result.device.display_name}")
    lines.append("")

    if result.dry_run:
        lines.append(f"• Safe bloatware apps selected to remove: {len(result.debloat.matched)}")
    else:
        lines.append(f"• Bloatware apps removed: {len(result.debloat.removed)}")
        if result.debloat.failed:
            lines.append(f"• Apps that could not be removed: {len(result.debloat.failed)}")
    if result.debloat.kept_by_user:
        lines.append(f"• Safe apps kept by your choice: {len(result.debloat.kept_by_user)}")
    lines.append(
        f"• Essential system apps kept protected: {len(result.debloat.skipped_protected)}"
    )

    if result.install:
        if result.dry_run:
            lines.append(f"• App ready to install: {result.install.apk_path.name}")
        else:
            fallback_note = " (legacy Android mode)" if result.install.used_fallback else ""
            lines.append(f"• App installed: {result.install.apk_path.name}{fallback_note}")
        if result.install.granted_permissions:
            lines.append(
                f"• Permissions granted: {', '.join(result.install.granted_permissions)}"
            )
        if result.install.ignored_permissions:
            ignored_names = [item["permission"] for item in result.install.ignored_permissions]
            lines.append(
                f"• Permissions skipped (not needed/supported): {', '.join(ignored_names)}"
            )
    else:
        lines.append("• App install: Skipped (no APK selected)")

    if result.debloat.log_path:
        lines.append("")
        lines.append(f"Restore log saved to: {result.debloat.log_path}")

    return "\n".join(lines)


def _run_cli_wizard(workspace_root: Path) -> int:
    """Interactive terminal wizard fallback when Tkinter or a GUI display is unavailable."""
    print(f"=== {APP_NAME}  Version: {APP_VERSION} ===")
    print(f"{APP_COPYRIGHT}\n")
    print("Step 1/5: Preparing tools...")
    bootstrap.ensure_adb(workspace_root, status_callback=lambda msg: print(f"  {msg}"))
    try:
        screen_mirror.ensure_scrcpy(
            workspace_root, status_callback=lambda msg: print(f"  {msg}")
        )
        has_scrcpy = True
    except Exception:
        has_scrcpy = False
    adb = ADBClient(workspace_root=workspace_root)
    print("Tools ready.\n")

    print("Step 2/5: Connect your Android tablet or phone:")
    print("  1. Open Settings -> About tablet (or About phone)")
    print("  2. Tap 'Build number' 7 times until developer mode is enabled")
    print("  3. Go Back -> Developer options -> Turn ON 'USB debugging'")
    print("  4. Plug in the USB cable")
    print("  (Broken screen? If USB debugging is already on, just plug in the cable.")
    print("   Otherwise use a USB OTG mouse once to tap 'Allow'.)")
    print("Waiting silently for your device...")

    selected: Optional[DeviceInfo] = None
    prompted_auth = False
    while True:
        devices = adb.list_devices()
        ready = [d for d in devices if d.status == "device"]
        unauth = [d for d in devices if d.status == "unauthorized"]
        if ready:
            selected = ready[0]
            break
        if unauth and not prompted_auth:
            print(
                "\nStep 3/5: Look at your Android screen now.\n"
                "Check 'Always allow from this computer' and tap 'Allow' / 'OK'."
            )
            prompted_auth = True
        time.sleep(2)

    mirror = screen_mirror.ScreenMirrorSession(workspace_root)
    if has_scrcpy:
        try:
            mirror.start(
                serial=selected.serial,
                title=f"Phone Mirror - {selected.display_name}",
                android_version=selected.android_version,
            )
            print(f"\nScreen mirror started for {selected.display_name}.")
        except Exception as exc:
            print(f"\nCould not start scrcpy mirror: {exc}")

    try:
        print(f"\nStep 4/5: Detected {selected.display_name} [{selected.serial}]")
        mode_choice = input(
            "Choose safety profile: [1] Basic (Default), [2] Advanced (Full Safe List) (default 1): "
        ).strip()
        mode = "advanced" if mode_choice == "2" else "basic"

        candidates, _ = debloater.scan_safe_candidates(
            adb=adb,
            serial=selected.serial,
            device=selected,
            mode=mode,
            workspace_root=workspace_root,
        )
        print(
            f"\nSafe-to-remove apps found ({len(candidates)}) — core system apps are protected:"
        )
        for idx, cand in enumerate(candidates, start=1):
            mark = "*" if cand.is_basic_default else " "
            print(f"  [{idx:3d}] ({mark}) {cand.package} [{cand.category}]")

        selected_pkgs: List[str] = [c.package for c in candidates if c.is_basic_default]
        if candidates:
            sel_input = input(
                "\nType 'all' to select all, 'none' to keep all, numbers to remove (e.g. 1,3,5), "
                "or Enter for default (*): "
            ).strip().lower()
            if sel_input == "all":
                selected_pkgs = [c.package for c in candidates]
            elif sel_input == "none":
                selected_pkgs = []
            elif sel_input:
                picked = []
                for token in sel_input.split(","):
                    token = token.strip()
                    if token.isdigit():
                        i = int(token) - 1
                        if 0 <= i < len(candidates):
                            picked.append(candidates[i].package)
                selected_pkgs = picked

        default_apk = _find_default_apk(workspace_root)
        apk_prompt = f"\nAPK path [{default_apk if default_apk else 'none'}]: "
        entered_apk = input(apk_prompt).strip()
        apk_path: Optional[Path] = Path(entered_apk) if entered_apk else default_apk

        choice = input(
            "Choose action: [1] Safe Dry Run Preview, [2] Start Setup (default 2): "
        ).strip()
        dry_run = choice == "1"

        print("\nStep 5/5: Running...")

        def _on_progress(_step: str, percent: int, msg: str) -> None:
            print(f"  [{percent:3d}%] {msg}")

        result = pipeline.run_provisioning_pipeline(
            serial=selected.serial,
            apk_path=apk_path,
            dry_run=dry_run,
            workspace_root=workspace_root,
            progress_callback=_on_progress,
            adb_client=adb,
            mode=mode,
            selected_packages=selected_pkgs,
        )
        print("\n" + _format_summary(result))

        if not dry_run and result.debloat.log_path:
            undo = input(
                "\nType 'undo' to restore removed apps, or press Enter to finish: "
            ).strip()
            if undo.lower() == "undo":
                restore_res = debloater.restore_device(
                    adb, selected.serial, logs_dir=bootstrap.get_logs_dir(workspace_root)
                )
                print(f"Restored {len(restore_res.restored)} app(s).")
    finally:
        mirror.stop()

    return 0


def launch_wizard(workspace_root: Optional[Path] = None) -> int:
    """Launch the Tkinter Guided Setup Wizard with Auto-Mirror, falling back to CLI if headless."""
    root_dir = Path(workspace_root) if workspace_root else bootstrap.get_workspace_root()

    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
    except Exception:
        return _run_cli_wizard(root_dir)

    try:
        tk_root = tk.Tk()
    except tk.TclError:
        return _run_cli_wizard(root_dir)

    class GuidedWizardApp:
        def __init__(self, master: tk.Tk) -> None:
            self.master = master
            self.master.title(f"{APP_NAME}   Version: {APP_VERSION}")
            self.master.geometry("760x660")
            self.master.minsize(680, 580)
            self.master.protocol("WM_DELETE_WINDOW", self._on_close)

            self.header_logo_photo: Optional[tk.PhotoImage] = None
            self.window_icon_photo: Optional[tk.PhotoImage] = None
            self._load_logo()
            self._apply_theme()

            self._closing = False
            self._poll_after_id: Optional[str] = None
            self._embed_after_id: Optional[str] = None

            self.adb: Optional[ADBClient] = None
            self.scrcpy_ready = False
            self.mirror_session = screen_mirror.ScreenMirrorSession(root_dir)
            self.auto_mirrored_serial: Optional[str] = None

            self.devices: List[DeviceInfo] = []
            self.selected_device: Optional[DeviceInfo] = None
            self.last_result: Optional[pipeline.PipelineResult] = None
            self.polling_active = False
            self.poll_in_flight = False
            self.current_step = 1

            self.candidates: List[debloater.SafeCandidate] = []
            self.pkg_vars: Dict[str, tk.BooleanVar] = {}
            self.scan_generation = 0

            self.scanned_apps: List[scanner.ScannedApp] = []
            self.suspicious_vars: Dict[str, tk.BooleanVar] = {}
            self.suspicious_scan_gen = 0
            self.suspicious_filter_var = tk.StringVar(value="")
            self.suspicious_filter_var.trace_add(
                "write", lambda *_a: self._render_suspicious_list()
            )
            self.suspicious_status_var = tk.StringVar(
                value="Click 'Scan User & Hidden Apps' to inspect sideloaded/background apps."
            )

            # Embedded mirror state
            self.mirror_pane_visible = False
            self.mirror_refresh_in_flight = False
            self.mirror_scale: int = 4
            self.mirror_photo: Optional[tk.PhotoImage] = None
            self.mirror_image_rect: Optional[Tuple[int, int, int, int]] = None
            self.drag_start: Optional[Tuple[int, int]] = None

            self.apk_var = tk.StringVar(value=str(_find_default_apk(root_dir) or ""))
            self.device_var = tk.StringVar()
            self.mode_var = tk.StringVar(value="basic")
            self.filter_var = tk.StringVar(value="")
            self.filter_var.trace_add("write", lambda *_a: self._render_filtered_checklist())
            self.selection_count_var = tk.StringVar(value="Scanning safe apps on device...")
            self.prep_status_var = tk.StringVar(value="Preparing tools...")
            self.progress_var = tk.IntVar(value=0)
            self.progress_msg_var = tk.StringVar(value="Starting...")

            self.auto_scrcpy_var = tk.BooleanVar(value=True)
            self.turn_screen_off_var = tk.BooleanVar(value=False)
            self.live_embed_var = tk.BooleanVar(value=True)
            self.mirror_status_var = tk.StringVar(value="Connect a phone to start mirroring.")
            self.type_text_var = tk.StringVar()
            self.usb_hint_var = tk.StringVar(value="")
            self.wifi_addr_var = tk.StringVar(value="")
            self.wifi_code_var = tk.StringVar(value="")
            self.diag_counter = 0

            self._build_layout()
            self._show_step(1)
            self._start_step1_bootstrap()

        def _load_logo(self) -> None:
            logo_path = root_dir / "assets" / "logo_64.png"
            if not logo_path.is_file():
                return
            try:
                icon_img = tk.PhotoImage(file=str(logo_path))
                self.window_icon_photo = icon_img
                self.master.iconphoto(True, icon_img)
            except Exception:
                self.window_icon_photo = None

        def _apply_theme(self) -> None:
            try:
                style = ttk.Style(self.master)
                available = style.theme_names()
                if platform.system().lower() == "windows" and "vista" in available:
                    style.theme_use("vista")
                elif "clam" in available:
                    style.theme_use("clam")
                style.configure("Accent.TButton", font=("Segoe UI", 9, "bold"))
            except Exception:
                pass

        def _ui_call(self, fn: Callable[[], None]) -> None:
            if self._closing:
                return
            try:
                self.master.after(0, lambda: None if self._closing else fn())
            except tk.TclError:
                pass

        def _cancel_after(self, attr: str) -> None:
            after_id = getattr(self, attr, None)
            if after_id is not None:
                try:
                    self.master.after_cancel(after_id)
                except tk.TclError:
                    pass
                setattr(self, attr, None)

        def _on_close(self) -> None:
            self._closing = True
            self.polling_active = False
            self.live_embed_var.set(False)
            self._cancel_after("_poll_after_id")
            self._cancel_after("_embed_after_id")
            self.mirror_session.stop()
            try:
                self.master.destroy()
            except tk.TclError:
                pass

        def _build_layout(self) -> None:
            # Bottom copyright footer
            footer = tk.Frame(self.master, bg="#f3f4f6", padx=16, pady=6)
            footer.pack(side="bottom", fill="x")
            tk.Label(
                footer,
                text=APP_COPYRIGHT,
                fg="#4b5563",
                bg="#f3f4f6",
                font=("Segoe UI", 8),
            ).pack(side="left")

            self.main_split = ttk.Frame(self.master, padding=16)
            self.main_split.pack(fill="both", expand=True)

            self.left_pane = ttk.Frame(self.main_split)
            self.left_pane.pack(side="left", fill="both", expand=True)

            self.step_label = ttk.Label(self.left_pane, text="", font=("Segoe UI", 11, "bold"))
            self.step_label.pack(anchor="w", pady=(0, 12))

            self.content_frame = ttk.Frame(self.left_pane)
            self.content_frame.pack(fill="both", expand=True)

            self.right_pane = ttk.LabelFrame(
                self.main_split,
                text="Live Phone Mirror & Remote Control",
                padding=10,
            )
            self._build_mirror_pane()

        def _build_mirror_pane(self) -> None:
            top_controls = ttk.Frame(self.right_pane)
            top_controls.pack(fill="x", pady=(0, 6))

            ttk.Checkbutton(
                top_controls,
                text="Auto-launch 60 FPS Mirror (scrcpy)",
                variable=self.auto_scrcpy_var,
            ).pack(anchor="w")
            ttk.Checkbutton(
                top_controls,
                text="Turn off physical phone screen (broken screen / save battery)",
                variable=self.turn_screen_off_var,
                command=self._restart_scrcpy_if_active,
            ).pack(anchor="w")
            ttk.Checkbutton(
                top_controls,
                text="In-app screen preview (auto-pauses while 60 FPS mirror is open)",
                variable=self.live_embed_var,
                command=self._on_toggle_live_embed,
            ).pack(anchor="w")

            scrcpy_btns = ttk.Frame(self.right_pane)
            scrcpy_btns.pack(fill="x", pady=(4, 6))
            ttk.Button(
                scrcpy_btns,
                text="Open 60 FPS Mirror",
                command=lambda: self._start_scrcpy_for_selected(force=True),
            ).pack(side="left", padx=(0, 6))
            ttk.Button(
                scrcpy_btns,
                text="Stop 60 FPS",
                command=self._stop_scrcpy,
            ).pack(side="left", padx=(0, 6))
            ttk.Button(
                scrcpy_btns,
                text="Capture Snapshot",
                command=self._refresh_embedded_once,
            ).pack(side="left")

            ttk.Label(
                self.right_pane,
                textvariable=self.mirror_status_var,
                font=("Segoe UI", 8),
                wraplength=330,
            ).pack(anchor="w", pady=(0, 6))

            canvas_frame = ttk.Frame(self.right_pane, relief="sunken", borderwidth=1)
            canvas_frame.pack(fill="both", expand=True)

            self.mirror_canvas = tk.Canvas(
                canvas_frame,
                width=300,
                height=440,
                bg="#18181b",
                highlightthickness=0,
                cursor="hand2",
            )
            self.mirror_canvas.pack(fill="both", expand=True)
            self.mirror_canvas.bind("<ButtonPress-1>", self._on_canvas_press)
            self.mirror_canvas.bind("<ButtonRelease-1>", self._on_canvas_release)

            nav_row = ttk.Frame(self.right_pane)
            nav_row.pack(fill="x", pady=(8, 4))
            for label, key in (
                ("Back", "back"),
                ("Home", "home"),
                ("Recents", "recents"),
                ("Wake", "wake"),
                ("Power", "power"),
            ):
                ttk.Button(
                    nav_row,
                    text=label,
                    width=7,
                    command=lambda k=key: self._send_remote_key(k),
                ).pack(side="left", padx=2)

            type_row = ttk.Frame(self.right_pane)
            type_row.pack(fill="x", pady=(4, 0))
            entry = ttk.Entry(type_row, textvariable=self.type_text_var)
            entry.pack(side="left", fill="x", expand=True, padx=(0, 4))
            entry.bind("<Return>", lambda _e: self._send_remote_text())
            ttk.Button(type_row, text="Type", width=6, command=self._send_remote_text).pack(
                side="left"
            )

        def _show_mirror_pane(self, show: bool) -> None:
            if show and not self.mirror_pane_visible:
                self.mirror_pane_visible = True
                self.right_pane.pack(side="right", fill="both", padx=(14, 0))
                self.master.geometry("1140x700")
                self._schedule_embedded_refresh(300)
            elif not show and self.mirror_pane_visible:
                self.mirror_pane_visible = False
                self._cancel_after("_embed_after_id")
                self.right_pane.pack_forget()
                self.master.geometry("760x660")

        def _clear_content(self) -> None:
            for child in self.content_frame.winfo_children():
                child.destroy()

        def _show_step(self, step: int) -> None:
            self.current_step = step
            self.polling_active = step in (2, 3)
            if not self.polling_active:
                self._cancel_after("_poll_after_id")
            self._clear_content()

            titles = {
                1: "Step 1 of 5 — Preparing Tools",
                2: "Step 2 of 5 — Connect Your Android Device",
                3: "Step 3 of 5 — Allow Connection on Your Device",
                4: "Step 4 of 5 — Choose Safe Apps to Remove & Mirror",
                5: "Step 5 of 5 — Setup Progress & Summary",
            }
            self.step_label.config(text=titles[step])
            self._show_mirror_pane(step in (4, 5))

            if step == 1:
                self._build_step1()
            elif step == 2:
                self._build_step2()
            elif step == 3:
                self._build_step3()
            elif step == 4:
                self._build_step4()
            elif step == 5:
                self._build_step5()

        def _build_step1(self) -> None:
            ttk.Label(
                self.content_frame,
                textvariable=self.prep_status_var,
                font=("Segoe UI", 11),
            ).pack(anchor="w", pady=(20, 12))
            bar = ttk.Progressbar(self.content_frame, mode="indeterminate", length=420)
            bar.pack(anchor="w")
            bar.start(12)
            ttk.Label(
                self.content_frame,
                text=(
                    "Preparing portable ADB & Screen Mirror inside this workspace.\n"
                    "Supports Android 5 through 15+ on Windows and Linux."
                ),
            ).pack(anchor="w", pady=(14, 0))

        def _start_step1_bootstrap(self) -> None:
            def worker() -> None:
                try:
                    bootstrap.ensure_adb(
                        root_dir,
                        status_callback=lambda msg: self._ui_call(
                            lambda m=msg: self.prep_status_var.set(m)
                        ),
                    )
                    try:
                        screen_mirror.ensure_scrcpy(
                            root_dir,
                            status_callback=lambda msg: self._ui_call(
                                lambda m=msg: self.prep_status_var.set(m)
                            ),
                        )
                        self.scrcpy_ready = True
                    except Exception:
                        self.scrcpy_ready = False

                    client = ADBClient(workspace_root=root_dir)
                    client.start_server()
                    self.adb = client
                    self._ui_call(self._on_bootstrap_ready)
                except Exception as exc:
                    self._ui_call(lambda e=exc: self._on_bootstrap_error(e))

            threading.Thread(target=worker, daemon=True).start()

        def _on_bootstrap_ready(self) -> None:
            self._show_step(2)
            self._schedule_device_poll(delay_ms=200)

        def _on_bootstrap_error(self, exc: Exception) -> None:
            messagebox.showerror(
                "Setup Error",
                f"Could not prepare portable Android tools:\n{exc}",
            )

        def _build_step2(self) -> None:
            instructions = (
                "Follow these steps on your Android tablet or phone (Android 5+):\n\n"
                "1. Open Settings.\n"
                "2. Tap About tablet (or About phone).\n"
                "   (On some devices, tap Software information first.)\n"
                "3. Tap Build number 7 times until you see 'You are now a developer!'.\n"
                "4. Tap Back to Settings, then open Developer options\n"
                "   (check under System if you do not see it right away).\n"
                "5. Turn ON USB debugging.\n"
                "6. Plug the USB cable into your Android device and this computer."
            )
            ttk.Label(
                self.content_frame,
                text=instructions,
                justify="left",
                font=("Segoe UI", 10),
            ).pack(anchor="w", pady=(6, 12))

            broken_box = ttk.LabelFrame(
                self.content_frame,
                text="Broken Screen or Wireless Connection",
                padding=10,
            )
            broken_box.pack(fill="x", pady=(0, 10))
            ttk.Label(
                broken_box,
                text=(
                    "• If USB Debugging was ALREADY enabled: plug in the USB cable — mirroring starts automatically.\n"
                    "• If the screen is completely dead & USB Debugging is OFF: connect a USB-C HDMI + USB Mouse "
                    "hub to a monitor/TV to unlock and enable USB or Wireless Debugging once."
                ),
                wraplength=650,
                justify="left",
                font=("Segoe UI", 9),
            ).pack(anchor="w")

            broken_btns = ttk.Frame(broken_box)
            broken_btns.pack(anchor="w", pady=(6, 6))
            ttk.Button(
                broken_btns,
                text="Broken Screen Step-by-Step Guide",
                command=self._show_broken_screen_guide,
            ).pack(side="left", padx=(0, 8))
            if self.scrcpy_ready and platform.system().lower() == "linux":
                ttk.Button(
                    broken_btns,
                    text="Try USB Mouse Mode (OTG)",
                    command=self._launch_otg_mode,
                ).pack(side="left")

            wifi_row = ttk.Frame(broken_box)
            wifi_row.pack(fill="x", pady=(2, 0))
            ttk.Label(wifi_row, text="Wi-Fi ADB (IP:Port):").pack(side="left", padx=(0, 4))
            ttk.Entry(wifi_row, textvariable=self.wifi_addr_var, width=20).pack(
                side="left", padx=(0, 6)
            )
            ttk.Label(wifi_row, text="Pair Code (if first time):").pack(
                side="left", padx=(0, 4)
            )
            ttk.Entry(wifi_row, textvariable=self.wifi_code_var, width=10).pack(
                side="left", padx=(0, 6)
            )
            ttk.Button(
                wifi_row, text="Connect Wi-Fi", command=self._connect_wireless_adb
            ).pack(side="left")

            status_row = ttk.Frame(self.content_frame)
            status_row.pack(anchor="w", fill="x")
            bar = ttk.Progressbar(status_row, mode="indeterminate", length=220)
            bar.pack(side="left")
            bar.start(14)
            ttk.Label(
                status_row,
                text="  Waiting automatically for your device...",
                font=("Segoe UI", 9, "italic"),
            ).pack(side="left")

            ttk.Label(
                self.content_frame,
                textvariable=self.usb_hint_var,
                foreground="#b45309",
                wraplength=660,
                justify="left",
                font=("Segoe UI", 9, "bold"),
            ).pack(anchor="w", pady=(8, 0))

        def _build_step3(self) -> None:
            ttk.Label(
                self.content_frame,
                text="Look at your Android screen now.",
                font=("Segoe UI", 12, "bold"),
            ).pack(anchor="w", pady=(12, 10))
            ttk.Label(
                self.content_frame,
                text=(
                    "A popup titled 'Allow USB debugging?' should appear on your tablet or phone.\n\n"
                    "1. Check the box 'Always allow from this computer'.\n"
                    "2. Tap 'Allow' or 'OK'.\n\n"
                    "As soon as you tap Allow, your phone screen will mirror here automatically.\n"
                    "(If your touchscreen is broken, plug a USB mouse via OTG to click Allow once.)"
                ),
                justify="left",
                font=("Segoe UI", 10),
            ).pack(anchor="w", pady=(0, 18))
            bar = ttk.Progressbar(self.content_frame, mode="indeterminate", length=300)
            bar.pack(anchor="w")
            bar.start(14)
            ttk.Button(
                self.content_frame,
                text="Broken Screen Step-by-Step Guide",
                command=self._show_broken_screen_guide,
            ).pack(anchor="w", pady=(14, 0))

        def _show_broken_screen_guide(self) -> None:
            messagebox.showinfo(
                "Broken Screen Guide",
                "1. If the phone is stuck in Fastboot/Bootloader mode or not appearing:\n"
                "   Hold the Power button for ~12 seconds to reboot normally into Android.\n\n"
                "2. If the screen is completely black/broken and USB Debugging is OFF:\n"
                "   • Plug a USB-C HDMI + USB Mouse hub into the phone and a TV/monitor "
                "(supported on Motorola Edge 50 Pro and many USB-C phones).\n"
                "   • Unlock the phone (fingerprint or USB keyboard/mouse).\n"
                "   • Open Settings -> Developer options and turn ON 'USB debugging' and 'Wireless debugging'.\n"
                "   • Either enter the Wi-Fi IP:Port above to connect without unplugging the monitor, "
                "or plug into your PC and click Allow using an OTG USB mouse.",
            )

        def _connect_wireless_adb(self) -> None:
            if not self.adb:
                return
            addr = self.wifi_addr_var.get().strip()
            code = self.wifi_code_var.get().strip()
            if not addr:
                messagebox.showinfo(
                    "Wi-Fi ADB",
                    "Enter the IP:Port shown under Developer options -> Wireless debugging on your phone.",
                )
                return

            def worker() -> None:
                try:
                    if code:
                        pair_res = self.adb.pair_wireless(addr, code)
                        if not pair_res.ok:
                            self._ui_call(
                                lambda msg=pair_res.combined_output: messagebox.showwarning(
                                    "Wireless Pairing Failed", msg
                                )
                            )
                            return
                        self._ui_call(
                            lambda: messagebox.showinfo(
                                "Paired!",
                                "Wireless pairing succeeded! Now enter the main Wireless debugging IP:Port "
                                "(without a Pair Code) and click 'Connect Wi-Fi'.",
                            )
                        )
                        return

                    conn_res = self.adb.connect_wireless(addr)
                    if not conn_res.ok or "unable" in conn_res.combined_output.lower():
                        self._ui_call(
                            lambda msg=conn_res.combined_output: messagebox.showwarning(
                                "Wi-Fi Connect Failed", msg
                            )
                        )
                except Exception as exc:
                    self._ui_call(
                        lambda e=exc: messagebox.showwarning("Wi-Fi ADB Error", str(e))
                    )

            threading.Thread(target=worker, daemon=True).start()

        def _launch_otg_mode(self) -> None:
            try:
                proc = self.mirror_session.start_otg()
            except Exception as exc:
                messagebox.showwarning(
                    "OTG Mode Unavailable",
                    f"Could not start OTG mode automatically:\n{exc}\n\n"
                    "Plug a regular USB mouse (or USB-C HDMI + mouse hub) directly into the phone.",
                )
                return

            def _check_otg_health() -> None:
                time.sleep(0.8)
                rc = proc.poll()
                if rc is not None:
                    err_text = ""
                    if proc.stderr is not None:
                        try:
                            err_text = proc.stderr.read().decode("utf-8", errors="replace").strip()
                        except Exception:
                            err_text = ""
                    short_err = err_text.splitlines()[-1] if err_text else f"Exit code {rc}"
                    self._ui_call(
                        lambda msg=short_err: messagebox.showwarning(
                            "OTG Mode Could Not Open Device",
                            f"scrcpy --otg could not open the phone directly on Windows ({msg}).\n\n"
                            "For a completely broken/black screen:\n"
                            "1. Plug a USB-C HDMI + USB Mouse hub into the phone & a monitor/TV "
                            "(phones like Motorola Edge 50 Pro support USB-C video out).\n"
                            "2. Unlock the phone with the mouse/keyboard, enable USB debugging, then reconnect to this PC.",
                        )
                    )
                else:
                    self._ui_call(
                        lambda: messagebox.showinfo(
                            "USB Mouse Mode (OTG) Active",
                            "OTG control window is running! Click inside it to control your phone as a USB mouse/keyboard.",
                        )
                    )

            threading.Thread(target=_check_otg_health, daemon=True).start()

        def _schedule_device_poll(self, delay_ms: int = 2000) -> None:
            if not self.polling_active or self._closing:
                return
            self._cancel_after("_poll_after_id")
            self._poll_after_id = self.master.after(delay_ms, self._poll_devices_once)

        def _poll_devices_once(self) -> None:
            self._poll_after_id = None
            if not self.polling_active or self.poll_in_flight or self.adb is None:
                return
            self.poll_in_flight = True
            self.diag_counter += 1
            run_diag = self.current_step == 2 and (self.diag_counter == 1 or self.diag_counter % 3 == 0)

            def worker() -> None:
                try:
                    found = self.adb.list_devices() if self.adb else []
                except Exception:
                    found = []
                hint: Optional[str] = None
                if not found and run_diag and self.adb:
                    try:
                        hint = self.adb.diagnose_usb_state() or ""
                    except Exception:
                        hint = ""
                self._ui_call(lambda devs=found, h=hint: self._handle_polled_devices(devs, h))

            threading.Thread(target=worker, daemon=True).start()

        def _handle_polled_devices(
            self, devices: List[DeviceInfo], hint: Optional[str] = None
        ) -> None:
            self.poll_in_flight = False
            if not self.polling_active or self._closing:
                return

            self.devices = devices
            ready = [d for d in devices if d.status == "device"]
            unauth = [d for d in devices if d.status == "unauthorized"]

            if ready:
                self.usb_hint_var.set("")
                self.selected_device = ready[0]
                self._show_step(4)
                return

            if unauth:
                self.usb_hint_var.set("")
                if self.current_step != 3:
                    self._show_step(3)
                self._schedule_device_poll(2000)
                return

            if hint is not None:
                self.usb_hint_var.set(hint)

            if self.current_step == 3:
                self._show_step(2)
            self._schedule_device_poll(2000)

        def _bind_mousewheel(self, widget: tk.Widget, target_canvas: Optional[tk.Canvas] = None) -> None:
            canvas_ref = target_canvas or self.canvas

            def _on_mousewheel(event: object) -> None:
                delta = getattr(event, "delta", 0)
                num = getattr(event, "num", 0)
                if delta:
                    canvas_ref.yview_scroll(int(-1 * (delta / 120)), "units")
                elif num == 4:
                    canvas_ref.yview_scroll(-3, "units")
                elif num == 5:
                    canvas_ref.yview_scroll(3, "units")

            def _bind(_e: object) -> None:
                canvas_ref.bind_all("<MouseWheel>", _on_mousewheel)
                canvas_ref.bind_all("<Button-4>", _on_mousewheel)
                canvas_ref.bind_all("<Button-5>", _on_mousewheel)

            def _unbind(_e: object) -> None:
                canvas_ref.unbind_all("<MouseWheel>")
                canvas_ref.unbind_all("<Button-4>")
                canvas_ref.unbind_all("<Button-5>")

            widget.bind("<Enter>", _bind)
            widget.bind("<Leave>", _unbind)

        def _build_step4(self) -> None:
            ready = [d for d in self.devices if d.status == "device"]
            if not ready:
                self._show_step(2)
                self._schedule_device_poll(200)
                return

            if self.selected_device is None or self.selected_device.serial not in {
                d.serial for d in ready
            }:
                self.selected_device = ready[0]

            top_row = ttk.Frame(self.content_frame)
            top_row.pack(fill="x", pady=(0, 8))
            ttk.Label(
                top_row,
                text="Connected Device:",
                font=("Segoe UI", 10, "bold"),
            ).pack(side="left")

            if len(ready) == 1:
                dev = ready[0]
                ttk.Label(
                    top_row,
                    text=f"  {dev.display_name}  [{dev.serial}]",
                    font=("Segoe UI", 10),
                ).pack(side="left")
            else:
                labels = [f"{d.display_name} [{d.serial}]" for d in ready]
                self.device_var.set(labels[0])
                combo = ttk.Combobox(
                    top_row,
                    textvariable=self.device_var,
                    values=labels,
                    state="readonly",
                    width=45,
                )
                combo.pack(side="left", padx=(8, 0))

                def _on_select(_event: object) -> None:
                    idx = combo.current()
                    if 0 <= idx < len(ready):
                        self.selected_device = ready[idx]
                        self._scan_device_candidates()
                        self._scan_suspicious_apps()
                        self._auto_start_mirror_for_device()

                combo.bind("<<ComboboxSelected>>", _on_select)

            notebook = ttk.Notebook(self.content_frame)
            notebook.pack(fill="both", expand=True, pady=(0, 8))

            tab_bloat = ttk.Frame(notebook, padding=8)
            tab_malware = ttk.Frame(notebook, padding=8)
            notebook.add(tab_bloat, text="Safe Bloatware Removal")
            notebook.add(tab_malware, text="Sideloaded & Suspicious Apps")

            # --- Tab 1: Safe Bloatware Removal ---
            mode_frame = ttk.LabelFrame(
                tab_bloat,
                text="Safety Mode (Strictly Safe-List Only)",
                padding=8,
            )
            mode_frame.pack(fill="x", pady=(0, 8))

            ttk.Radiobutton(
                mode_frame,
                text="Basic (Default) — Everyday safe bloatware (social, media, shopping, carrier apps)",
                variable=self.mode_var,
                value="basic",
                command=self._scan_device_candidates,
            ).pack(anchor="w")
            ttk.Radiobutton(
                mode_frame,
                text="Advanced — Full verified safe list for this Android version (still safe-list only)",
                variable=self.mode_var,
                value="advanced",
                command=self._scan_device_candidates,
            ).pack(anchor="w", pady=(2, 0))

            ttk.Label(
                tab_bloat,
                text=(
                    "Check apps to REMOVE, or uncheck any app you want to KEEP. "
                    "Essential system, screen, audio, Wi-Fi, Bluetooth, keyboard, and launcher apps "
                    "are locked and never shown."
                ),
                wraplength=660,
                font=("Segoe UI", 8),
            ).pack(anchor="w", pady=(0, 6))

            ctrl_row = ttk.Frame(tab_bloat)
            ctrl_row.pack(fill="x", pady=(0, 6))
            ttk.Button(ctrl_row, text="Select All", command=self._select_all_safe).pack(
                side="left", padx=(0, 6)
            )
            ttk.Button(
                ctrl_row, text="Keep All", command=self._deselect_all_safe
            ).pack(side="left", padx=(0, 6))
            ttk.Button(
                ctrl_row, text="Defaults", command=self._reset_safe_defaults
            ).pack(side="left", padx=(0, 10))
            ttk.Label(ctrl_row, text="Filter:").pack(side="left", padx=(0, 4))
            ttk.Entry(ctrl_row, textvariable=self.filter_var, width=16).pack(
                side="left", padx=(0, 10)
            )
            ttk.Label(
                ctrl_row,
                textvariable=self.selection_count_var,
                font=("Segoe UI", 9, "bold"),
            ).pack(side="left")

            list_container = ttk.Frame(tab_bloat, relief="sunken", borderwidth=1)
            list_container.pack(fill="both", expand=True, pady=(0, 8))

            self.canvas = tk.Canvas(list_container, highlightthickness=0, height=160)
            scrollbar = ttk.Scrollbar(
                list_container, orient="vertical", command=self.canvas.yview
            )
            self.checklist_inner = ttk.Frame(self.canvas)
            self.checklist_inner.bind(
                "<Configure>",
                lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")),
            )
            self.canvas_window = self.canvas.create_window(
                (0, 0), window=self.checklist_inner, anchor="nw"
            )
            self.canvas.bind(
                "<Configure>",
                lambda e: self.canvas.itemconfigure(self.canvas_window, width=e.width),
            )
            self.canvas.configure(yscrollcommand=scrollbar.set)
            self.canvas.pack(side="left", fill="both", expand=True)
            scrollbar.pack(side="right", fill="y")
            self._bind_mousewheel(self.canvas, self.canvas)
            self._bind_mousewheel(self.checklist_inner, self.canvas)

            ttk.Label(
                tab_bloat,
                text="App to Install (.apk, optional):",
                font=("Segoe UI", 9, "bold"),
            ).pack(anchor="w", pady=(0, 3))

            apk_row = ttk.Frame(tab_bloat)
            apk_row.pack(fill="x", pady=(0, 8))
            ttk.Entry(apk_row, textvariable=self.apk_var, width=54).pack(
                side="left", fill="x", expand=True
            )
            ttk.Button(apk_row, text="Browse...", command=self._browse_apk).pack(
                side="left", padx=(8, 0)
            )

            btn_row = ttk.Frame(tab_bloat)
            btn_row.pack(anchor="w")
            ttk.Button(
                btn_row,
                text="Preview Only (Safe Dry Run)",
                command=lambda: self._start_run(dry_run=True),
            ).pack(side="left", padx=(0, 10))
            ttk.Button(
                btn_row,
                text="Start Setup",
                style="Accent.TButton",
                command=lambda: self._start_run(dry_run=False),
            ).pack(side="left", padx=(0, 10))
            ttk.Button(
                btn_row,
                text="Refresh Device",
                command=self._refresh_from_step4,
            ).pack(side="left")

            # --- Tab 2: Sideloaded & Suspicious Apps Scanner ---
            ttk.Label(
                tab_malware,
                text=(
                    "Detects user-installed & sideloaded APKs, hidden apps (no launcher icon), "
                    "active background services, Accessibility abuse, and Device Admin locks. "
                    "System-protected OS apps are never touched."
                ),
                wraplength=660,
                font=("Segoe UI", 8),
            ).pack(anchor="w", pady=(0, 6))

            sus_top = ttk.Frame(tab_malware)
            sus_top.pack(fill="x", pady=(0, 6))
            ttk.Button(
                sus_top,
                text="Scan User & Hidden Apps",
                style="Accent.TButton",
                command=self._scan_suspicious_apps,
            ).pack(side="left", padx=(0, 6))
            ttk.Button(
                sus_top,
                text="Select High/Medium Risk",
                command=self._select_risky_apps,
            ).pack(side="left", padx=(0, 6))
            ttk.Button(
                sus_top,
                text="Select All",
                command=self._select_all_suspicious,
            ).pack(side="left", padx=(0, 6))
            ttk.Button(
                sus_top,
                text="Keep All",
                command=self._deselect_all_suspicious,
            ).pack(side="left", padx=(0, 8))

            sus_filter_row = ttk.Frame(tab_malware)
            sus_filter_row.pack(fill="x", pady=(0, 6))
            ttk.Label(sus_filter_row, text="Filter:").pack(side="left", padx=(0, 4))
            ttk.Entry(
                sus_filter_row, textvariable=self.suspicious_filter_var, width=22
            ).pack(side="left", padx=(0, 10))
            ttk.Label(
                sus_filter_row,
                textvariable=self.suspicious_status_var,
                font=("Segoe UI", 8, "bold"),
            ).pack(side="left")

            sus_container = ttk.Frame(tab_malware, relief="sunken", borderwidth=1)
            sus_container.pack(fill="both", expand=True, pady=(0, 8))

            self.sus_canvas = tk.Canvas(sus_container, highlightthickness=0, height=200)
            sus_scroll = ttk.Scrollbar(
                sus_container, orient="vertical", command=self.sus_canvas.yview
            )
            self.sus_inner = ttk.Frame(self.sus_canvas)
            self.sus_inner.bind(
                "<Configure>",
                lambda _e: self.sus_canvas.configure(
                    scrollregion=self.sus_canvas.bbox("all")
                ),
            )
            self.sus_canvas_win = self.sus_canvas.create_window(
                (0, 0), window=self.sus_inner, anchor="nw"
            )
            self.sus_canvas.bind(
                "<Configure>",
                lambda e: self.sus_canvas.itemconfigure(
                    self.sus_canvas_win, width=e.width
                ),
            )
            self.sus_canvas.configure(yscrollcommand=sus_scroll.set)
            self.sus_canvas.pack(side="left", fill="both", expand=True)
            sus_scroll.pack(side="right", fill="y")
            self._bind_mousewheel(self.sus_canvas, self.sus_canvas)
            self._bind_mousewheel(self.sus_inner, self.sus_canvas)

            sus_actions = ttk.Frame(tab_malware)
            sus_actions.pack(anchor="w")
            ttk.Button(
                sus_actions,
                text="Preview Removal (Dry Run)",
                command=lambda: self._remove_selected_suspicious(dry_run=True),
            ).pack(side="left", padx=(0, 10))
            ttk.Button(
                sus_actions,
                text="Force-Stop & Remove Selected Apps",
                style="Accent.TButton",
                command=lambda: self._remove_selected_suspicious(dry_run=False),
            ).pack(side="left")

            self._scan_device_candidates()
            self._auto_start_mirror_for_device()

        def _auto_start_mirror_for_device(self) -> None:
            if not self.selected_device:
                return
            if self.auto_scrcpy_var.get() and self.scrcpy_ready:
                if (
                    self.auto_mirrored_serial != self.selected_device.serial
                    or not self.mirror_session.is_running()
                ):
                    self._start_scrcpy_for_selected(force=False)
            self._refresh_embedded_once()

        def _start_scrcpy_for_selected(self, force: bool = False) -> None:
            if not self.selected_device:
                return
            dev = self.selected_device
            if (
                not force
                and self.mirror_session.is_running()
                and self.mirror_session.serial == dev.serial
            ):
                return

            try:
                self.master.update_idletasks()
                win_x = self.master.winfo_x() + self.master.winfo_width() + 12
                win_y = max(20, self.master.winfo_y())
                win_h = max(560, self.master.winfo_height())
            except Exception:
                win_x = None
                win_y = None
                win_h = 660

            def worker() -> None:
                try:
                    self.mirror_session.start(
                        serial=dev.serial,
                        title=f"Phone Mirror — {dev.display_name}",
                        android_version=dev.android_version,
                        turn_screen_off=self.turn_screen_off_var.get(),
                        window_x=win_x,
                        window_y=win_y,
                        window_height=win_h,
                    )
                    self.auto_mirrored_serial = dev.serial
                    self._ui_call(
                        lambda: self.mirror_status_var.set(
                            "60 FPS mirror running! Control smoothly in the mirror window or click Capture Snapshot here."
                        )
                    )
                except Exception as exc:
                    self._ui_call(
                        lambda e=exc: self.mirror_status_var.set(
                            f"Using in-app mirror (scrcpy unavailable: {e})"
                        )
                    )

            threading.Thread(target=worker, daemon=True).start()

        def _stop_scrcpy(self) -> None:
            self.mirror_session.stop()
            self.mirror_status_var.set(
                "60 FPS mirror stopped. Live in-app preview resumed."
            )
            self._schedule_embedded_refresh(200)

        def _restart_scrcpy_if_active(self) -> None:
            if self.mirror_session.is_running():
                self._start_scrcpy_for_selected(force=True)

        def _on_toggle_live_embed(self) -> None:
            if self.live_embed_var.get() and self.mirror_pane_visible:
                self._schedule_embedded_refresh(200)
            else:
                self._cancel_after("_embed_after_id")

        def _schedule_embedded_refresh(self, delay_ms: int = 1200) -> None:
            if not self.mirror_pane_visible or not self.live_embed_var.get() or self._closing:
                return
            self._cancel_after("_embed_after_id")
            self._embed_after_id = self.master.after(delay_ms, self._refresh_embedded_once)

        def _refresh_embedded_once(self) -> None:
            self._embed_after_id = None
            if (
                not self.mirror_pane_visible
                or self.mirror_refresh_in_flight
                or not self.adb
                or not self.selected_device
                or self._closing
            ):
                return

            # If scrcpy 60 FPS mirror is actively streaming, skip background polling to keep USB smooth
            if self.mirror_session.is_running() and self.mirror_photo is not None:
                self._schedule_embedded_refresh(1800)
                return

            if not self.mirror_session.is_running() and self.auto_mirrored_serial:
                # scrcpy window was closed by user; update status cleanly
                self.mirror_status_var.set(
                    "In-app preview active. Click 'Open 60 FPS Mirror' anytime for live video."
                )

            self.mirror_refresh_in_flight = True
            serial = self.selected_device.serial

            def worker() -> None:
                try:
                    png_data = screen_mirror.capture_screen_png(self.adb, serial)
                except Exception as exc:
                    png_data = b""
                    err_msg = str(exc)
                else:
                    err_msg = ""
                self._ui_call(
                    lambda data=png_data, err=err_msg: self._render_embedded_frame(
                        data, err
                    )
                )

            threading.Thread(target=worker, daemon=True).start()

        def _render_embedded_frame(self, png_data: bytes, err: str) -> None:
            self.mirror_refresh_in_flight = False
            if not self.mirror_pane_visible or self._closing:
                return

            if png_data:
                dims = screen_mirror.parse_png_dimensions(png_data)
                try:
                    img = tk.PhotoImage(data=png_data)
                    cw = max(260, self.mirror_canvas.winfo_width() or 300)
                    ch = max(400, self.mirror_canvas.winfo_height() or 440)
                    if dims:
                        w, h = dims
                        scale = max(1, (w + cw - 1) // cw, (h + ch - 1) // ch)
                        disp_w = max(1, w // scale)
                        disp_h = max(1, h // scale)
                    else:
                        scale = 4
                        disp_w = img.width() // scale
                        disp_h = img.height() // scale
                    self.mirror_scale = scale
                    if scale > 1:
                        img = img.subsample(scale, scale)
                    self.mirror_photo = img
                    cx, cy = cw // 2, ch // 2
                    self.mirror_image_rect = (
                        cx - disp_w // 2,
                        cy - disp_h // 2,
                        disp_w,
                        disp_h,
                    )
                    self.mirror_canvas.delete("all")
                    self.mirror_canvas.create_image(cx, cy, anchor="center", image=img)
                except Exception as render_exc:
                    self.mirror_status_var.set(f"Preview render error: {render_exc}")
            elif err and not self.mirror_session.is_running():
                self.mirror_status_var.set(f"Screen capture waiting: {err}")

            if self.live_embed_var.get():
                self._schedule_embedded_refresh(1200)

        def _canvas_to_device_coords(self, cx: int, cy: int) -> Optional[Tuple[int, int]]:
            if not self.mirror_image_rect:
                scale = max(1, self.mirror_scale)
                return cx * scale, cy * scale
            x0, y0, dw, dh = self.mirror_image_rect
            rel_x = cx - x0
            rel_y = cy - y0
            if rel_x < 0 or rel_y < 0 or rel_x > dw or rel_y > dh:
                return None
            scale = max(1, self.mirror_scale)
            return rel_x * scale, rel_y * scale

        def _on_canvas_press(self, event: object) -> None:
            self.drag_start = (int(event.x), int(event.y))

        def _on_canvas_release(self, event: object) -> None:
            if not self.adb or not self.selected_device or not self.drag_start:
                return
            x1, y1 = self.drag_start
            x2, y2 = int(event.x), int(event.y)
            self.drag_start = None

            p1 = self._canvas_to_device_coords(x1, y1)
            p2 = self._canvas_to_device_coords(x2, y2)
            if p1 is None or p2 is None:
                return

            serial = self.selected_device.serial
            dx1, dy1 = p1
            dx2, dy2 = p2

            def worker() -> None:
                try:
                    if abs(x2 - x1) + abs(y2 - y1) > 15:
                        screen_mirror.swipe(self.adb, serial, dx1, dy1, dx2, dy2)
                    else:
                        screen_mirror.tap(self.adb, serial, dx2, dy2)
                finally:
                    if not self._closing:
                        self._ui_call(
                            lambda: self.master.after(350, self._refresh_embedded_once)
                        )

            threading.Thread(target=worker, daemon=True).start()

        def _send_remote_key(self, key: str) -> None:
            if not self.adb or not self.selected_device:
                return
            serial = self.selected_device.serial

            def worker() -> None:
                try:
                    screen_mirror.send_key(self.adb, serial, key)
                finally:
                    if not self._closing:
                        self._ui_call(
                            lambda: self.master.after(350, self._refresh_embedded_once)
                        )

            threading.Thread(target=worker, daemon=True).start()

        def _send_remote_text(self) -> None:
            if not self.adb or not self.selected_device:
                return
            text = self.type_text_var.get()
            if not text:
                return
            self.type_text_var.set("")
            serial = self.selected_device.serial

            def worker() -> None:
                try:
                    screen_mirror.send_text(self.adb, serial, text)
                finally:
                    if not self._closing:
                        self._ui_call(
                            lambda: self.master.after(350, self._refresh_embedded_once)
                        )

            threading.Thread(target=worker, daemon=True).start()

        def _scan_suspicious_apps(self) -> None:
            if not self.selected_device or not self.adb:
                return
            self.suspicious_scan_gen += 1
            gen = self.suspicious_scan_gen
            serial = self.selected_device.serial
            self.suspicious_status_var.set("Scanning user, sideloaded & hidden apps...")
            if hasattr(self, "sus_inner"):
                for child in self.sus_inner.winfo_children():
                    child.destroy()

            def worker() -> None:
                try:
                    found = scanner.scan_user_and_suspicious_apps(
                        adb=self.adb,
                        serial=serial,
                        workspace_root=root_dir,
                    )
                    self._ui_call(
                        lambda f=found: self._populate_suspicious_list(gen, f)
                    )
                except Exception as exc:
                    self._ui_call(
                        lambda e=exc: self.suspicious_status_var.set(f"Scan error: {e}")
                    )

            threading.Thread(target=worker, daemon=True).start()

        def _populate_suspicious_list(
            self, gen: int, apps: List[scanner.ScannedApp]
        ) -> None:
            if gen != self.suspicious_scan_gen or self.current_step != 4 or self._closing:
                return
            self.scanned_apps = apps
            self.suspicious_vars = {}
            for app in apps:
                var = tk.BooleanVar(value=False)
                var.trace_add("write", lambda *_a: self._update_suspicious_count())
                self.suspicious_vars[app.package] = var
            self._render_suspicious_list()

        def _render_suspicious_list(self) -> None:
            if self.current_step != 4 or self._closing or not hasattr(self, "sus_inner"):
                return
            for child in self.sus_inner.winfo_children():
                child.destroy()

            if not self.scanned_apps:
                ttk.Label(
                    self.sus_inner,
                    text="Click 'Scan User & Hidden Apps' to inspect installed third-party APKs.",
                    padding=10,
                ).pack(anchor="w")
                return

            query = self.suspicious_filter_var.get().strip().lower()
            shown = 0
            for app in self.scanned_apps:
                summary_text = f"[{app.risk_level}] {app.package} — {'; '.join(app.reasons)}"
                if query and query not in summary_text.lower():
                    continue
                var = self.suspicious_vars.get(app.package)
                if var is None:
                    continue
                ttk.Checkbutton(
                    self.sus_inner,
                    text=summary_text,
                    variable=var,
                ).pack(anchor="w", padx=8, pady=2)
                shown += 1

            if shown == 0:
                ttk.Label(
                    self.sus_inner,
                    text=f"No scanned apps match '{self.suspicious_filter_var.get().strip()}'.",
                    padding=10,
                ).pack(anchor="w")
            self._update_suspicious_count()

        def _update_suspicious_count(self) -> None:
            total = len(self.scanned_apps)
            selected = sum(1 for v in self.suspicious_vars.values() if v.get())
            high_cnt = sum(1 for a in self.scanned_apps if a.risk_level == "HIGH")
            med_cnt = sum(1 for a in self.scanned_apps if a.risk_level == "MEDIUM")
            self.suspicious_status_var.set(
                f"{selected}/{total} selected (High: {high_cnt}, Med: {med_cnt})"
            )

        def _select_risky_apps(self) -> None:
            for app in self.scanned_apps:
                if app.package in self.suspicious_vars:
                    self.suspicious_vars[app.package].set(
                        app.risk_level in ("HIGH", "MEDIUM")
                    )

        def _select_all_suspicious(self) -> None:
            for var in self.suspicious_vars.values():
                var.set(True)

        def _deselect_all_suspicious(self) -> None:
            for var in self.suspicious_vars.values():
                var.set(False)

        def _remove_selected_suspicious(self, dry_run: bool) -> None:
            if not self.selected_device or not self.adb:
                return
            chosen = [pkg for pkg, var in self.suspicious_vars.items() if var.get()]
            if not chosen:
                messagebox.showinfo(
                    "Nothing Selected",
                    "Please check one or more apps in the scanned list first.",
                )
                return

            if not dry_run:
                confirmed = messagebox.askyesno(
                    "Confirm App Removal",
                    f"Force-stop and uninstall {len(chosen)} selected user/sideloaded app(s)?\n\n"
                    "Unlike system bloatware, uninstalling a sideloaded APK completely deletes it "
                    "from the device.",
                )
                if not confirmed:
                    return

            serial = self.selected_device.serial
            self.suspicious_status_var.set(
                "Previewing removal..." if dry_run else "Stopping & removing selected apps..."
            )

            def worker() -> None:
                try:
                    res = scanner.remove_suspicious_apps(
                        adb=self.adb,
                        serial=serial,
                        packages=chosen,
                        dry_run=dry_run,
                        logs_dir=bootstrap.get_logs_dir(root_dir),
                        workspace_root=root_dir,
                    )
                    self._ui_call(lambda r=res: self._on_suspicious_removed(r))
                except Exception as exc:
                    self._ui_call(
                        lambda e=exc: messagebox.showerror("Removal Error", str(e))
                    )

            threading.Thread(target=worker, daemon=True).start()

        def _on_suspicious_removed(self, res: scanner.MalwareRemovalResult) -> None:
            if res.dry_run:
                messagebox.showinfo(
                    "Dry Run Preview",
                    f"Would force-stop & uninstall {len(res.removed)} app(s):\n\n"
                    + "\n".join(res.removed[:20]),
                )
                self._update_suspicious_count()
                return

            msg_parts = [f"Removed {len(res.removed)} app(s)."]
            if res.needs_manual_admin_disable:
                msg_parts.append(
                    "Blocked by Device Admin (deactivate in Settings -> Security -> Device admin apps via the live mirror, then retry):\n"
                    + "\n".join(res.needs_manual_admin_disable)
                )
            elif res.failed:
                msg_parts.append(
                    f"Failed ({len(res.failed)}): "
                    + ", ".join(item["package"] for item in res.failed)
                )
            if res.log_path:
                msg_parts.append(f"Log saved: {res.log_path}")

            messagebox.showinfo("Removal Complete", "\n\n".join(msg_parts))
            self._scan_suspicious_apps()

        def _scan_device_candidates(self) -> None:
            if not self.selected_device or not self.adb:
                return
            self.scan_generation += 1
            gen = self.scan_generation
            device = self.selected_device
            mode = self.mode_var.get()

            self.selection_count_var.set("Scanning installed safe apps...")
            for child in self.checklist_inner.winfo_children():
                child.destroy()

            def worker() -> None:
                try:
                    found, skipped_prot = debloater.scan_safe_candidates(
                        adb=self.adb,
                        serial=device.serial,
                        device=device,
                        mode=mode,
                        workspace_root=root_dir,
                    )
                    self._ui_call(
                        lambda f=found, sp=skipped_prot: self._populate_checklist(
                            gen, f, sp
                        )
                    )
                except Exception as exc:
                    self._ui_call(
                        lambda e=exc: self.selection_count_var.set(f"Scan error: {e}")
                    )

            threading.Thread(target=worker, daemon=True).start()

        def _populate_checklist(
            self,
            gen: int,
            candidates: List[debloater.SafeCandidate],
            skipped_protected: List[str],
        ) -> None:
            if gen != self.scan_generation or self.current_step != 4 or self._closing:
                return

            self.candidates = candidates
            self.pkg_vars = {}
            for cand in candidates:
                var = tk.BooleanVar(value=cand.is_basic_default)
                var.trace_add("write", lambda *_args: self._update_selection_count())
                self.pkg_vars[cand.package] = var

            self._render_filtered_checklist(skipped_protected=skipped_protected)

        def _render_filtered_checklist(
            self, skipped_protected: Optional[List[str]] = None
        ) -> None:
            if self.current_step != 4 or self._closing:
                return
            if not hasattr(self, "checklist_inner"):
                return

            for child in self.checklist_inner.winfo_children():
                child.destroy()

            if not self.candidates:
                ttk.Label(
                    self.checklist_inner,
                    text="No safe bloatware apps from this list were found on the device.",
                    padding=10,
                ).pack(anchor="w")
                hidden = len(skipped_protected) if skipped_protected else 0
                self.selection_count_var.set(
                    f"0 safe apps found ({hidden} protected hidden)"
                )
                return

            query = self.filter_var.get().strip().lower()
            shown = 0
            for cand in self.candidates:
                if query and query not in cand.package.lower() and query not in cand.category.lower():
                    continue
                var = self.pkg_vars.get(cand.package)
                if var is None:
                    continue
                ttk.Checkbutton(
                    self.checklist_inner,
                    text=f"{cand.package}   [{cand.category}]",
                    variable=var,
                ).pack(anchor="w", padx=8, pady=1)
                shown += 1

            if shown == 0:
                ttk.Label(
                    self.checklist_inner,
                    text=f"No safe apps match '{self.filter_var.get().strip()}'.",
                    padding=10,
                ).pack(anchor="w")

            self._update_selection_count()

        def _update_selection_count(self) -> None:
            total = len(self.candidates)
            selected = sum(1 for v in self.pkg_vars.values() if v.get())
            self.selection_count_var.set(f"{selected} / {total} selected")

        def _select_all_safe(self) -> None:
            for var in self.pkg_vars.values():
                var.set(True)

        def _deselect_all_safe(self) -> None:
            for var in self.pkg_vars.values():
                var.set(False)

        def _reset_safe_defaults(self) -> None:
            for cand in self.candidates:
                if cand.package in self.pkg_vars:
                    self.pkg_vars[cand.package].set(cand.is_basic_default)

        def _browse_apk(self) -> None:
            chosen = filedialog.askopenfilename(
                title="Select Android APK",
                initialdir=str(root_dir / "apks"),
                filetypes=[("Android APK", "*.apk"), ("All files", "*.*")],
            )
            if chosen:
                self.apk_var.set(chosen)

        def _refresh_from_step4(self) -> None:
            self.auto_mirrored_serial = None
            self.mirror_session.stop()
            self._show_step(2)
            self._schedule_device_poll(200)

        def _start_run(self, dry_run: bool) -> None:
            if not self.selected_device:
                messagebox.showwarning(
                    "No Device", "Please connect an authorized Android device."
                )
                return

            apk_text = self.apk_var.get().strip()
            apk_path = Path(apk_text) if apk_text else None
            if apk_path is not None and not apk_path.is_file():
                messagebox.showerror(
                    "APK Not Found", f"Selected APK does not exist:\n{apk_path}"
                )
                return

            selected_pkgs = [pkg for pkg, var in self.pkg_vars.items() if var.get()]
            if not selected_pkgs and apk_path is None:
                messagebox.showinfo(
                    "Nothing Selected",
                    "Please select at least one safe app to remove or choose an APK to install.",
                )
                return

            mode = self.mode_var.get()

            self.last_result = None
            self._show_step(5)
            self.progress_var.set(5)
            self.progress_msg_var.set(
                "Starting dry-run preview..." if dry_run else "Starting device setup..."
            )
            serial = self.selected_device.serial

            def on_progress(_step: str, pct: int, msg: str) -> None:
                self._ui_call(
                    lambda p=pct, m=msg: (
                        self.progress_var.set(p),
                        self.progress_msg_var.set(m),
                    )
                )

            def worker() -> None:
                try:
                    res = pipeline.run_provisioning_pipeline(
                        serial=serial,
                        apk_path=apk_path,
                        dry_run=dry_run,
                        workspace_root=root_dir,
                        progress_callback=on_progress,
                        adb_client=self.adb,
                        mode=mode,
                        selected_packages=selected_pkgs,
                    )
                    self._ui_call(lambda r=res: self._on_run_complete(r))
                except Exception as exc:
                    self._ui_call(lambda e=exc: self._on_run_error(e))

            threading.Thread(target=worker, daemon=True).start()

        def _build_step5(self) -> None:
            ttk.Label(
                self.content_frame,
                textvariable=self.progress_msg_var,
                font=("Segoe UI", 10),
            ).pack(anchor="w", pady=(8, 8))

            self.progress_bar = ttk.Progressbar(
                self.content_frame,
                variable=self.progress_var,
                maximum=100,
                length=540,
            )
            self.progress_bar.pack(anchor="w", fill="x", pady=(0, 14))

            self.summary_text = tk.Text(
                self.content_frame,
                height=13,
                wrap="word",
                state="disabled",
                font=("Segoe UI", 9),
            )
            self.summary_text.pack(fill="both", expand=True, pady=(0, 12))

            self.step5_buttons = ttk.Frame(self.content_frame)
            self.step5_buttons.pack(anchor="w")

        def _set_summary_box(self, text: str) -> None:
            self.summary_text.config(state="normal")
            self.summary_text.delete("1.0", "end")
            self.summary_text.insert("1.0", text)
            self.summary_text.config(state="disabled")

        def _on_run_complete(self, result: pipeline.PipelineResult) -> None:
            self.last_result = result
            self.progress_var.set(100)
            self.progress_msg_var.set(
                "Preview finished." if result.dry_run else "Setup finished!"
            )
            self._set_summary_box(_format_summary(result))

            for child in self.step5_buttons.winfo_children():
                child.destroy()

            if result.dry_run:
                ttk.Button(
                    self.step5_buttons,
                    text="Start Actual Setup",
                    style="Accent.TButton",
                    command=lambda: self._start_run(dry_run=False),
                ).pack(side="left", padx=(0, 10))

            if not result.dry_run and result.debloat.log_path:
                self.undo_btn = ttk.Button(
                    self.step5_buttons,
                    text="Restore / Undo",
                    command=self._undo_last_run,
                )
                self.undo_btn.pack(side="left", padx=(0, 10))

            ttk.Button(
                self.step5_buttons,
                text="Back",
                command=lambda: self._show_step(4),
            ).pack(side="left", padx=(0, 10))
            ttk.Button(
                self.step5_buttons,
                text="Close",
                command=self._on_close,
            ).pack(side="left")

        def _on_run_error(self, exc: Exception) -> None:
            self.progress_msg_var.set("Setup encountered an issue.")
            self._set_summary_box(f"Error:\n{exc}")
            for child in self.step5_buttons.winfo_children():
                child.destroy()
            ttk.Button(
                self.step5_buttons,
                text="Back",
                command=lambda: self._show_step(4),
            ).pack(side="left")

        def _undo_last_run(self) -> None:
            if not self.last_result or not self.adb:
                return
            if hasattr(self, "undo_btn"):
                self.undo_btn.config(state="disabled")
            serial = self.last_result.device.serial
            self.progress_msg_var.set("Restoring previously removed apps...")

            def worker() -> None:
                try:
                    res = debloater.restore_device(
                        self.adb,
                        serial=serial,
                        logs_dir=bootstrap.get_logs_dir(root_dir),
                    )
                    self._ui_call(lambda r=res: self._on_restore_done(r))
                except Exception as exc:
                    self._ui_call(
                        lambda e=exc: (
                            messagebox.showerror("Restore Failed", str(e)),
                            hasattr(self, "undo_btn")
                            and self.undo_btn.config(state="normal"),
                        )
                    )

            threading.Thread(target=worker, daemon=True).start()

        def _on_restore_done(self, result: debloater.RestoreResult) -> None:
            self.progress_msg_var.set("Restore complete.")
            msg = (
                f"Restored {len(result.restored)} app(s) on {result.serial}.\n"
                + (
                    f"Failed to restore: {len(result.failed)}"
                    if result.failed
                    else "All logged apps were restored."
                )
            )
            self._set_summary_box(msg)

    GuidedWizardApp(tk_root)
    tk_root.mainloop()
    return 0
