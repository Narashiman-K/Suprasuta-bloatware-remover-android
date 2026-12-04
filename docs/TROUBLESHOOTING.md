# Troubleshooting & FAQ

## 1. My phone is plugged in, but the app stays on Step 2 ("Waiting automatically for your device...")
- **Check the USB cable:** Many phone charging cables are power-only and have no data wires. Try the original cable or a known data cable.
- **Change USB mode on the phone:** Pull down the notification shade on your phone, tap *"Charging this device via USB"*, and switch it to **File Transfer (MTP)** or **PTP**.
- **Re-check Developer options:** Make sure **USB debugging** is toggled **ON**.
- **Windows USB Drivers:** Most Android phones work with Windows built-in drivers. For some older Samsung/MediaTek/Xiaomi phones, install the manufacturer's official USB driver if Device Manager shows a yellow warning icon.

## 2. It is stuck on Step 3 ("Allow USB debugging?")
- Unlock your phone screen—Android hides the authorization dialog while locked.
- Look for a popup titled **"Allow USB debugging?"**, check **"Always allow from this computer"**, and tap **Allow**.
- If no popup appears, toggle **USB debugging** OFF and ON again in Developer options, or tap **Revoke USB debugging authorizations** and replug the cable.

## 3. I removed an app and want it back
- Click **Restore / Undo** right on the completion screen in the wizard, or run:
  ```bash
  python main.py restore --serial <DEVICE_SERIAL>
  ```
- On Android 5/6 devices, the tool automatically falls back to `pm install-existing` and `pm install -r --user 0` from the system APK path if `cmd` is not present.

## 4. The 60 FPS mirror (`scrcpy`) doesn't open, or shows an error
- The wizard automatically keeps the **In-App Screen Preview** working via pure ADB (`screencap`), so you can still view and tap/type right inside the wizard window.
- If you have another copy of `adb.exe` running from another tool, close it so our workspace ADB (`./platform-tools/adb.exe`) owns the connection cleanly.

## 5. Installing an older APK on Android 14 / 15 fails
- The installer automatically runs `adb install -r --bypass-low-target-sdk-block <apk>` on Android 14+ and falls back to `adb install -r <apk>` on older Android versions.
