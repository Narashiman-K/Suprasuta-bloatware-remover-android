# Suprasuta Android Provisioner — Architecture & Environment Rules

1. **Strict D-Drive Only:**
   - Never install global packages or write caches, logs, keys, or temp files to `C:` (including `C:\Users\...`).
   - Keep ADB binaries in `./platform-tools/` and ADB RSA keys/user data in `./.android/` (via `ANDROID_USER_HOME`).
   - Keep any future Python virtual environment (`.venv/`) inside this workspace, and set `PIP_CACHE_DIR` to `./.tmp/pip-cache` if external packages are ever added.
   - Always redirect `TEMP` and `TMP` to `./.tmp/` for scripts and launchers.

2. **Modular Architecture:**
   - Never put raw ADB commands or business logic inside `main.py` or UI layers (`src/wizard_ui.py`).
   - Every capability (`bootstrap`, `adb_client`, `debloater`, `installer`, `pipeline`, and future capabilities such as `kiosk`, `wifi`, `hardware_check`, `permissions`) must live in its own dedicated module under `src/`.

3. **Silent-First UX:**
   - Technical checks (ADB presence, ADB server startup, device polling, unsupported flag fallbacks) must run silently and automatically in the background.
   - End users must never be required to run terminal commands or manually install ADB.
   - Only prompt the user when physical interaction on the Android device is unavoidable (enabling USB Debugging, plugging in the cable, tapping "Allow"), using clear, non-technical, click-by-click instructions and automatic background detection.

4. **Cross-Platform:**
   - All file paths and subprocess calls must work cleanly on both Windows 11 and Linux using `pathlib.Path` and standard-library OS-agnostic APIs.

5. **Safety First:**
   - Every destructive or state-changing action MUST support `dry_run: bool = False`.
   - Use `pm uninstall -k --user 0 <pkg>` (reversible without root) and never touch packages in the `protected` blocklist.
   - Log all removed packages with timestamps to `logs/<serial>_removed.json` so every device can be restored via `cmd package install-existing <pkg>`.

6. **Backward Compatibility:**
   - Support older Android tablets (Android 5+ Lollipop) through Android 15+, gracefully handling unsupported ADB flags (e.g., `--bypass-low-target-sdk-block`), missing `cmd` binary (`pm install-existing` fallback), version-specific protected packages, and unsupported runtime permissions.
