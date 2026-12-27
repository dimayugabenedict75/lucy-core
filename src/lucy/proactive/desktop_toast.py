"""A Windows notification for her reminders and messages (plan V8 M). On by default;
create runtime/data/no_desktop_notifications to turn it off."""
import logging
import os
import subprocess

from lucy import paths as _paths

logger = logging.getLogger("lucy.toast")

# The text travels in environment variables and becomes XML text nodes, so nothing in a message can run or break out.
_SCRIPT = r"""
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent(1)
$parts = $xml.GetElementsByTagName('text')
$null = $parts.Item(0).AppendChild($xml.CreateTextNode($env:LUCY_TOAST_TITLE))
$null = $parts.Item(1).AppendChild($xml.CreateTextNode($env:LUCY_TOAST_TEXT))
$id = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id).Show(
    [Windows.UI.Notifications.ToastNotification]::new($xml))
"""


def enabled() -> bool:
    return (os.name == "nt" and "PYTEST_CURRENT_TEST" not in os.environ
            and not (_paths.RUNTIME / "data" / "no_desktop_notifications").exists())


def show(title: str, text: str) -> None:
    """Fire and forget; a failed notification must never break a reminder."""
    if not enabled():
        return
    env = dict(os.environ, LUCY_TOAST_TITLE=title or "Lucy", LUCY_TOAST_TEXT=" ".join((text or "").split())[:200])
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", _SCRIPT], env=env,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as e:
        logger.warning("desktop notification failed: %s", e)
