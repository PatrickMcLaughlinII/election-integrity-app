"""Copy text to the Windows clipboard of the machine the server runs on (local, single-user tool).

Why clip.exe: the server may run hidden/background where PowerShell's Set-Clipboard (needs an STA thread) is
unreliable, while clip.exe works from any process in the signed-in desktop session. The text goes in on stdin,
never on a command line, and is never logged.
"""
import logging
import subprocess
import sys

log = logging.getLogger("eia.clipboard")


def copy_text(text: str) -> bool:
    """Return True if the text was handed to the clipboard. False (never raises) on other OSes or on failure."""
    if sys.platform != "win32" or not text:
        return False
    try:
        # UTF-16LE with BOM is what clip.exe reads as Unicode text.
        data = b"\xff\xfe" + text.encode("utf-16-le")
        done = subprocess.run(["clip.exe"], input=data, capture_output=True, timeout=10,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return done.returncode == 0
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("Could not copy to the clipboard: %s", exc.__class__.__name__)
        return False
