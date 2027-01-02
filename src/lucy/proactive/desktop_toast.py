"""A Windows notification for her reminders and messages (plan V8 M). On by default;
create runtime/data/no_desktop_notifications to turn it off."""
import logging
import os
import re
import subprocess
from typing import Optional

from lucy import paths as _paths

logger = logging.getLogger("lucy.toast")
# Plan V9 P: toasts carry her own name and icon, not "Windows PowerShell"
APP_ID = "LucyCore.Lucy"
PROTOCOL = "lucy-chat"

# The text travels in environment variables and becomes XML text nodes, so nothing in a message can run or break out.
_SCRIPT = r"""
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent(1)
$parts = $xml.GetElementsByTagName('text')
$null = $parts.Item(0).AppendChild($xml.CreateTextNode($env:LUCY_TOAST_TITLE))
$null = $parts.Item(1).AppendChild($xml.CreateTextNode($env:LUCY_TOAST_TEXT))
if ($env:LUCY_TOAST_LAUNCH) {
    $xml.DocumentElement.SetAttribute('activationType', 'protocol')
    $xml.DocumentElement.SetAttribute('launch', $env:LUCY_TOAST_LAUNCH)
}
$id = $env:LUCY_TOAST_APP
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id).Show(
    [Windows.UI.Notifications.ToastNotification]::new($xml))
"""


def enabled() -> bool:
    return (os.name == "nt" and "PYTEST_CURRENT_TEST" not in os.environ
            and not (_paths.RUNTIME / "data" / "no_desktop_notifications").exists())


def registry_entries() -> dict:
    """{(key, value name): data} under HKEY_CURRENT_USER: her name and icon, and what a click on a toast starts."""
    app = rf"Software\Classes\AppUserModelId\{APP_ID}"
    entries = {(app, "DisplayName"): "Lucy", (app, "IconUri"): str(_paths.ROOT / "assets" / "logo" / "lucy_logo.png")}
    exe = _paths.ROOT / "desktop_tauri" / "target" / "release" / "lucy_desktop.exe"
    if exe.is_file():
        proto = rf"Software\Classes\{PROTOCOL}"
        entries[(proto, "")] = "URL:Lucy chat"
        entries[(proto, "URL Protocol")] = ""
        entries[(proto + r"\shell\open\command", "")] = f'"{exe}" "%1"'
    return entries


def _register() -> bool:
    """Write the entries (this user only). True = a click can open the chat."""
    import winreg

    entries = registry_entries()
    for (key, name), data in entries.items():
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as handle:
            winreg.SetValueEx(handle, name, 0, winreg.REG_SZ, data)
    return any(key.endswith("command") for key, _ in entries)


def launch_for(session: Optional[str]) -> str:
    return f"{PROTOCOL}:{session}" if session and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", session) else ""


def show(title: str, text: str, session: Optional[str] = None) -> None:
    """Fire and forget; a failed notification must never break a reminder."""
    if not enabled():
        return
    env = dict(os.environ, LUCY_TOAST_TITLE=title or "Lucy", LUCY_TOAST_TEXT=" ".join((text or "").split())[:200],
               LUCY_TOAST_APP=APP_ID)
    try:
        if _register():
            env["LUCY_TOAST_LAUNCH"] = launch_for(session)
        subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", _SCRIPT], env=env,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as e:
        logger.warning("desktop notification failed: %s", e)
