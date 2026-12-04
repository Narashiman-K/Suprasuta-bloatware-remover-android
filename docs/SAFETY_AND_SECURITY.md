# Safety & Security Architecture

`Suprasuta-Bloatware-remover` (`Version: 202612.1.0`) is designed so that non-technical users cannot accidentally brick or destabilize their Android device, and so that all tools stay isolated inside this workspace.

## 1. Non-Bricking Device Safety Guardrails

1. **No Root / System Partition Never Modified:**
   - Removals use `pm uninstall -k --user 0 <package>`, which uninstalls bloatware only for the primary user profile (`user 0`). The underlying system APK remains intact and recoverable.
2. **Strict Safe-List-Only UI:**
   - The wizard only displays packages verified as `Recommended` safe-to-remove in our curated profiles (`default_bloatware.json` or the `uad_lists.json`-derived brand/version profiles).
   - `Expert` and `Unsafe` system packages are excluded from selection and added to the `protected` blocklist.
3. **Code-Level Enforcement (`debloater.py`):**
   - Even if a caller passes a manual `selected_packages` list, `debloat_device(...)` strictly intersects it against `(safe_matched - protected)` and re-checks `pkg not in profile.protected` before running any command.
4. **Android Version-Specific Protections (Android 5–15+):**
   - **Android 5 & 6:** Excludes Android 6+/9+ packages and falls back cleanly from `cmd package install-existing` to `pm install-existing` / `pm install -r --user 0` during restore.
   - **Android 12+:** Automatically moves `com.google.android.apps.wellbeing` into `protected` (Settings UI dependency).
   - **Android 13+:** Protects `com.android.sdksandbox`, `com.google.android.sdksandbox`, and Wi-Fi HAL overlays.
   - **Android 14+:** Protects `com.android.intentresolver` (Share sheet), `com.android.virtualmachine.res`, and `com.oplus.safecenter`.
   - **Android 15+:** Protects `com.google.android.overlay.gmsconfig.photos` (prevents device unlock failure reported on Android 15 devices).
5. **Dry-Run Preview & Atomic Restore Logs:**
   - Every destructive flow supports `dry_run=True` with zero state changes.
   - Removals are atomically logged to `logs/<serial>_removed.json` for 1-click **Restore / Undo**.

## 2. Supply-Chain & Input Security

- **HTTPS-Only Downloads:** Portable `platform-tools` (`adb`) and `scrcpy` are fetched exclusively over `https://`.
- **SHA-256 Verification:** Downloaded `scrcpy` archives are verified against the official release `SHA256SUMS.txt` before extraction.
- **Zip-Slip & Tar-Slip Protection:** `safe_extract_zip` and `safe_extract_tar` reject `..`, absolute paths, symlinks, hardlinks, and device nodes.
- **Shell Injection Prevention:** Remote text typing (`send_text`) strips control characters and wraps input with `shlex.quote(...)`. ADB serials, package IDs, and permission names are strictly validated before execution.
- **Sideloaded & Hidden Malware Detection (`scanner.py`):** Scans third-party apps (`pm list packages -3 -i`), active background processes/services, launcher-less hidden apps, active Accessibility Services, and Device Admins while keeping `protected` OS packages untouched.
- **Workspace Isolation:** `ANDROID_USER_HOME`, `TEMP`, `TMP`, `ADB`, portable binaries, and logs stay strictly inside this project directory.
