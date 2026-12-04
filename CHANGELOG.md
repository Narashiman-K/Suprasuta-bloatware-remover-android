# Changelog

## Version `202612.1.0` (December 2026)

- **Guided Desktop Wizard & CLI Fallback:** 5-step zero-terminal setup wizard (`Start_Provisioner.bat` on Windows, `start.sh` on Linux) with silent portable `ADB` (`37.0.3-16887417`) and `scrcpy` (`v5.0.1`) bootstrap inside the workspace.
- **Auto-Launch Screen Mirror & Broken Screen Remote Control:** Automatic 60 FPS `scrcpy` mirroring upon device connection plus an embedded in-app ADB screen canvas with click-to-tap, drag-to-swipe, navigation keys (`Back`, `Home`, `Recents`, `Wake`, `Power`), remote text typing, `--turn-screen-off`, and `--otg` support.
- **Safe-List-Only Interactive Selection:** Added **Basic (Default)** and **Advanced** safety modes with live filter, **Select All**, **Keep All**, and **Defaults** controls strictly limited to safe `Recommended` packages.
- **Sideloaded, Hidden & Background App Scanner:** Added `src/scanner.py`, Step 4 **Sideloaded & Suspicious Apps** tab, and `python main.py scan` to detect non-Play-Store sideloads, launcher-less hidden apps, active background services, Accessibility abuse, and Device Admin locks, and force-stop/uninstall user-selected threats safely.
- **Full Brand & Android Version Coverage (Android 5–15+):** Generated 26 brand/carrier profiles and 11 Android version profiles (`android_5.json` through `android_15.json`) totaling 3,018 verified safe packages from `uad_lists.json`, with Android 5/6 restore fallbacks.
- **Security Hardening:** Added HTTPS enforcement, SHA-256 verification for `scrcpy`, Zip-Slip/Tar-Slip extraction guards, POSIX shell quoting for remote text input, and strict package/serial identifier validation.
- **Branding:** Added `Suprasuta-Bloatware-remover` `Version: 202612.1.0` top bar, workspace logo, and `@2026 Suprasuta, developed by Narashiman Krishnamurthy` copyright footer.
