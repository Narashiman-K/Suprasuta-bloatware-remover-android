# User Guide: Enabling USB Debugging, Live Mirroring & Broken Screens

## 1. Enabling USB Debugging by Brand

The **Build number** option is in slightly different menus depending on your phone brand:

| Brand | Exact Menu Path to Tap "Build Number" 7 Times | Where "Developer Options" Appears |
|---|---|---|
| **Samsung (One UI)** | `Settings` → `About phone` → `Software information` → `Build number` | Bottom of main `Settings` |
| **Xiaomi / Redmi / POCO (MIUI / HyperOS)** | `Settings` → `About phone` → tap `MIUI version` / `OS version` 7 times | `Settings` → `Additional settings` → `Developer options` |
| **OPPO / Realme / OnePlus** | `Settings` → `About device` → `Version` → `Build number` | `Settings` → `System settings` / `Additional settings` → `Developer options` |
| **Vivo / iQOO** | `Settings` → `About phone` → `Software information` → `Build number` | `Settings` → `System management` → `Developer options` |
| **Motorola / Lenovo / Google Pixel** | `Settings` → `About phone` / `About tablet` → `Build number` | `Settings` → `System` → `Developer options` |

> **Xiaomi / OPPO / Realme Extra Tip:** On some MIUI/ColorOS devices, you may also see **"USB debugging (Security settings)"** or **"Disable permission monitoring"** inside Developer options—turning these ON helps if clicking/typing inside the mirror does not respond.

---

## 2. Controlling a Phone With a Broken Screen

### Case A: Touch is broken, screen is visible, and USB Debugging is ALREADY ON
1. Plug the USB cable into your phone and laptop.
2. Launch `Start_Provisioner.bat` (Windows) or `./start.sh` (Linux).
3. If your computer was previously authorized, the **Live Phone Mirror** opens automatically within 2 seconds.
4. Control the phone entirely with your laptop mouse and keyboard.
5. *(Optional)* Tick **"Turn off physical phone screen"** in the mirror pane.

### Case B: Touch is broken and you see the "Allow USB debugging?" popup (or USB Debugging is OFF)
Android's security requires a one-time confirmation on the device itself:
1. Plug a **USB-C / Micro-USB OTG adapter** into the phone and connect a standard **USB mouse** (wired or 2.4 GHz dongle).
2. A mouse cursor appears on the phone screen—use it to enable **USB debugging** (if off), then plug the phone into your laptop and tap **Always allow from this computer → Allow** (or use a USB-C hub so mouse + power/display work together, or click **"Try USB Mouse Mode (OTG)"** in the wizard where supported).
3. Once authorized once with **"Always allow"**, you never need the OTG mouse again for that computer.

### Case C: Screen is completely black (dead OLED/LCD) and USB Debugging is OFF
- If the phone supports **USB-C HDMI video out** (e.g., Samsung DeX / flagship USB-C DP Alt Mode), connect a **USB-C hub with HDMI + USB ports** to an external monitor and a USB mouse to enable USB debugging once.
- Once USB debugging is authorized, plug straight into your laptop and **Suprasuta-Bloatware-remover** will mirror and control the phone on your laptop screen.

---

## 3. Useful Laptop Shortcuts Inside the 60 FPS Mirror (`scrcpy`)

| Action | Laptop Shortcut (Windows / Linux) |
|---|---|
| **Tap / Click** | Left-click |
| **Scroll / Swipe** | Mouse wheel or click-and-drag |
| **Back** | Right-click (or `Alt + B`) |
| **Home** | Middle-click (or `Alt + H`) |
| **Turn physical screen off / on** | `Alt + O` / `Alt + Shift + O` |
| **Paste laptop clipboard to phone** | `Ctrl + V` |
