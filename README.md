# Suprasuta-Bloatware-remover

**Version:** `202612.1.0`  
**Copyright:** `@2026 Suprasuta, developed by Narashiman Krishnamurthy`

A friendly, zero-install desktop app for **Windows** and **Linux** that lets you:
1. **Mirror & control your Android phone or tablet directly from your laptop** (including broken/unresponsive screens).
2. **Safely remove unwanted pre-installed bloatware** (Android 5 through Android 15+) without rooting or risking your phone.
3. **Scan & remove sideloaded, hidden, or suspicious background apps** (including apps with no home-screen icon, unknown APK installers, active background services, Accessibility abuse, and Device Admin locks).
4. **Choose what to remove and what to keep** using **Basic (Default)** or **Advanced** safe modes.
5. **Install your own `.apk` app** and grant permissions automatically.
6. **Undo / Restore removed system bloatware** at any time in one click.

> **Zero setup hassle:** You do **not** need to install ADB, `scrcpy`, or Android Studio. Everything runs portably inside this project folder.

---

## Table of Contents

1. [What You Need Before Starting](#1-what-you-need-before-starting)
2. [Step-by-Step Guide (Non-Technical / Point & Click)](#2-step-by-step-guide-non-technical--point--click)
3. [Using the Live Phone Mirror & Broken Screen Mode](#3-using-the-live-phone-mirror--broken-screen-mode)
4. [Basic vs. Advanced Safe Modes](#4-basic-vs-advanced-safe-modes)
5. [How to Undo / Restore Removed Apps](#5-how-to-undo--restore-removed-apps)
6. [Power-User Command Line (CLI)](#6-power-user-command-line-cli)
7. [More Documentation](#7-more-documentation)

---

## 1. What You Need Before Starting

- A **Windows 10/11** or **Linux** computer with **Python 3.10+** installed.
- A **USB data cable** (make sure it transfers data, not a charge-only cable).
- An **Android phone or tablet** running **Android 5 (Lollipop) through Android 15+**.
- *(Optional)* If you also want to install a custom app, drop its `.apk` file inside the `apks/` folder.

---

## 2. Step-by-Step Guide (Non-Technical / Point & Click)

### Step 1: Launch the App
- **On Windows:** Double-click **`Start_Provisioner.bat`**.
- **On Linux:** Open a terminal in this folder and run:
  ```bash
  chmod +x start.sh
  ./start.sh
  ```

### Step 2: Wait for Automatic Tool Preparation (A Few Seconds)
The app automatically checks for portable Android tools (`ADB` and `scrcpy`) inside this folder and prepares them silently in the background. You do **not** need to type any commands.

### Step 3: Turn On USB Debugging on Your Android Phone
Follow these exact taps on your Android device:
1. Open **Settings**.
2. Tap **About phone** (or **About tablet**). *(On Samsung/Xiaomi, tap **Software information** or **MIUI/OS version** first.)*
3. Tap **Build number** **7 times** quickly until it says *"You are now a developer!"*.
4. Go **Back** to **Settings** and open **Developer options** *(check inside **System** or **Additional settings** if hidden)*.
5. Turn **ON** **USB debugging**.
6. Plug the USB cable into your phone and your computer.

> **Broken screen?** See [User Guide: Broken Screen & Mirroring](docs/USER_GUIDE_BROKEN_SCREEN_AND_MIRROR.md). If USB debugging was already enabled, simply plug in the cable and control everything from your laptop.

### Step 4: Tap "Allow" on Your Phone
A popup appears on your Android screen asking **"Allow USB debugging?"**:
1. Tick **"Always allow from this computer"**.
2. Tap **Allow** (or **OK**).

As soon as you tap **Allow**, the wizard automatically advances and opens the **Live Phone Mirror**.

### Step 5: Use Any of the 4 Independent Tabs
Once connected (via USB or click **"Switch to Wi-Fi (Unplug Cable)"** to go wireless!):
1. **1. Phone Screen Mirror (Completely Independent):** Open the 60 FPS mirror window or use the in-app phone screen, Back/Home/Recents/Wake/Power buttons, and laptop keyboard typing—without touching bloatware.
2. **2. Clean Bloatware (Completely Independent):** Pick **Basic (Default)** or **Advanced**, read plain-English **What It Does** and **Who Built It** (`Google`, `Phone Maker`, `Mobile Carrier`, `Outsider / Third-Party`) for every app, toggle Remove/Keep, run **Preview Only (Safe Dry Run)**, or **Clean Selected Bloatware** (with 1-click **Undo / Restore**).
3. **3. Adware & Malware Scan (Completely Independent):** Automatically separates **Adware Apps** (popups, system ads, app recommenders), **Malware / Hidden Risks** (no home-screen icon, Accessibility/Device Admin abuse), and **Normal User Apps** in a scrollable horizontal & vertical table.
4. **4. Install App (APK) (Completely Independent):** Install any `.apk` and auto-grant permissions safely on Android 5–15+.

---

## 3. Using the Live Phone Mirror & Broken Screen Mode

On the right-hand **Live Phone Mirror & Remote Control** panel:
- **60 FPS Mirror (`scrcpy`):** Click, scroll, drag, and type directly inside the mirror window using your laptop mouse and keyboard.
- **In-App Preview:** Click to tap, drag to swipe, or use the **Back**, **Home**, **Recents**, **Wake**, **Power**, and **Type** buttons directly inside the wizard.
- **Turn off physical phone screen:** Tick this checkbox to keep the physical mobile display dark while you control it from your laptop.

---

## 4. Basic vs. Advanced Safe Modes

- **Core safety guarantee:** Essential OS components (`SystemUI`, `Settings`, Wi-Fi, Bluetooth, audio/mic, keyboard/input, package installer, fallback launchers, and Android-version-critical dependencies) are locked in `protected` and **never shown or removed**—even in Advanced mode.
- **Reversible by design:** Apps are removed only for the active user profile (`pm uninstall -k --user 0 <pkg>`), meaning system partitions are never altered and no root is required.

---

## 5. How to Undo / Restore Removed Apps

Every removal is logged to `logs/<device-serial>_removed.json`.
- **In the Wizard:** Click **"Restore / Undo"** on Step 5 to restore the apps removed during setup.
- **From CLI:**
  ```bash
  python main.py restore --serial <DEVICE_SERIAL>
  ```

---

## 6. Power-User Command Line (CLI)

```bash
# Show version
python main.py --version

# List connected Android devices
python main.py devices

# Scan user-installed, sideloaded, hidden, and background suspicious apps
python main.py scan
python main.py scan --remove-high-risk --dry-run

# Launch portable 60 FPS screen mirror
python main.py mirror
python main.py mirror --turn-screen-off

# Dry-run preview in Basic (default) or Advanced mode
python main.py provision --mode basic --dry-run
python main.py provision --mode advanced --keep com.google.android.apps.maps --dry-run

# Use a specific brand or Android-version profile
python main.py provision --serial ABC123 --profile profiles/brands/samsung.json --apk apks/app.apk

# Restore previously removed packages
python main.py restore --serial ABC123
```

---

## 7. More Documentation

- [Brand & Android-Version Bloatware Catalog](docs/BLOATWARE_CATALOG.md) — 3,018 safe packages across 26 brand/carrier profiles and Android 5–15+.
- [User Guide: Broken Screen & Mirroring](docs/USER_GUIDE_BROKEN_SCREEN_AND_MIRROR.md) — Brand-by-brand USB debugging steps and broken-screen OTG tips.
- [Safety & Security Architecture](docs/SAFETY_AND_SECURITY.md) — How protection guardrails, SHA-256 verification, and non-root removal work.
- [Troubleshooting & FAQ](docs/TROUBLESHOOTING.md) — Quick solutions for cable, driver, and connection issues.
- [Changelog](CHANGELOG.md) | [Contributing](CONTRIBUTING.md) | [License](LICENSE)
