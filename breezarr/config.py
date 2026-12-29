"""Settings saved between runs.

The API key stays on this side: it is never sent back to the web page.
On Windows it is encrypted with DPAPI, so only your Windows account can read it.
Elsewhere it is stored in a file only your user can open (not encrypted).
"""
import base64
import json
import os
import sys
from pathlib import Path


def data_dir():
    """Per-user folder for settings and the cached track list."""
    base = os.environ.get("BREEZARR_DATA")
    if not base:
        root = os.environ.get("APPDATA") if sys.platform == "win32" else os.environ.get("XDG_CONFIG_HOME")
        root = Path(root or Path.home() / ".config")
        base, previous = root / "breezarr", root / "windtrack-matcher"  # name used before 0.4
        if previous.is_dir() and not base.exists():
            previous.rename(base)  # keep saved settings, and leave no stray copy of the key
    path = Path(base)
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_private(path, text):
    """Write a file readable by the current user only, replacing it in one step."""
    temp = path.with_suffix(".tmp")
    with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write(text)
    temp.replace(path)


def _dpapi(function_name, data):
    """Call Windows' built-in per-user encryption (CryptProtectData / CryptUnprotectData)."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]

    buffer = ctypes.create_string_buffer(data, len(data))
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    result = Blob()
    function = getattr(ctypes.windll.crypt32, function_name)
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise OSError("Windows could not encrypt or decrypt the API key")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        free = ctypes.windll.kernel32.LocalFree
        free.argtypes = [ctypes.c_void_p]
        free(ctypes.cast(result.data, ctypes.c_void_p))


def _seal(key):
    """Turn the API key into something safe to store (Windows: encrypted for this account)."""
    raw, method = key.encode(), "plain"
    if sys.platform == "win32":
        raw, method = _dpapi("CryptProtectData", raw), "dpapi"
    return {"method": method, "value": base64.b64encode(raw).decode()}


def _unseal(sealed):
    """Reverse _seal and return the API key."""
    raw = base64.b64decode(sealed["value"])
    if sealed["method"] == "dpapi":
        raw = _dpapi("CryptUnprotectData", raw)
    return raw.decode()


def load():
    """Read the saved settings; an empty dict if there are none or they are unreadable."""
    try:
        return json.loads((data_dir() / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(url, home, key, source="radarr", user=""):
    """Save the address, HTFanControl folder and sealed key (Kodi: also the user name) in a private file.
    Radarr and Kodi are kept apart, so switching between them never sends one's key to the other."""
    saved = load()
    saved["home"], saved["source"] = home, source
    if source == "kodi":
        saved["kodi"] = {"url": url, "user": user, "key": _seal(key)}
    else:
        saved["url"], saved["key"] = url, _seal(key)
    write_private(data_dir() / "settings.json", json.dumps(saved))


def forget():
    """Delete the saved settings, including the key."""
    (data_dir() / "settings.json").unlink(missing_ok=True)


def public_settings():
    """What the page is allowed to know: everything except the key itself."""
    saved = load()
    kodi = saved.get("kodi") or {}
    return {"source": saved.get("source") or "radarr",
            "url": saved.get("url") or os.environ.get("RADARR_URL", ""),
            "home": saved.get("home") or os.environ.get("HTFC_DIR", ""),
            "has_key": bool(saved.get("key") or os.environ.get("RADARR_API_KEY")),
            "kodi_url": kodi.get("url", ""), "kodi_user": kodi.get("user", ""), "kodi_has_key": bool(kodi.get("key"))}


def stored_key(url):
    """Return the saved key, but only for the address it was saved with.

    Without this check, changing the address would send your key to another server.
    """
    saved = load()
    if saved.get("key") and saved.get("url") == url:
        return _unseal(saved["key"])
    if url == os.environ.get("RADARR_URL", "").rstrip("/"):
        return os.environ.get("RADARR_API_KEY", "")
    return ""


def stored_kodi_key(url, user):
    """The saved Kodi password, but only for the address and user name it was saved with."""
    kodi = load().get("kodi") or {}
    if kodi.get("key") and kodi.get("url") == url and kodi.get("user", "") == user:
        return _unseal(kodi["key"])
    return ""
