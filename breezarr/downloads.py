"""Download track files from AVS Forum, or the HTFanControl app's files from Google Drive.

AVS blocks automated downloads. We respect that: the app identifies itself,
and stops at the first refusal instead of working around it. Google Drive is
only used when asked for (Prefer Fingerprint), one file at a time with a pause between files.
"""
import random
import re
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from .library import LIMIT, inspect
from .tracks import AGENT

TIMEOUT = {"file": 8, "app": 30}  # seconds; a plain track is tiny, a zip with fingerprints is not
PAUSE = 3                         # seconds between two Google Drive downloads, plus a little jitter
MANUAL = "Use its manual download button, then Collect manual downloads."
KEEP_FREE = 50 * 1024 * 1024      # an upload must leave this much room, so a small SD card never fills up completely
DRIVE = ("drive.google.com", "drive.usercontent.google.com", "docs.google.com")
_last_drive = [0.0]


class Blocked(ValueError):
    """The site is refusing us, so there is no point trying the next file."""


def allowed(url, kind="file"):
    """Only ever talk to AVS Forum (kind "file") or Google Drive (kind "app"), over HTTPS."""
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme != "https":
        return False
    if kind == "app":
        return host in DRIVE
    return host == "avsforum.com" or host.endswith(".avsforum.com")


class _SameSiteOnly(urllib.request.HTTPRedirectHandler):
    """Follow redirects only to hosts we are allowed to talk to."""
    kind = "file"

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """Follow a redirect only if it stays on the sites this kind of download may use."""
        if not allowed(newurl, self.kind):
            raise Blocked(f"The site redirected elsewhere. {MANUAL}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def safe_name(name):
    """Strip folders and characters Windows rejects from a filename sent by a server."""
    name = Path((name or "").replace("\\", "/")).name
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip(" .")


def fetch(url, kind="file"):
    """Return (filename, data). kind is "file" (AVS attachment) or "app" (Google Drive file)."""
    if not allowed(url, kind):
        raise ValueError("not a link this app downloads from")
    site = "Google Drive" if kind == "app" else "AVS"
    if kind == "app":  # be considerate: never hit Drive faster than one file every few seconds
        wait = _last_drive[0] + PAUSE + random.random() - time.time()
        if wait > 0:
            time.sleep(wait)
        _last_drive[0] = time.time()
    handler = type("Redirects", (_SameSiteOnly,), {"kind": kind})
    opener = urllib.request.build_opener(handler)
    request = urllib.request.Request(url, headers={"User-Agent": AGENT})
    try:
        with opener.open(request, timeout=TIMEOUT[kind]) as response:
            if not allowed(response.geturl(), kind):
                raise Blocked(f"{site} redirected elsewhere. {MANUAL}")
            name = response.headers.get_filename()
            data = response.read(LIMIT + 1)
    except (urllib.error.URLError, TimeoutError) as e:
        reason = f"HTTP {e.code}" if isinstance(e, urllib.error.HTTPError) else "no answer"
        raise Blocked(f"{site} did not give the app the file ({reason}). {MANUAL}")
    if len(data) > LIMIT:
        raise ValueError("file is too large")
    if data.lstrip()[:1] == b"<":
        raise Blocked(f"{site} sent a web page instead of the file. {MANUAL}")
    return name, data


def unique_name(folder, stem, extension):
    """A filename in folder that does not exist yet: "Name.txt", then "Name (2).txt" ..."""
    target, number = folder / (stem + extension), 2
    while target.exists():
        target, number = folder / f"{stem} ({number}){extension}", number + 1
    return target


def move_in(folder, source):
    """Move a file you downloaded yourself into Import, never overwriting. Returns the new name."""
    source = Path(source)
    extension = source.suffix.lower()
    if extension not in (".txt", ".zip") or not source.is_file():
        raise ValueError("not a .txt or .zip file")
    if source.stat().st_size > LIMIT:
        raise ValueError("file is too large")
    target = unique_name(folder, Path(safe_name(source.name) or "windtrack").stem, extension)
    shutil.move(str(source), str(target))
    return target.name


def save_new(folder, name, label, data):
    """Save into Import without overwriting anything."""
    extension = ".zip" if data[:2] == b"PK" else ".txt"
    stem = Path(safe_name(name) or safe_name(label) or "windtrack").stem
    target = unique_name(folder, stem, extension)
    target.write_bytes(data)
    return target.name


def add_upload(folder, name, data):
    """Save a file sent from the browser into Import, never overwriting. Returns the name it was saved as.

    The same checks as an import, so a wrong file is turned away now, with the reason, and not
    later in the middle of Process and Import. Raises ValueError with a readable reason.
    """
    base = Path((name or "").replace("\\", "/")).name      # never a folder, whatever the browser or a hand-made request says
    if Path(base).suffix.lower() not in (".txt", ".zip"):
        raise ValueError("not a .txt or .zip file")
    if not data:
        raise ValueError("the file is empty")
    if len(data) > LIMIT:
        raise ValueError("file is too large")
    if data.lstrip()[:1] == b"<":
        raise ValueError("this is a web page, not a wind track. Download the file itself")
    try:
        inspect(data)   # unreadable zips, zips with no wind track, text without timecodes
    except zipfile.BadZipFile:
        raise ValueError("this is not a valid zip file")
    if shutil.disk_usage(folder).free < len(data) + KEEP_FREE:
        raise ValueError("there is not enough free space on the disk")
    # The extension follows the content, as it does for downloads.
    extension = ".zip" if data[:2] == b"PK" else ".txt"
    target = unique_name(folder, safe_name(Path(base).stem)[:150] or "windtrack", extension)
    partial = target.with_name(target.name + ".part")   # invisible to the lists until it is complete
    partial.write_bytes(data)
    partial.replace(target)
    return target.name
