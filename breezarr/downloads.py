"""Download track files from AVS Forum.

AVS blocks automated downloads. We respect that: the app identifies itself,
and stops at the first refusal instead of working around it.
"""
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .library import LIMIT
from .tracks import AGENT

TIMEOUT = 8  # seconds; tracks are tiny, so a slow answer is a bad sign
MANUAL = "Use the file link and save the track into Import."


class Blocked(ValueError):
    """The site is refusing us, so there is no point trying the next file."""


def allowed(url):
    """Only ever talk to AVS Forum over HTTPS."""
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    return parts.scheme == "https" and (host == "avsforum.com" or host.endswith(".avsforum.com"))


def safe_name(name):
    """Strip folders and characters Windows rejects from a filename sent by a server."""
    name = Path((name or "").replace("\\", "/")).name
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip(" .")


def fetch(url):
    """Return (filename, data)."""
    if not allowed(url):
        raise ValueError("not an AVS Forum link")
    request = urllib.request.Request(url, headers={"User-Agent": AGENT})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            if not allowed(response.geturl()):
                raise Blocked(f"AVS redirected elsewhere. {MANUAL}")
            name = response.headers.get_filename()
            data = response.read(LIMIT + 1)
    except (urllib.error.URLError, TimeoutError) as e:
        reason = f"HTTP {e.code}" if isinstance(e, urllib.error.HTTPError) else "no answer"
        raise Blocked(f"AVS did not give the app the file ({reason}). {MANUAL}")
    if len(data) > LIMIT:
        raise ValueError("file is too large")
    if data.lstrip()[:1] == b"<":
        raise Blocked(f"AVS sent a web page instead of the file. {MANUAL}")
    return name, data


def save_new(folder, name, label, data):
    """Save into Import without overwriting anything."""
    extension = ".zip" if data[:2] == b"PK" else ".txt"
    stem = Path(safe_name(name) or safe_name(label) or "windtrack").stem
    target, number = folder / (stem + extension), 2
    while target.exists():
        target, number = folder / f"{stem} ({number}){extension}", number + 1
    target.write_bytes(data)
    return target.name
