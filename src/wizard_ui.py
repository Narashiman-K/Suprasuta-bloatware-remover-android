"""Modern, non-technical tabbed desktop UI + interactive CLI fallback for Suprasuta-Bloatware-remover."""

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
    installer,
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


def _run_cli_wizard(workspace_root: Path) -> int:
    """Interactive terminal fallback when Tkinter or a GUI display is unavailable."""
    print(f"=== {APP_NAME}  Version: {APP_VERSION} ===")
    print(f"{APP_COPYRIGHT}\n")
    bootstrap.ensure_adb(workspace_root, status_callback=lambda msg: print(f"  {msg}"))
    adb = ADBClient(workspace_root=workspace_root)

    print("Connect your Android phone with USB Debugging enabled...")
    selected: Optional[DeviceInfo] = None
    while True:
        devices = adb.list_devices()
        ready = [d for d in devices if d.status == "device"]
        unauth = [d for d in devices if d.status == "unauthorized"]
        if ready:
            selected = ready[0]
            break
        if unauth:
            print("Tap 'Always allow from this computer' -> 'Allow' on your phone...")
        time.sleep(2)

    print(f"\nConnected: {selected.display_name} [{selected.serial}]")
    while True:
        print("\nChoose an independent tool:")
        print("  [1] Open Live Phone Mirror (60 FPS)")
        print("  [2] Clean Safe Bloatware (Basic / Advanced)")
        print("  [3] Scan for Adware, Malware & Hidden Apps")
        print("  [4] Install APK App")
        print("  [5] Undo / Restore System Bloatware")
        print("  [0] Exit")
        act = input("Select option: ").strip()

        if act == "0":
            return 0
        if act == "1":
            session = screen_mirror.ScreenMirrorSession(workspace_root)
            try:
                proc = session.start(
                    serial=selected.serial,
                    title=f"Phone Mirror - {selected.display_name}",
                    android_version=selected.android_version,
                )
                print("Mirror opened. Close mirror window to return to menu.")
                proc.wait()
            except Exception as exc:
                print(f"Mirror error: {exc}")
        elif act == "2":
            m_in = input("Mode: [1] Basic (Default), [2] Advanced Safe List: ").strip()
            mode = "advanced" if m_in == "2" else "basic"
            cands, _ = debloater.scan_safe_candidates(
                adb=adb, serial=selected.serial, device=selected, mode=mode, workspace_root=workspace_root
            )
            for idx, c in enumerate(cands, 1):
                print(f"  [{idx:3d}] {c.friendly_name} ({c.provider}) - {c.desc if hasattr(c,'desc') else c.description} [{c.package}]")
            sel = input("Type 'all', 'none', or numbers (Enter = defaults): ").strip().lower()
            if sel == "all":
                picks = [c.package for c in cands]
            elif sel == "none":
                picks = []
            elif sel:
                picks = [cands[int(t) - 1].package for t in sel.split(",") if t.strip().isdigit() and 0 < int(t.strip()) <= len(cands)]
            else:
                picks = [c.package for c in cands if c.is_basic_default]
            dry = input("Dry run preview first? [y/N]: ").strip().lower() == "y"
            res = pipeline.run_provisioning_pipeline(
                serial=selected.serial, dry_run=dry, workspace_root=workspace_root, adb_client=adb, mode=mode, selected_packages=picks
            )
            print(f"Done. Matched={len(res.debloat.matched)}, Removed={len(res.debloat.removed)}")
        elif act == "3":
            apps = scanner.scan_user_and_suspicious_apps(adb=adb, serial=selected.serial, workspace_root=workspace_root)
            for idx, a in enumerate(apps, 1):
                print(f"  [{idx:3d}] [{a.classification} | {a.risk_level}] {a.friendly_name} ({a.provider}) - {'; '.join(a.reasons)}")
            sel = input("Type 'adware', 'risky', numbers to remove, or Enter to skip: ").strip().lower()
            if sel == "adware":
                picks = [a.package for a in apps if a.classification == "ADWARE"]
            elif sel == "risky":
                picks = [a.package for a in apps if a.classification in ("ADWARE", "MALWARE_RISK")]
            elif sel:
                picks = [apps[int(t) - 1].package for t in sel.split(",") if t.strip().isdigit() and 0 < int(t.strip()) <= len(apps)]
            else:
                picks = []
            if picks:
                r = scanner.remove_suspicious_apps(adb=adb, serial=selected.serial, packages=picks, workspace_root=workspace_root)
                print(f"Removed {len(r.removed)} app(s).")
        elif act == "4":
            apk_in = input(f"APK path [{_find_default_apk(workspace_root) or ''}]: ").strip()
            apk_p = Path(apk_in) if apk_in else _find_default_apk(workspace_root)
            if apk_p and apk_p.is_file():
                ires = installer.install_apk(adb, selected.serial, apk_p, permissions=installer.DEFAULT_PERMISSIONS)
                print(f"Installed {ires.apk_path.name} (granted: {ires.granted_permissions})")
        elif act == "5":
            rres = debloater.restore_device(adb, selected.serial, logs_dir=bootstrap.get_logs_dir(workspace_root))
            print(f"Restored {len(rres.restored)} app(s).")


