# Lucy on Android (plan V8 P1)

A window onto the Lucy on your PC: the PC must be awake and Tailscale on. The browser version keeps working.

## One-time setup (Windows, PowerShell)
1. Install Android Studio. In its SDK Manager install: SDK Platform, Platform-Tools, Build-Tools,
   NDK (Side by side), Command-line Tools. Turn on Windows Developer Mode (Settings > System > For developers).
2. Set the variables, then open a new PowerShell:
```
[Environment]::SetEnvironmentVariable("JAVA_HOME", "C:\Program Files\Android\Android Studio\jbr", "User")
[Environment]::SetEnvironmentVariable("ANDROID_HOME", "$env:LOCALAPPDATA\Android\Sdk", "User")
$ndk = Get-ChildItem -Name "$env:LOCALAPPDATA\Android\Sdk\ndk" | Select-Object -Last 1
[Environment]::SetEnvironmentVariable("NDK_HOME", "$env:LOCALAPPDATA\Android\Sdk\ndk\$ndk", "User")
```
3. `rustup target add aarch64-linux-android armv7-linux-androideabi i686-linux-android x86_64-linux-android`
4. `cargo install tauri-cli --version "^2" --locked`

## Turning Lucy on from the phone (once, on the PC)
```
powershell -ExecutionPolicy Bypass -File ..\tools\install_waker.ps1
```
A small helper then runs from login and starts Lucy in the background when you press the button in the app. Any device
on your tailnet could do the same; other websites cannot. It can't wake a sleeping PC.

## Build (from mobile_tauri)
```
cargo tauri android init
cargo tauri icon logo.png
powershell -ExecutionPolicy Bypass -File .\add_permissions.ps1
cargo tauri android build --debug --apk --target aarch64
```
Copy the .apk (under `gen\android\app\build\outputs\apk\`) to the phone and open it; allow installing from that app.
This is a debug build for your own phone. A signed release build comes later.

## Checklist
1. Enter your address once; the chat loads and you sign in.
2. Close and reopen the app: it connects by itself and stays signed in.
3. Mic: the chat box, and the hold button in the avatar.
4. Her voice plays; the avatar shows.
5. The back button does something sensible.
6. The browser version still works.

## Notifications (plan V8 P2)
1. console.firebase.google.com: Add project (Analytics off is fine).
2. Add an Android app with package name `com.lucy.core.mobile`. Download `google-services.json` into `mobile_tauri\`.
3. Project settings > Service accounts > Generate new private key. Save it as
   `runtime\data\fcm_service_account.json`. **It is a secret: never share or commit it.**
4. `powershell -ExecutionPolicy Bypass -File .\add_permissions.ps1`, build the APK again, install it, open it once
   and allow notifications.
5. Restart Lucy, close the app, then from `Lucy_Core`: `.\.venv\Scripts\python.exe tools\push_test.py`

Only the kind of message ("Reminder") is sent, because Google can read what passes through. To include the text:
`Set-Content runtime\data\push_show_text on`. Xiaomi and similar phones: allow Autostart for Lucy, or
notifications may stop when the app is swiped away. Reminders, follow-ups and alerts are sent even with Lucy's chat
closed everywhere; greetings, check-ins and notices are only made while a Lucy window is open somewhere.


## Approve or Decline from the notification (plan V9 O)
Needs notifications (above). After pulling this change: run `add_permissions.ps1` again, build and install the APK,
open the app, sign in, then leave it once (the app saves Lucy's address as you leave). Restart Lucy.

Only a card number and a one-time token go through Google. The phone fetches the text from your PC, so Tailscale must
be on. A step too long to read in a notification, or an approval PIN, means you approve in the app.