def launch_wizard(workspace_root: Optional[Path] = None) -> int:
    """Launch the modern tabbed Tkinter UI, falling back to CLI if headless."""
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

    # Color Palette (Modern Slate & Indigo)
    BG_MAIN = "#f1f5f9"
    BG_CARD = "#ffffff"
    BORDER = "#cbd5e1"
    TXT_DARK = "#0f172a"
    TXT_MUTED = "#475569"
    ACCENT = "#2563eb"
    ACCENT_TEXT = "#ffffff"
    GREEN_BG = "#dcfce7"
    GREEN_FG = "#166534"
    AMBER_BG = "#fef3c7"
    AMBER_FG = "#92400e"
    RED_BG = "#fee2e2"
    RED_FG = "#991b1b"

    class SuprasutaDesktopApp:
        def __init__(self, master: tk.Tk) -> None:
            self.master = master
            self.master.title(f"{APP_NAME}   Version: {APP_VERSION}")
            self.master.geometry("1120x740")
            self.master.minsize(920, 620)
            self.master.configure(bg=BG_MAIN)
            self.master.protocol("WM_DELETE_WINDOW", self._on_close)

            self.window_icon_photo: Optional[tk.PhotoImage] = None
            self._load_logo()
            self._configure_styles()

            self._closing = False
            self._poll_after_id: Optional[str] = None
            self._embed_after_id: Optional[str] = None
            self.poll_in_flight = False
            self.diag_counter = 0

            self.adb: Optional[ADBClient] = None
            self.scrcpy_ready = False
            self.mirror_session = screen_mirror.ScreenMirrorSession(root_dir)
            self.auto_mirrored_serial: Optional[str] = None

            self.devices: List[DeviceInfo] = []
            self.selected_device: Optional[DeviceInfo] = None

            # Mirror canvas state
            self.mirror_refresh_in_flight = False
            self.mirror_scale: int = 4
            self.mirror_photo: Optional[tk.PhotoImage] = None
            self.mirror_image_rect: Optional[Tuple[int, int, int, int]] = None
            self.drag_start: Optional[Tuple[int, int]] = None

            # Debloat state
            self.bloat_candidates: List[debloater.SafeCandidate] = []
            self.bloat_checked: Dict[str, bool] = {}
            self.bloat_scan_gen = 0
            self.last_debloat_log: Optional[Path] = None

            # Malware & Adware scanner state
            self.scanned_apps: List[scanner.ScannedApp] = []
            self.scanner_checked: Dict[str, bool] = {}
            self.scanner_gen = 0

            # Tk variables
            self.conn_badge_var = tk.StringVar(value="Preparing portable tools...")
            self.conn_sub_var = tk.StringVar(
                value="Checking ADB & Screen Mirror inside your workspace folder..."
            )
            self.usb_hint_var = tk.StringVar(value="")
            self.device_combo_var = tk.StringVar()

            self.wifi_addr_var = tk.StringVar()
            self.wifi_code_var = tk.StringVar()

            self.auto_mirror_var = tk.BooleanVar(value=True)
            self.turn_screen_off_var = tk.BooleanVar(value=False)
            self.live_embed_var = tk.BooleanVar(value=True)
            self.mirror_status_var = tk.StringVar(
                value="Connect a phone to mirror and control it directly from your laptop."
            )
            self.type_text_var = tk.StringVar()

            self.mode_var = tk.StringVar(value="basic")
            self.bloat_filter_var = tk.StringVar()
            self.bloat_filter_var.trace_add("write", lambda *_a: self._render_bloat_tree())
            self.bloat_status_var = tk.StringVar(value="Connect a phone to scan safe bloatware.")
            self.bloat_detail_var = tk.StringVar(
                value="Click any app above to see what it does and who built it."
            )
            self.bloat_progress_var = tk.IntVar(value=0)

            self.scan_bucket_var = tk.StringVar(value="ALL")
            self.scan_filter_var = tk.StringVar()
            self.scan_filter_var.trace_add("write", lambda *_a: self._render_scanner_tree())
            self.scan_summary_var = tk.StringVar(
                value="Click 'Scan Phone Now' to separate Adware, Hidden/Malware Risks, and Normal User Apps."
            )
            self.scan_detail_var = tk.StringVar(
                value="Click any scanned app to see why it was flagged, who built it, and what permissions it uses."
            )

            self.apk_var = tk.StringVar(value=str(_find_default_apk(root_dir) or ""))
            self.perm_mic_var = tk.BooleanVar(value=True)
            self.perm_bt_var = tk.BooleanVar(value=True)
            self.apk_status_var = tk.StringVar(value="Select an APK file to install on your phone.")

            self._build_ui()
            self._bootstrap_async()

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

        def _configure_styles(self) -> None:
            style = ttk.Style(self.master)
            if "clam" in style.theme_names():
                style.theme_use("clam")

            style.configure(".", background=BG_MAIN, foreground=TXT_DARK, font=("Segoe UI", 9))
            style.configure("Card.TFrame", background=BG_CARD)
            style.configure("Card.TLabelframe", background=BG_CARD, bordercolor=BORDER)
            style.configure(
                "Card.TLabelframe.Label",
                background=BG_CARD,
                foreground=TXT_DARK,
                font=("Segoe UI", 10, "bold"),
            )
            style.configure("Card.TLabel", background=BG_CARD, foreground=TXT_DARK)
            style.configure("Muted.TLabel", background=BG_CARD, foreground=TXT_MUTED, font=("Segoe UI", 8))
            style.configure("Card.TRadiobutton", background=BG_CARD, foreground=TXT_DARK)
            style.configure("Card.TCheckbutton", background=BG_CARD, foreground=TXT_DARK)

            style.configure(
                "Primary.TButton",
                background=ACCENT,
                foreground=ACCENT_TEXT,
                font=("Segoe UI", 9, "bold"),
                padding=(12, 6),
                borderwidth=0,
            )
            style.map("Primary.TButton", background=[("active", "#1d4ed8"), ("disabled", "#94a3b8")])

            style.configure("Secondary.TButton", padding=(10, 5))
            style.configure("Danger.TButton", background="#dc2626", foreground="#ffffff", font=("Segoe UI", 9, "bold"), padding=(12, 6), borderwidth=0)
            style.map("Danger.TButton", background=[("active", "#b91c1c")])

            style.configure("TNotebook", background=BG_MAIN, borderwidth=0)
            style.configure("TNotebook.Tab", padding=(14, 8), font=("Segoe UI", 10, "bold"))
            style.map(
                "TNotebook.Tab",
                background=[("selected", BG_CARD), ("!selected", "#e2e8f0")],
                foreground=[("selected", ACCENT), ("!selected", TXT_MUTED)],
            )

            style.configure(
                "Treeview",
                background=BG_CARD,
                fieldbackground=BG_CARD,
                foreground=TXT_DARK,
                rowheight=26,
                font=("Segoe UI", 9),
            )
            style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"), background="#e2e8f0", foreground=TXT_DARK)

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
            self._cancel_after("_poll_after_id")
            self._cancel_after("_embed_after_id")
            self.mirror_session.stop()
            try:
                self.master.destroy()
            except tk.TclError:
                pass

        def _build_ui(self) -> None:
            # Footer copyright bar
            footer = tk.Frame(self.master, bg="#e2e8f0", padx=16, pady=6)
            footer.pack(side="bottom", fill="x")
            tk.Label(
                footer,
                text=APP_COPYRIGHT,
                fg=TXT_MUTED,
                bg="#e2e8f0",
                font=("Segoe UI", 8),
            ).pack(side="left")

            container = tk.Frame(self.master, bg=BG_MAIN, padx=14, pady=12)
            container.pack(fill="both", expand=True)

            # Top Live Device Connection Banner
            self.conn_card = tk.Frame(
                container, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=10
            )
            self.conn_card.pack(fill="x", pady=(0, 10))

            conn_top = tk.Frame(self.conn_card, bg=BG_CARD)
            conn_top.pack(fill="x")

            self.conn_pill = tk.Label(
                conn_top,
                textvariable=self.conn_badge_var,
                bg=AMBER_BG,
                fg=AMBER_FG,
                font=("Segoe UI", 10, "bold"),
                padx=10,
                pady=3,
            )
            self.conn_pill.pack(side="left")

            self.device_combo = ttk.Combobox(
                conn_top,
                textvariable=self.device_combo_var,
                state="readonly",
                width=36,
            )
            self.device_combo.bind("<<ComboboxSelected>>", self._on_device_combo_changed)

            btn_box = tk.Frame(conn_top, bg=BG_CARD)
            btn_box.pack(side="right")

            self.switch_wifi_btn = ttk.Button(
                btn_box,
                text="Switch to Wi-Fi (Unplug Cable)",
                style="Secondary.TButton",
                command=self._switch_to_wireless,
            )
            self.switch_wifi_btn.pack(side="left", padx=(0, 6))
            self.switch_wifi_btn.config(state="disabled")

            ttk.Button(
                btn_box,
                text="How to Connect / Wi-Fi Setup",
                style="Secondary.TButton",
                command=self._open_connect_dialog,
            ).pack(side="left", padx=(0, 6))

            ttk.Button(
                btn_box,
                text="Why USB Debugging?",
                style="Secondary.TButton",
                command=self._show_why_usb_debugging,
            ).pack(side="left")

            tk.Label(
                self.conn_card,
                textvariable=self.conn_sub_var,
                bg=BG_CARD,
                fg=TXT_MUTED,
                font=("Segoe UI", 9),
                anchor="w",
            ).pack(fill="x", pady=(6, 0))

            self.hint_label = tk.Label(
                self.conn_card,
                textvariable=self.usb_hint_var,
                bg=BG_CARD,
                fg="#b45309",
                font=("Segoe UI", 9, "bold"),
                wraplength=1040,
                justify="left",
                anchor="w",
            )
            self.hint_label.pack(fill="x", pady=(3, 0))

            # Independent Tool Tabs
            self.notebook = ttk.Notebook(container)
            self.notebook.pack(fill="both", expand=True)
            self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

            self.tab_mirror = tk.Frame(self.notebook, bg=BG_MAIN, padx=4, pady=8)
            self.tab_bloat = tk.Frame(self.notebook, bg=BG_MAIN, padx=4, pady=8)
            self.tab_scan = tk.Frame(self.notebook, bg=BG_MAIN, padx=4, pady=8)
            self.tab_apk = tk.Frame(self.notebook, bg=BG_MAIN, padx=4, pady=8)

            self.notebook.add(self.tab_mirror, text="  1. Phone Screen Mirror  ")
            self.notebook.add(self.tab_bloat, text="  2. Clean Bloatware  ")
            self.notebook.add(self.tab_scan, text="  3. Adware & Malware Scan  ")
            self.notebook.add(self.tab_apk, text="  4. Install App (APK)  ")

            self._build_mirror_tab()
            self._build_bloat_tab()
            self._build_scanner_tab()
            self._build_apk_tab()

        # ---------------- TAB 1: INDEPENDENT PHONE MIRROR ----------------
        def _build_mirror_tab(self) -> None:
            split = tk.Frame(self.tab_mirror, bg=BG_MAIN)
            split.pack(fill="both", expand=True)

            # Left controls card
            left = tk.Frame(
                split, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=16, pady=14
            )
            left.pack(side="left", fill="both", expand=True, padx=(0, 12))

            tk.Label(
                left,
                text="Control Your Phone Directly From Your Laptop",
                bg=BG_CARD,
                fg=TXT_DARK,
                font=("Segoe UI", 12, "bold"),
            ).pack(anchor="w")
            tk.Label(
                left,
                text=(
                    "Screen Mirroring works completely independently—you do not need to remove any bloatware "
                    "to mirror or control your phone."
                ),
                bg=BG_CARD,
                fg=TXT_MUTED,
                wraplength=500,
                justify="left",
            ).pack(anchor="w", pady=(4, 14))

            ttk.Checkbutton(
                left,
                text="Auto-open 60 FPS Mirror as soon as phone connects",
                style="Card.TCheckbutton",
                variable=self.auto_mirror_var,
            ).pack(anchor="w", pady=2)
            ttk.Checkbutton(
                left,
                text="Turn off physical phone screen while mirroring (for broken screens / battery)",
                style="Card.TCheckbutton",
                variable=self.turn_screen_off_var,
                command=self._restart_scrcpy_if_active,
            ).pack(anchor="w", pady=2)
            ttk.Checkbutton(
                left,
                text="Live in-app preview on right (auto-pauses while 60 FPS mirror is open)",
                style="Card.TCheckbutton",
                variable=self.live_embed_var,
                command=self._on_toggle_live_embed,
            ).pack(anchor="w", pady=(2, 12))

            btn_row = tk.Frame(left, bg=BG_CARD)
            btn_row.pack(anchor="w", pady=(0, 12))
            ttk.Button(
                btn_row,
                text="Open 60 FPS Mirror Window",
                style="Primary.TButton",
                command=lambda: self._start_scrcpy_for_selected(force=True),
            ).pack(side="left", padx=(0, 8))
            ttk.Button(
                btn_row,
                text="Stop 60 FPS Mirror",
                style="Secondary.TButton",
                command=self._stop_scrcpy,
            ).pack(side="left", padx=(0, 8))
            ttk.Button(
                btn_row,
                text="Capture Snapshot",
                style="Secondary.TButton",
                command=self._refresh_embedded_once,
            ).pack(side="left")

            tk.Label(
                left,
                textvariable=self.mirror_status_var,
                bg="#eff6ff",
                fg="#1e40af",
                padx=10,
                pady=8,
                wraplength=480,
                justify="left",
                font=("Segoe UI", 9),
            ).pack(fill="x", pady=(0, 14))

            # Quick phone navigation & keyboard controls
            nav_box = ttk.LabelFrame(left, text="Quick Remote Phone Buttons & Typing", style="Card.TLabelframe", padding=10)
            nav_box.pack(fill="x", pady=(0, 12))

            nav_row = tk.Frame(nav_box, bg=BG_CARD)
            nav_row.pack(fill="x", pady=(0, 8))
            for label, key in (
                ("Back", "back"),
                ("Home", "home"),
                ("Recent Apps", "recents"),
                ("Wake Screen", "wake"),
                ("Power", "power"),
                ("Vol +", "volume_up"),
                ("Vol -", "volume_down"),
            ):
                ttk.Button(
                    nav_row,
                    text=label,
                    command=lambda k=key: self._send_remote_key(k),
                ).pack(side="left", padx=3)

            type_row = tk.Frame(nav_box, bg=BG_CARD)
            type_row.pack(fill="x")
            tk.Label(type_row, text="Type to phone:", bg=BG_CARD, fg=TXT_DARK).pack(
                side="left", padx=(0, 6)
            )
            type_entry = ttk.Entry(type_row, textvariable=self.type_text_var)
            type_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
            type_entry.bind("<Return>", lambda _e: self._send_remote_text())
            ttk.Button(
                type_row, text="Send Text", style="Primary.TButton", command=self._send_remote_text
            ).pack(side="left")

            # Xiaomi / Broken screen friendly note
            tk.Label(
                left,
                text=(
                    "Tip for Xiaomi / Redmi / POCO: If you can see the mirror but mouse clicks don't move anything, "
                    "enable 'USB debugging (Security settings)' once inside Developer options on the phone."
                ),
                bg=BG_CARD,
                fg=TXT_MUTED,
                wraplength=500,
                justify="left",
                font=("Segoe UI", 8),
            ).pack(anchor="w", pady=(4, 0))

            # Right embedded interactive canvas card
            right = tk.Frame(
                split, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=10, pady=10
            )
            right.pack(side="right", fill="both")
            tk.Label(
                right,
                text="In-App Phone Screen (Click = Tap, Drag = Swipe)",
                bg=BG_CARD,
                fg=TXT_DARK,
                font=("Segoe UI", 9, "bold"),
            ).pack(anchor="w", pady=(0, 6))

            self.mirror_canvas = tk.Canvas(
                right,
                width=340,
                height=500,
                bg="#0f172a",
                highlightthickness=0,
                cursor="hand2",
            )
            self.mirror_canvas.pack(fill="both", expand=True)
            self.mirror_canvas.bind("<ButtonPress-1>", self._on_canvas_press)
            self.mirror_canvas.bind("<ButtonRelease-1>", self._on_canvas_release)

        # ---------------- TAB 2: CLEAN BLOATWARE (WITH H+V SCROLL & DESCRIPTIONS) ----------------
        def _build_bloat_tab(self) -> None:
            card = tk.Frame(
                self.tab_bloat, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=12
            )
            card.pack(fill="both", expand=True)

            top_bar = tk.Frame(card, bg=BG_CARD)
            top_bar.pack(fill="x", pady=(0, 8))

            mode_frame = tk.Frame(top_bar, bg=BG_CARD)
            mode_frame.pack(side="left")
            ttk.Radiobutton(
                mode_frame,
                text="Basic (Default — Everyday Safe Bloatware)",
                style="Card.TRadiobutton",
                variable=self.mode_var,
                value="basic",
                command=self._scan_bloat_candidates,
            ).pack(side="left", padx=(0, 14))
            ttk.Radiobutton(
                mode_frame,
                text="Advanced (Full Safe List for This Android Version — Still Safe-List Only)",
                style="Card.TRadiobutton",
                variable=self.mode_var,
                value="advanced",
                command=self._scan_bloat_candidates,
            ).pack(side="left")

            ctrl = tk.Frame(card, bg=BG_CARD)
            ctrl.pack(fill="x", pady=(0, 8))
            ttk.Button(ctrl, text="Scan Phone", style="Primary.TButton", command=self._scan_bloat_candidates).pack(side="left", padx=(0, 6))
            ttk.Button(ctrl, text="Select All", command=self._bloat_select_all).pack(side="left", padx=(0, 6))
            ttk.Button(ctrl, text="Keep All", command=self._bloat_keep_all).pack(side="left", padx=(0, 6))
            ttk.Button(ctrl, text="Reset Defaults", command=self._bloat_reset_defaults).pack(side="left", padx=(0, 12))
            tk.Label(ctrl, text="Search:", bg=BG_CARD).pack(side="left", padx=(0, 4))
            ttk.Entry(ctrl, textvariable=self.bloat_filter_var, width=22).pack(side="left", padx=(0, 10))
            tk.Label(ctrl, textvariable=self.bloat_status_var, bg=BG_CARD, fg=ACCENT, font=("Segoe UI", 9, "bold")).pack(side="left")

            # Treeview with BOTH Vertical and Horizontal Scrollbars
            tree_wrap = tk.Frame(card, bg=BG_CARD)
            tree_wrap.pack(fill="both", expand=True, pady=(0, 8))

            cols = ("pick", "name", "provider", "desc", "category", "package")
            self.bloat_tree = ttk.Treeview(tree_wrap, columns=cols, show="headings", selectmode="browse")
            self.bloat_tree.heading("pick", text="Action")
            self.bloat_tree.heading("name", text="App Name")
            self.bloat_tree.heading("provider", text="Who Built It")
            self.bloat_tree.heading("desc", text="What It Does (Plain English)")
            self.bloat_tree.heading("category", text="Category")
            self.bloat_tree.heading("package", text="Package ID")

            self.bloat_tree.column("pick", width=95, minwidth=85, stretch=False)
            self.bloat_tree.column("name", width=190, minwidth=140, stretch=False)
            self.bloat_tree.column("provider", width=175, minwidth=140, stretch=False)
            self.bloat_tree.column("desc", width=440, minwidth=260, stretch=True)
            self.bloat_tree.column("category", width=130, minwidth=100, stretch=False)
            self.bloat_tree.column("package", width=250, minwidth=180, stretch=False)

            vsb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.bloat_tree.yview)
            hsb = ttk.Scrollbar(tree_wrap, orient="horizontal", command=self.bloat_tree.xview)
            self.bloat_tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
            self.bloat_tree.grid(row=0, column=0, sticky="nsew")
            vsb.grid(row=0, column=1, sticky="ns")
            hsb.grid(row=1, column=0, sticky="ew")
            tree_wrap.rowconfigure(0, weight=1)
            tree_wrap.columnconfigure(0, weight=1)

            self.bloat_tree.bind("<Button-1>", self._on_bloat_tree_click)
            self.bloat_tree.bind("<<TreeviewSelect>>", self._on_bloat_tree_select)
            self.bloat_tree.bind("<space>", self._on_bloat_toggle_selected)

            # Detail card
            tk.Label(
                card,
                textvariable=self.bloat_detail_var,
                bg="#f8fafc",
                fg=TXT_DARK,
                padx=10,
                pady=6,
                wraplength=1040,
                justify="left",
                anchor="w",
                font=("Segoe UI", 9),
            ).pack(fill="x", pady=(0, 8))

            actions = tk.Frame(card, bg=BG_CARD)
            actions.pack(fill="x")
            ttk.Button(
                actions,
                text="Preview Only (Safe Dry Run)",
                command=lambda: self._run_debloat(dry_run=True),
            ).pack(side="left", padx=(0, 8))
            ttk.Button(
                actions,
                text="Clean Selected Bloatware",
                style="Primary.TButton",
                command=lambda: self._run_debloat(dry_run=False),
            ).pack(side="left", padx=(0, 8))
            ttk.Button(
                actions,
                text="Undo / Restore Removed Apps",
                command=self._undo_debloat,
            ).pack(side="left", padx=(0, 14))
            ttk.Progressbar(actions, variable=self.bloat_progress_var, maximum=100, length=220).pack(
                side="right"
            )

        # ---------------- TAB 3: ADWARE, MALWARE & HIDDEN APPS ----------------
        def _build_scanner_tab(self) -> None:
            card = tk.Frame(
                self.tab_scan, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=12
            )
            card.pack(fill="both", expand=True)

            # Dedicated Adware & Malware Banner
            tk.Label(
                card,
                textvariable=self.scan_summary_var,
                bg=AMBER_BG,
                fg=AMBER_FG,
                padx=10,
                pady=7,
                anchor="w",
                font=("Segoe UI", 9, "bold"),
            ).pack(fill="x", pady=(0, 8))

            top = tk.Frame(card, bg=BG_CARD)
            top.pack(fill="x", pady=(0, 6))
            ttk.Button(
                top,
                text="Scan Phone Now",
                style="Primary.TButton",
                command=self._scan_malware_adware,
            ).pack(side="left", padx=(0, 8))
            ttk.Button(top, text="Select All Adware", command=self._select_adware_only).pack(side="left", padx=(0, 6))
            ttk.Button(top, text="Select Adware + High/Med Risks", command=self._select_adware_and_risks).pack(side="left", padx=(0, 6))
            ttk.Button(top, text="Select All", command=self._scan_select_all).pack(side="left", padx=(0, 6))
            ttk.Button(top, text="Keep All", command=self._scan_keep_all).pack(side="left")

            filter_bar = tk.Frame(card, bg=BG_CARD)
            filter_bar.pack(fill="x", pady=(0, 8))
            tk.Label(filter_bar, text="Show Group:", bg=BG_CARD, font=("Segoe UI", 9, "bold")).pack(side="left", padx=(0, 6))
            for label, val in (
                ("All Apps", "ALL"),
                ("Adware Only", "ADWARE"),
                ("Malware / Hidden Risks", "MALWARE_RISK"),
                ("Normal User Apps", "USER_APP"),
            ):
                ttk.Radiobutton(
                    filter_bar,
                    text=label,
                    style="Card.TRadiobutton",
                    variable=self.scan_bucket_var,
                    value=val,
                    command=self._render_scanner_tree,
                ).pack(side="left", padx=(0, 10))
            tk.Label(filter_bar, text="Search:", bg=BG_CARD).pack(side="left", padx=(10, 4))
            ttk.Entry(filter_bar, textvariable=self.scan_filter_var, width=22).pack(side="left")

            tree_wrap = tk.Frame(card, bg=BG_CARD)
            tree_wrap.pack(fill="both", expand=True, pady=(0, 8))

            cols = ("pick", "type", "name", "provider", "reasons", "desc", "package")
            self.scan_tree = ttk.Treeview(tree_wrap, columns=cols, show="headings", selectmode="browse")
            self.scan_tree.heading("pick", text="Action")
            self.scan_tree.heading("type", text="Detected Type")
            self.scan_tree.heading("name", text="App Name")
            self.scan_tree.heading("provider", text="Who Built It")
            self.scan_tree.heading("reasons", text="Why Flagged / Behavior")
            self.scan_tree.heading("desc", text="What It Does")
            self.scan_tree.heading("package", text="Package ID")

            self.scan_tree.column("pick", width=95, minwidth=85, stretch=False)
            self.scan_tree.column("type", width=155, minwidth=130, stretch=False)
            self.scan_tree.column("name", width=180, minwidth=130, stretch=False)
            self.scan_tree.column("provider", width=175, minwidth=140, stretch=False)
            self.scan_tree.column("reasons", width=360, minwidth=240, stretch=True)
            self.scan_tree.column("desc", width=320, minwidth=220, stretch=True)
            self.scan_tree.column("package", width=240, minwidth=180, stretch=False)

            self.scan_tree.tag_configure("ADWARE", background="#fffbeb", foreground="#92400e")
            self.scan_tree.tag_configure("HIGH", background="#fef2f2", foreground="#991b1b")
            self.scan_tree.tag_configure("MEDIUM", background="#fff7ed", foreground="#9a3412")
            self.scan_tree.tag_configure("LOW", background="#ffffff", foreground="#1e293b")

            vsb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.scan_tree.yview)
            hsb = ttk.Scrollbar(tree_wrap, orient="horizontal", command=self.scan_tree.xview)
            self.scan_tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
            self.scan_tree.grid(row=0, column=0, sticky="nsew")
            vsb.grid(row=0, column=1, sticky="ns")
            hsb.grid(row=1, column=0, sticky="ew")
            tree_wrap.rowconfigure(0, weight=1)
            tree_wrap.columnconfigure(0, weight=1)

            self.scan_tree.bind("<Button-1>", self._on_scan_tree_click)
            self.scan_tree.bind("<<TreeviewSelect>>", self._on_scan_tree_select)
            self.scan_tree.bind("<space>", self._on_scan_toggle_selected)

            tk.Label(
                card,
                textvariable=self.scan_detail_var,
                bg="#f8fafc",
                fg=TXT_DARK,
                padx=10,
                pady=6,
                wraplength=1040,
                justify="left",
                anchor="w",
                font=("Segoe UI", 9),
            ).pack(fill="x", pady=(0, 8))

            actions = tk.Frame(card, bg=BG_CARD)
            actions.pack(fill="x")
            ttk.Button(
                actions,
                text="Preview Removal (Dry Run)",
                command=lambda: self._remove_scanned(dry_run=True),
            ).pack(side="left", padx=(0, 8))
            ttk.Button(
                actions,
                text="Force-Stop & Remove Selected Apps",
                style="Danger.TButton",
                command=lambda: self._remove_scanned(dry_run=False),
            ).pack(side="left")

        # ---------------- TAB 4: INSTALL APK (INDEPENDENT) ----------------
        def _build_apk_tab(self) -> None:
            card = tk.Frame(
                self.tab_apk, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=20, pady=18
            )
            card.pack(fill="both", expand=True)

            tk.Label(
                card,
                text="Install Your Own App (.apk) on Your Phone",
                bg=BG_CARD,
                fg=TXT_DARK,
                font=("Segoe UI", 12, "bold"),
            ).pack(anchor="w")
            tk.Label(
                card,
                text="Automatically handles Android 5 through Android 15+ (including low-target-SDK bypass on newer Android).",
                bg=BG_CARD,
                fg=TXT_MUTED,
            ).pack(anchor="w", pady=(4, 14))

            apk_row = tk.Frame(card, bg=BG_CARD)
            apk_row.pack(fill="x", pady=(0, 12))
            ttk.Entry(apk_row, textvariable=self.apk_var, width=70).pack(
                side="left", fill="x", expand=True, padx=(0, 8)
            )
            ttk.Button(apk_row, text="Browse APK...", command=self._browse_apk).pack(side="left")

            ttk.Checkbutton(
                card,
                text="Grant Microphone permission (android.permission.RECORD_AUDIO)",
                style="Card.TCheckbutton",
                variable=self.perm_mic_var,
            ).pack(anchor="w", pady=2)
            ttk.Checkbutton(
                card,
                text="Grant Bluetooth permission (android.permission.BLUETOOTH_CONNECT)",
                style="Card.TCheckbutton",
                variable=self.perm_bt_var,
            ).pack(anchor="w", pady=(2, 14))

            ttk.Button(
                card,
                text="Install APK on Connected Phone",
                style="Primary.TButton",
                command=self._install_apk_only,
            ).pack(anchor="w", pady=(0, 12))

            tk.Label(
                card,
                textvariable=self.apk_status_var,
                bg="#f8fafc",
                fg=TXT_DARK,
                padx=12,
                pady=10,
                wraplength=900,
                justify="left",
                anchor="w",
            ).pack(fill="x")

        # ---------------- BOOTSTRAP & DEVICE POLLING ----------------
        def _bootstrap_async(self) -> None:
            def worker() -> None:
                try:
                    bootstrap.ensure_adb(
                        root_dir,
                        status_callback=lambda m: self._ui_call(
                            lambda msg=m: self.conn_sub_var.set(msg)
                        ),
                    )
                    try:
                        screen_mirror.ensure_scrcpy(
                            root_dir,
                            status_callback=lambda m: self._ui_call(
                                lambda msg=m: self.conn_sub_var.set(msg)
                            ),
                        )
                        self.scrcpy_ready = True
                    except Exception:
                        self.scrcpy_ready = False

                    client = ADBClient(workspace_root=root_dir)
                    client.start_server()
                    self.adb = client
                    self._ui_call(self._on_bootstrap_done)
                except Exception as exc:
                    self._ui_call(
                        lambda e=exc: (
                            self.conn_badge_var.set("Setup Error"),
                            self.conn_sub_var.set(str(e)),
                        )
                    )

            threading.Thread(target=worker, daemon=True).start()

        def _on_bootstrap_done(self) -> None:
            self.conn_badge_var.set("Waiting for Phone...")
            self.conn_sub_var.set(
                "Plug in your USB cable with USB Debugging ON, or click 'How to Connect / Wi-Fi Setup'."
            )
            self._schedule_device_poll(200)

        def _schedule_device_poll(self, delay_ms: int = 2000) -> None:
            if self._closing:
                return
            self._cancel_after("_poll_after_id")
            self._poll_after_id = self.master.after(delay_ms, self._poll_devices_once)

        def _poll_devices_once(self) -> None:
            self._poll_after_id = None
            if self.poll_in_flight or self.adb is None or self._closing:
                return
            self.poll_in_flight = True
            self.diag_counter += 1
            run_diag = self.diag_counter == 1 or self.diag_counter % 3 == 0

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
                self._ui_call(lambda d=found, h=hint: self._handle_devices(d, h))

            threading.Thread(target=worker, daemon=True).start()

        def _handle_devices(self, devices: List[DeviceInfo], hint: Optional[str]) -> None:
            self.poll_in_flight = False
            if self._closing:
                return

            prev_serial = self.selected_device.serial if self.selected_device else None
            self.devices = devices
            ready = [d for d in devices if d.status == "device"]
            unauth = [d for d in devices if d.status == "unauthorized"]

            if ready:
                if self.selected_device is None or self.selected_device.serial not in {
                    d.serial for d in ready
                }:
                    self.selected_device = ready[0]

                dev = self.selected_device
                self.conn_badge_var.set(f"Connected: {dev.display_name}")
                self.conn_pill.config(bg=GREEN_BG, fg=GREEN_FG)
                self.conn_sub_var.set(
                    f"Serial: {dev.serial}  •  Ready for Mirroring, Safe Bloatware Cleaning, Adware/Malware Scan & APK Install."
                )
                self.usb_hint_var.set("")
                self.switch_wifi_btn.config(
                    state="disabled" if ":" in dev.serial else "normal"
                )

                if len(ready) > 1:
                    labels = [f"{d.display_name} [{d.serial}]" for d in ready]
                    self.device_combo.config(values=labels)
                    self.device_combo_var.set(f"{dev.display_name} [{dev.serial}]")
                    self.device_combo.pack(side="left", padx=(10, 0))
                else:
                    self.device_combo.pack_forget()

                if prev_serial != dev.serial:
                    self._on_new_device_connected(dev)

            elif unauth:
                self.selected_device = None
                self.device_combo.pack_forget()
                self.switch_wifi_btn.config(state="disabled")
                self.conn_badge_var.set("Tap 'Allow' on Your Phone Screen")
                self.conn_pill.config(bg=AMBER_BG, fg=AMBER_FG)
                self.conn_sub_var.set(
                    "Check 'Always allow from this computer' and tap Allow / OK on the phone popup."
                )
                self.usb_hint_var.set("")
            else:
                self.selected_device = None
                self.auto_mirrored_serial = None
                self.device_combo.pack_forget()
                self.switch_wifi_btn.config(state="disabled")
                self.conn_badge_var.set("Waiting for Phone...")
                self.conn_pill.config(bg=AMBER_BG, fg=AMBER_FG)
                self.conn_sub_var.set(
                    "Plug in your USB cable with USB Debugging ON, or click 'How to Connect / Wi-Fi Setup'."
                )
                if hint is not None:
                    self.usb_hint_var.set(hint)

            self._schedule_device_poll(2500)

        def _on_device_combo_changed(self, _event: object) -> None:
            ready = [d for d in self.devices if d.status == "device"]
            idx = self.device_combo.current()
            if 0 <= idx < len(ready):
                self.selected_device = ready[idx]
                self._on_new_device_connected(self.selected_device)

        def _on_new_device_connected(self, dev: DeviceInfo) -> None:
            if self.auto_mirror_var.get() and self.scrcpy_ready:
                self._start_scrcpy_for_selected(force=False)
            self._schedule_embedded_refresh(250)
            self._scan_bloat_candidates()

        def _on_tab_changed(self, _event: object) -> None:
            current = self.notebook.select()
            if current == str(self.tab_mirror):
                self._schedule_embedded_refresh(200)
            elif current == str(self.tab_scan) and not self.scanned_apps and self.selected_device:
                self._scan_malware_adware()

        # ---------------- CONNECTION HELPERS ----------------
        def _show_why_usb_debugging(self) -> None:
            messagebox.showinfo(
                "Why Does Android Require USB Debugging?",
                "Android locks down every phone for your security so a random charger or laptop "
                "cannot silently read your screen or delete apps.\n\n"
                "Without USB Debugging (or Wireless Debugging) turned ON once by the phone owner, "
                "Windows/Linux only sees the phone as a flash drive (MTP) or charger—Android blocks "
                "all screen mirroring and app management commands.\n\n"
                "Tip: Once enabled and allowed once ('Always allow from this computer'), you can "
                "click 'Switch to Wi-Fi (Unplug Cable)' so future sessions work seamlessly over Wi-Fi!",
            )

        def _switch_to_wireless(self) -> None:
            if not self.adb or not self.selected_device:
                return
            serial = self.selected_device.serial
            self.conn_sub_var.set("Switching phone to Wireless ADB...")

            def worker() -> None:
                try:
                    target = self.adb.switch_to_wireless(serial)
                    self._ui_call(
                        lambda t=target: messagebox.showinfo(
                            "Wireless Mode Ready!",
                            f"Connected wirelessly to {t}!\n\nYou can now unplug the USB cable.",
                        )
                    )
                except Exception as exc:
                    self._ui_call(
                        lambda e=exc: messagebox.showwarning("Wireless Switch Failed", str(e))
                    )

            threading.Thread(target=worker, daemon=True).start()

        def _open_connect_dialog(self) -> None:
            win = tk.Toplevel(self.master)
            win.title("How to Connect Your Phone (USB or Wi-Fi)")
            win.geometry("620x460")
            win.configure(bg=BG_CARD)
            win.transient(self.master)

            pad = tk.Frame(win, bg=BG_CARD, padx=18, pady=16)
            pad.pack(fill="both", expand=True)

            tk.Label(
                pad, text="Option A: Connect with USB Cable (Android 5+)", bg=BG_CARD, fg=TXT_DARK, font=("Segoe UI", 11, "bold")
            ).pack(anchor="w")
            tk.Label(
                pad,
                text=(
                    "1. Open Settings → About phone (on Xiaomi tap 'MIUI/OS version' 7 times; "
                    "on Samsung/others tap 'Build number' 7 times).\n"
                    "2. Go to Settings → System / Additional settings → Developer options.\n"
                    "3. Turn ON 'USB debugging' (on Xiaomi, wait for the 10-sec countdown & tap OK, "
                    "and also turn ON 'USB debugging (Security settings)').\n"
                    "4. Plug in USB cable and tap 'Always allow from this computer' → Allow."
                ),
                bg=BG_CARD,
                fg=TXT_MUTED,
                wraplength=570,
                justify="left",
            ).pack(anchor="w", pady=(4, 14))

            tk.Label(
                pad, text="Option B: Connect Over Wi-Fi (Android 11+ / HDMI Broken-Screen Hub)", bg=BG_CARD, fg=TXT_DARK, font=("Segoe UI", 11, "bold")
            ).pack(anchor="w")
            tk.Label(
                pad,
                text="In Developer options → Wireless debugging, tap 'Pair device with pairing code' for first-time pairing, or enter the main IP:Port below.",
                bg=BG_CARD,
                fg=TXT_MUTED,
                wraplength=570,
                justify="left",
            ).pack(anchor="w", pady=(4, 8))

            row = tk.Frame(pad, bg=BG_CARD)
            row.pack(fill="x", pady=(0, 8))
            tk.Label(row, text="IP:Port:", bg=BG_CARD).pack(side="left", padx=(0, 4))
            ttk.Entry(row, textvariable=self.wifi_addr_var, width=22).pack(side="left", padx=(0, 10))
            tk.Label(row, text="Pair Code (optional):", bg=BG_CARD).pack(side="left", padx=(0, 4))
            ttk.Entry(row, textvariable=self.wifi_code_var, width=12).pack(side="left", padx=(0, 8))
            ttk.Button(row, text="Connect Wi-Fi", style="Primary.TButton", command=self._connect_wireless_adb).pack(side="left")

            tk.Label(
                pad,
                text=(
                    "Broken / Black Screen Tip: Phones with USB-C video out (e.g. Motorola Edge 50 Pro) can connect to a TV/monitor "
                    "using a USB-C HDMI + USB Mouse hub so you can see & enable USB/Wireless debugging once."
                ),
                bg="#fffbeb",
                fg="#92400e",
                padx=10,
                pady=8,
                wraplength=570,
                justify="left",
            ).pack(fill="x", pady=(10, 10))

            ttk.Button(pad, text="Close", command=win.destroy).pack(anchor="e")

        def _connect_wireless_adb(self) -> None:
            if not self.adb:
                return
            addr = self.wifi_addr_var.get().strip()
            code = self.wifi_code_var.get().strip()
            if not addr:
                messagebox.showinfo("Wi-Fi ADB", "Enter IP:Port shown on your phone.")
                return

            def worker() -> None:
                try:
                    if code:
                        res = self.adb.pair_wireless(addr, code)
                        if not res.ok:
                            self._ui_call(lambda m=res.combined_output: messagebox.showwarning("Pairing Failed", m))
                            return
                        self._ui_call(
                            lambda: messagebox.showinfo(
                                "Paired!",
                                "Paired! Now enter the main Wireless debugging IP:Port (clear Pair Code) and click Connect Wi-Fi.",
                            )
                        )
                        return
                    res = self.adb.connect_wireless(addr)
                    if not res.ok or "unable" in res.combined_output.lower():
                        self._ui_call(lambda m=res.combined_output: messagebox.showwarning("Wi-Fi Connect Failed", m))
                    else:
                        self._ui_call(lambda: self._poll_devices_once())
                except Exception as exc:
                    self._ui_call(lambda e=exc: messagebox.showwarning("Wi-Fi ADB Error", str(e)))

            threading.Thread(target=worker, daemon=True).start()

        # ---------------- MIRROR LOGIC ----------------
        def _start_scrcpy_for_selected(self, force: bool = False) -> None:
            if not self.selected_device:
                if force:
                    messagebox.showinfo("No Phone Connected", "Connect an authorized Android phone first.")
                return
            dev = self.selected_device
            if not force and self.mirror_session.is_running() and self.mirror_session.serial == dev.serial:
                return

            try:
                self.master.update_idletasks()
                win_x = self.master.winfo_x() + self.master.winfo_width() + 10
                win_y = max(20, self.master.winfo_y())
                win_h = max(600, self.master.winfo_height())
            except Exception:
                win_x = None
                win_y = None
                win_h = 680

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
                            "60 FPS HD Mirror is running! Click, scroll, drag, and type inside the mirror window."
                        )
                    )
                except Exception as exc:
                    self._ui_call(
                        lambda e=exc: self.mirror_status_var.set(
                            f"Using in-app mirror preview (scrcpy unavailable: {e})"
                        )
                    )

            threading.Thread(target=worker, daemon=True).start()

        def _stop_scrcpy(self) -> None:
            self.mirror_session.stop()
            self.mirror_status_var.set("60 FPS mirror stopped. In-app preview active.")
            self._schedule_embedded_refresh(200)

        def _restart_scrcpy_if_active(self) -> None:
            if self.mirror_session.is_running():
                self._start_scrcpy_for_selected(force=True)

        def _on_toggle_live_embed(self) -> None:
            if self.live_embed_var.get():
                self._schedule_embedded_refresh(200)
            else:
                self._cancel_after("_embed_after_id")

        def _schedule_embedded_refresh(self, delay_ms: int = 1200) -> None:
            if self._closing or not self.live_embed_var.get():
                return
            if self.notebook.select() != str(self.tab_mirror):
                return
            self._cancel_after("_embed_after_id")
            self._embed_after_id = self.master.after(delay_ms, self._refresh_embedded_once)

        def _refresh_embedded_once(self) -> None:
            self._embed_after_id = None
            if self._closing or self.mirror_refresh_in_flight or not self.adb or not self.selected_device:
                return
            if self.mirror_session.is_running() and self.mirror_photo is not None:
                self._schedule_embedded_refresh(1800)
                return

            self.mirror_refresh_in_flight = True
            serial = self.selected_device.serial

            def worker() -> None:
                try:
                    png_data = screen_mirror.capture_screen_png(self.adb, serial)
                    err = ""
                except Exception as exc:
                    png_data = b""
                    err = str(exc)
                self._ui_call(lambda d=png_data, e=err: self._render_embedded_frame(d, e))

            threading.Thread(target=worker, daemon=True).start()

        def _render_embedded_frame(self, png_data: bytes, err: str) -> None:
            self.mirror_refresh_in_flight = False
            if self._closing:
                return
            if png_data:
                dims = screen_mirror.parse_png_dimensions(png_data)
                try:
                    img = tk.PhotoImage(data=png_data)
                    cw = max(280, self.mirror_canvas.winfo_width() or 340)
                    ch = max(440, self.mirror_canvas.winfo_height() or 500)
                    if dims:
                        w, h = dims
                        scale = max(1, (w + cw - 1) // cw, (h + ch - 1) // ch)
                        disp_w, disp_h = max(1, w // scale), max(1, h // scale)
                    else:
                        scale = 4
                        disp_w, disp_h = img.width() // scale, img.height() // scale
                    self.mirror_scale = scale
                    if scale > 1:
                        img = img.subsample(scale, scale)
                    self.mirror_photo = img
                    cx, cy = cw // 2, ch // 2
                    self.mirror_image_rect = (cx - disp_w // 2, cy - disp_h // 2, disp_w, disp_h)
                    self.mirror_canvas.delete("all")
                    self.mirror_canvas.create_image(cx, cy, anchor="center", image=img)
                except Exception as render_exc:
                    self.mirror_status_var.set(f"Preview error: {render_exc}")
            elif err and not self.mirror_session.is_running():
                self.mirror_status_var.set(f"Waiting for screen frame: {err}")

            if self.live_embed_var.get():
                self._schedule_embedded_refresh(1200)

        def _canvas_to_device_coords(self, cx: int, cy: int) -> Optional[Tuple[int, int]]:
            if not self.mirror_image_rect:
                s = max(1, self.mirror_scale)
                return cx * s, cy * s
            x0, y0, dw, dh = self.mirror_image_rect
            rx, ry = cx - x0, cy - y0
            if rx < 0 or ry < 0 or rx > dw or ry > dh:
                return None
            s = max(1, self.mirror_scale)
            return rx * s, ry * s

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

            def worker() -> None:
                try:
                    if abs(x2 - x1) + abs(y2 - y1) > 15:
                        screen_mirror.swipe(self.adb, serial, p1[0], p1[1], p2[0], p2[1])
                    else:
                        screen_mirror.tap(self.adb, serial, p2[0], p2[1])
                finally:
                    self._ui_call(lambda: self.master.after(350, self._refresh_embedded_once))

            threading.Thread(target=worker, daemon=True).start()

        def _send_remote_key(self, key: str) -> None:
            if not self.adb or not self.selected_device:
                return
            serial = self.selected_device.serial

            def worker() -> None:
                try:
                    screen_mirror.send_key(self.adb, serial, key)
                finally:
                    self._ui_call(lambda: self.master.after(350, self._refresh_embedded_once))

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
                    self._ui_call(lambda: self.master.after(350, self._refresh_embedded_once))

            threading.Thread(target=worker, daemon=True).start()

        # ---------------- BLOATWARE TAB LOGIC ----------------
        def _scan_bloat_candidates(self) -> None:
            if not self.adb or not self.selected_device:
                self.bloat_status_var.set("Connect an authorized phone first.")
                return
            self.bloat_scan_gen += 1
            gen = self.bloat_scan_gen
            dev = self.selected_device
            mode = self.mode_var.get()
            self.bloat_status_var.set("Scanning safe apps...")

            def worker() -> None:
                try:
                    cands, skipped = debloater.scan_safe_candidates(
                        adb=self.adb, serial=dev.serial, device=dev, mode=mode, workspace_root=root_dir
                    )
                    self._ui_call(lambda c=cands, s=skipped: self._on_bloat_scanned(gen, c, s))
                except Exception as exc:
                    self._ui_call(lambda e=exc: self.bloat_status_var.set(f"Error: {e}"))

            threading.Thread(target=worker, daemon=True).start()

        def _on_bloat_scanned(
            self, gen: int, cands: List[debloater.SafeCandidate], _skipped: List[str]
        ) -> None:
            if gen != self.bloat_scan_gen or self._closing:
                return
            self.bloat_candidates = cands
            self.bloat_checked = {c.package: c.is_basic_default for c in cands}
            self._render_bloat_tree()

        def _render_bloat_tree(self) -> None:
            self.bloat_tree.delete(*self.bloat_tree.get_children())
            q = self.bloat_filter_var.get().strip().lower()
            for c in self.bloat_candidates:
                hay = f"{c.friendly_name} {c.provider} {c.description} {c.category} {c.package}".lower()
                if q and q not in hay:
                    continue
                mark = "[✓] Remove" if self.bloat_checked.get(c.package) else "[ ] Keep"
                self.bloat_tree.insert(
                    "",
                    "end",
                    iid=c.package,
                    values=(mark, c.friendly_name, c.provider, c.description, c.category, c.package),
                )
            sel_cnt = sum(1 for v in self.bloat_checked.values() if v)
            self.bloat_status_var.set(f"{sel_cnt} of {len(self.bloat_candidates)} safe apps selected")

        def _on_bloat_tree_click(self, event: object) -> None:
            col = self.bloat_tree.identify_column(event.x)
            row = self.bloat_tree.identify_row(event.y)
            if row and col == "#1":
                self._toggle_bloat_row(row)

        def _on_bloat_toggle_selected(self, _event: object) -> None:
            sel = self.bloat_tree.selection()
            if sel:
                self._toggle_bloat_row(sel[0])

        def _toggle_bloat_row(self, pkg: str) -> None:
            if pkg in self.bloat_checked:
                self.bloat_checked[pkg] = not self.bloat_checked[pkg]
                vals = list(self.bloat_tree.item(pkg, "values"))
                vals[0] = "[✓] Remove" if self.bloat_checked[pkg] else "[ ] Keep"
                self.bloat_tree.item(pkg, values=vals)
                sel_cnt = sum(1 for v in self.bloat_checked.values() if v)
                self.bloat_status_var.set(f"{sel_cnt} of {len(self.bloat_candidates)} safe apps selected")

        def _on_bloat_tree_select(self, _event: object) -> None:
            sel = self.bloat_tree.selection()
            if not sel:
                return
            pkg = sel[0]
            cand = next((c for c in self.bloat_candidates if c.package == pkg), None)
            if cand:
                self.bloat_detail_var.set(
                    f"{cand.friendly_name}  •  Built by: {cand.provider}  •  Package: {cand.package}\n"
                    f"What it does: {cand.description}"
                )

        def _bloat_select_all(self) -> None:
            for k in self.bloat_checked:
                self.bloat_checked[k] = True
            self._render_bloat_tree()

        def _bloat_keep_all(self) -> None:
            for k in self.bloat_checked:
                self.bloat_checked[k] = False
            self._render_bloat_tree()

        def _bloat_reset_defaults(self) -> None:
            for c in self.bloat_candidates:
                self.bloat_checked[c.package] = c.is_basic_default
            self._render_bloat_tree()

        def _run_debloat(self, dry_run: bool) -> None:
            if not self.adb or not self.selected_device:
                messagebox.showinfo("No Phone", "Connect an authorized phone first.")
                return
            picks = [pkg for pkg, checked in self.bloat_checked.items() if checked]
            if not picks:
                messagebox.showinfo("Nothing Selected", "Select at least one safe app to remove.")
                return
            serial = self.selected_device.serial
            mode = self.mode_var.get()
            self.bloat_progress_var.set(10)
            self.bloat_status_var.set("Running dry run..." if dry_run else "Cleaning selected bloatware...")

            def on_prog(_s: str, pct: int, msg: str) -> None:
                self._ui_call(
                    lambda p=pct, m=msg: (
                        self.bloat_progress_var.set(p),
                        self.bloat_status_var.set(m),
                    )
                )

            def worker() -> None:
                try:
                    res = pipeline.run_provisioning_pipeline(
                        serial=serial,
                        apk_path=None,
                        dry_run=dry_run,
                        workspace_root=root_dir,
                        progress_callback=on_prog,
                        adb_client=self.adb,
                        mode=mode,
                        selected_packages=picks,
                    )
                    self._ui_call(lambda r=res: self._on_debloat_done(r))
                except Exception as exc:
                    self._ui_call(lambda e=exc: messagebox.showerror("Error", str(e)))

            threading.Thread(target=worker, daemon=True).start()

        def _on_debloat_done(self, res: pipeline.PipelineResult) -> None:
            self.bloat_progress_var.set(100)
            if res.dry_run:
                messagebox.showinfo(
                    "Safe Dry Run Preview",
                    f"Preview complete for {res.device.display_name}.\n\n"
                    f"• Safe apps ready to remove: {len(res.debloat.matched)}\n"
                    f"• Essential system apps kept protected: {len(res.debloat.skipped_protected)}\n\n"
                    "No changes were made.",
                )
            else:
                self.last_debloat_log = res.debloat.log_path
                messagebox.showinfo(
                    "Bloatware Cleaning Complete",
                    f"Removed {len(res.debloat.removed)} safe bloatware app(s).\n"
                    f"Kept by your choice: {len(res.debloat.kept_by_user)}\n"
                    f"Protected system apps untouched: {len(res.debloat.skipped_protected)}\n\n"
                    f"Undo log: {res.debloat.log_path}",
                )
                self._scan_bloat_candidates()

        def _undo_debloat(self) -> None:
            if not self.adb or not self.selected_device:
                messagebox.showinfo("No Phone", "Connect an authorized phone first.")
                return
            serial = self.selected_device.serial

            def worker() -> None:
                try:
                    res = debloater.restore_device(
                        self.adb, serial, logs_dir=bootstrap.get_logs_dir(root_dir)
                    )
                    self._ui_call(
                        lambda r=res: (
                            messagebox.showinfo(
                                "Restore Complete",
                                f"Restored {len(r.restored)} app(s) on {r.serial}.",
                            ),
                            self._scan_bloat_candidates(),
                        )
                    )
                except Exception as exc:
                    self._ui_call(lambda e=exc: messagebox.showwarning("Restore Info", str(e)))

            threading.Thread(target=worker, daemon=True).start()

        # ---------------- TAB 3: ADWARE & MALWARE SCANNER LOGIC ----------------
        def _scan_malware_adware(self) -> None:
            if not self.adb or not self.selected_device:
                messagebox.showinfo("No Phone", "Connect an authorized phone first.")
                return
            self.scanner_gen += 1
            gen = self.scanner_gen
            serial = self.selected_device.serial
            self.scan_summary_var.set("Scanning Adware, Sideloaded APKs, Hidden Icons & Background Services...")

            def worker() -> None:
                try:
                    apps = scanner.scan_user_and_suspicious_apps(
                        adb=self.adb, serial=serial, workspace_root=root_dir
                    )
                    self._ui_call(lambda a=apps: self._on_malware_scanned(gen, a))
                except Exception as exc:
                    self._ui_call(lambda e=exc: self.scan_summary_var.set(f"Scan error: {e}"))

            threading.Thread(target=worker, daemon=True).start()

        def _on_malware_scanned(self, gen: int, apps: List[scanner.ScannedApp]) -> None:
            if gen != self.scanner_gen or self._closing:
                return
            self.scanned_apps = apps
            self.scanner_checked = {a.package: False for a in apps}
            self._render_scanner_tree()

        def _render_scanner_tree(self) -> None:
            self.scan_tree.delete(*self.scan_tree.get_children())
            bucket = self.scan_bucket_var.get()
            q = self.scan_filter_var.get().strip().lower()

            adware_cnt = sum(1 for a in self.scanned_apps if a.classification == "ADWARE")
            risk_cnt = sum(1 for a in self.scanned_apps if a.classification == "MALWARE_RISK")
            clean_cnt = sum(1 for a in self.scanned_apps if a.classification == "USER_APP")

            for a in self.scanned_apps:
                if bucket != "ALL" and a.classification != bucket:
                    continue
                reasons_str = "; ".join(a.reasons)
                hay = f"{a.classification} {a.risk_level} {a.friendly_name} {a.provider} {reasons_str} {a.description} {a.package}".lower()
                if q and q not in hay:
                    continue

                if a.classification == "ADWARE":
                    type_label = "ADWARE"
                    tag = "ADWARE"
                elif a.classification == "MALWARE_RISK":
                    type_label = f"{a.risk_level} RISK"
                    tag = a.risk_level
                else:
                    type_label = "SAFE USER APP"
                    tag = "LOW"

                mark = "[✓] Remove" if self.scanner_checked.get(a.package) else "[ ] Keep"
                self.scan_tree.insert(
                    "",
                    "end",
                    iid=a.package,
                    values=(mark, type_label, a.friendly_name, a.provider, reasons_str, a.description, a.package),
                    tags=(tag,),
                )

            sel_cnt = sum(1 for v in self.scanner_checked.values() if v)
            self.scan_summary_var.set(
                f"Found: {adware_cnt} Adware App(s)  |  {risk_cnt} Malware/Hidden Risk(s)  |  "
                f"{clean_cnt} Normal User App(s)   •   Selected to remove: {sel_cnt}"
            )

        def _on_scan_tree_click(self, event: object) -> None:
            col = self.scan_tree.identify_column(event.x)
            row = self.scan_tree.identify_row(event.y)
            if row and col == "#1":
                self._toggle_scan_row(row)

        def _on_scan_toggle_selected(self, _event: object) -> None:
            sel = self.scan_tree.selection()
            if sel:
                self._toggle_scan_row(sel[0])

        def _toggle_scan_row(self, pkg: str) -> None:
            if pkg in self.scanner_checked:
                self.scanner_checked[pkg] = not self.scanner_checked[pkg]
                vals = list(self.scan_tree.item(pkg, "values"))
                vals[0] = "[✓] Remove" if self.scanner_checked[pkg] else "[ ] Keep"
                self.scan_tree.item(pkg, values=vals)
                self._render_scanner_summary_only()

        def _render_scanner_summary_only(self) -> None:
            adware_cnt = sum(1 for a in self.scanned_apps if a.classification == "ADWARE")
            risk_cnt = sum(1 for a in self.scanned_apps if a.classification == "MALWARE_RISK")
            clean_cnt = sum(1 for a in self.scanned_apps if a.classification == "USER_APP")
            sel_cnt = sum(1 for v in self.scanner_checked.values() if v)
            self.scan_summary_var.set(
                f"Found: {adware_cnt} Adware App(s)  |  {risk_cnt} Malware/Hidden Risk(s)  |  "
                f"{clean_cnt} Normal User App(s)   •   Selected to remove: {sel_cnt}"
            )

        def _on_scan_tree_select(self, _event: object) -> None:
            sel = self.scan_tree.selection()
            if not sel:
                return
            pkg = sel[0]
            app = next((a for a in self.scanned_apps if a.package == pkg), None)
            if app:
                self.scan_detail_var.set(
                    f"[{app.classification} | {app.risk_level}] {app.friendly_name}  •  Built by: {app.provider}  •  Package: {app.package}\n"
                    f"What it does: {app.description}\n"
                    f"Detected behavior: {'; '.join(app.reasons)}"
                )

        def _select_adware_only(self) -> None:
            for a in self.scanned_apps:
                self.scanner_checked[a.package] = a.classification == "ADWARE"
            self._render_scanner_tree()

        def _select_adware_and_risks(self) -> None:
            for a in self.scanned_apps:
                self.scanner_checked[a.package] = a.classification in ("ADWARE", "MALWARE_RISK")
            self._render_scanner_tree()

        def _scan_select_all(self) -> None:
            for k in self.scanner_checked:
                self.scanner_checked[k] = True
            self._render_scanner_tree()

        def _scan_keep_all(self) -> None:
            for k in self.scanner_checked:
                self.scanner_checked[k] = False
            self._render_scanner_tree()

        def _remove_scanned(self, dry_run: bool) -> None:
            if not self.adb or not self.selected_device:
                messagebox.showinfo("No Phone", "Connect an authorized phone first.")
                return
            picks = [pkg for pkg, checked in self.scanner_checked.items() if checked]
            if not picks:
                messagebox.showinfo("Nothing Selected", "Select one or more apps in the table first.")
                return
            if not dry_run:
                ok = messagebox.askyesno(
                    "Confirm Removal",
                    f"Force-stop and remove {len(picks)} selected app(s)?",
                )
                if not ok:
                    return
            serial = self.selected_device.serial

            def worker() -> None:
                try:
                    res = scanner.remove_suspicious_apps(
                        adb=self.adb,
                        serial=serial,
                        packages=picks,
                        dry_run=dry_run,
                        logs_dir=bootstrap.get_logs_dir(root_dir),
                        workspace_root=root_dir,
                    )
                    self._ui_call(lambda r=res: self._on_scanned_removed(r))
                except Exception as exc:
                    self._ui_call(lambda e=exc: messagebox.showerror("Error", str(e)))

            threading.Thread(target=worker, daemon=True).start()

        def _on_scanned_removed(self, res: scanner.MalwareRemovalResult) -> None:
            if res.dry_run:
                messagebox.showinfo(
                    "Dry Run Preview",
                    f"Would force-stop & remove {len(res.removed)} app(s):\n\n" + "\n".join(res.removed[:20]),
                )
                return
            lines = [f"Removed {len(res.removed)} app(s)."]
            if res.needs_manual_admin_disable:
                lines.append(
                    "Blocked by Device Admin (disable in Settings -> Security -> Device admin apps using the Phone Mirror tab, then retry):\n"
                    + "\n".join(res.needs_manual_admin_disable)
                )
            elif res.failed:
                lines.append("Failed: " + ", ".join(x["package"] for x in res.failed))
            messagebox.showinfo("Removal Complete", "\n\n".join(lines))
            self._scan_malware_adware()

        # ---------------- TAB 4: APK INSTALL LOGIC ----------------
        def _browse_apk(self) -> None:
            chosen = filedialog.askopenfilename(
                title="Select Android APK",
                initialdir=str(root_dir / "apks"),
                filetypes=[("Android APK", "*.apk"), ("All files", "*.*")],
            )
            if chosen:
                self.apk_var.set(chosen)

        def _install_apk_only(self) -> None:
            if not self.adb or not self.selected_device:
                messagebox.showinfo("No Phone", "Connect an authorized phone first.")
                return
            apk_txt = self.apk_var.get().strip()
            if not apk_txt or not Path(apk_txt).is_file():
                messagebox.showwarning("Invalid APK", "Please select a valid .apk file.")
                return
            perms: List[str] = []
            if self.perm_mic_var.get():
                perms.append("android.permission.RECORD_AUDIO")
            if self.perm_bt_var.get():
                perms.append("android.permission.BLUETOOTH_CONNECT")
            serial = self.selected_device.serial
            self.apk_status_var.set(f"Installing {Path(apk_txt).name}...")

            def worker() -> None:
                try:
                    res = installer.install_apk(
                        adb=self.adb,
                        serial=serial,
                        apk_path=Path(apk_txt),
                        permissions=perms,
                    )
                    self._ui_call(
                        lambda r=res: self.apk_status_var.set(
                            f"Installed {r.apk_path.name} (package: {r.package_name or 'unknown'})\n"
                            f"Granted permissions: {', '.join(r.granted_permissions) or 'none'}"
                        )
                    )
                except Exception as exc:
                    self._ui_call(lambda e=exc: self.apk_status_var.set(f"Install failed: {e}"))

            threading.Thread(target=worker, daemon=True).start()

    SuprasutaDesktopApp(tk_root)
    tk_root.mainloop()
    return 0
