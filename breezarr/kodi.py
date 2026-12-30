"""Read the movie library from Kodi over its JSON-RPC interface (HTTP). The one thing written back is a tag (see plan_tags).

Kodi has to have "Allow remote control via HTTP" switched on, the same setting HTFanControl needs to
follow Kodi playback. Nothing is read from Kodi's database files: Kodi maintains those itself, and
the web interface also works when Kodi runs on another device.

Each Kodi movie is turned into the same kind of dict the rest of the program already gets from Radarr:
title, year and the file name (without extension) that HTFanControl will look for.
"""
import base64
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from .library import LIMIT
from .radarr import _NoRedirect

PAGE = 500           # movies asked for per request
MAX_PAGES = 200      # 100,000 movies: far more than any library, so a broken server cannot loop us forever
PROPERTIES = ["title", "originaltitle", "year", "file", "imdbnumber"]

# Entries HTFanControl cannot name a track for: several files stacked together, add-on paths, and so on.
UNSUPPORTED = re.compile(r"(stack|multipath|plugin|videodb|upnp|special)://", re.I)


def track_name(path):
    """The name HTFanControl looks for: the file name without its extension. None if there is no single file.

    This follows HTFanControl's own Kodi player: a disc image played through bluray:// uses the name of
    the .iso, anything else uses the last part of the path (Windows or network paths alike).
    """
    path = (path or "").strip()
    if not path or UNSUPPORTED.match(path):
        return None
    if path.lower().startswith("bluray://"):
        decoded = urllib.parse.unquote(urllib.parse.unquote(path))
        iso = [part for part in re.split(r"[\\/]", decoded) if part.lower().endswith(".iso")]
        return iso[-1][:-4] or None if iso else None
    name = re.split(r"[\\/]", path)[-1]
    return (name.rsplit(".", 1)[0] if "." in name else name) or None


def year_of(name, kodi_year):
    """The year to match with. A (year) in the file name wins, because that is the year the wind tracks
    are named with; Kodi's own year can be a year off (regional release dates). None if there is no year."""
    in_name = re.findall(r"\(((?:19|20)\d\d)\)", name)
    if in_name:
        return int(in_name[-1])
    return int(kodi_year) if kodi_year else None


def _ids(kodi_id):
    """Kodi's single "imdbnumber" is the movie's main id: tt1234567 for IMDb, or a number (TMDB)."""
    kodi_id = (kodi_id or "").strip()
    if re.fullmatch(r"tt\d+", kodi_id):
        return {"imdbId": kodi_id}
    if kodi_id.isdigit():
        return {"tmdbId": int(kodi_id)}
    return {}


def to_movie(entry):
    """One Kodi movie as a Radarr-shaped dict, or None if it has no single playable file."""
    name = track_name(entry.get("file"))
    if not name or not entry.get("title"):
        return None
    movie = {"title": entry["title"], "year": year_of(name, entry.get("year")), "hasFile": True, "videoName": name}
    original = (entry.get("originaltitle") or "").strip()
    if original and original != entry["title"]:
        movie["originalTitle"] = original
    movie.update(_ids(entry.get("imdbnumber")))
    # Ties a track to its movie across renames. Only a real id is used: Kodi's own row numbers change
    # whenever its library is rebuilt, which could point a track at the wrong movie.
    stable = (entry.get("imdbnumber") or "").strip()
    movie["id"] = "kodi:" + stable if stable else None
    return movie


def call(url, user, password, method, params=None, timeout=30):
    """One JSON-RPC request. Raises ValueError with a readable message on any failure."""
    body = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params:
        body["params"] = params
    request = urllib.request.Request(url + "/jsonrpc", json.dumps(body).encode(), {"Content-Type": "application/json"})
    if user:
        request.add_header("Authorization", "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode())
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout) as response:
            raw = response.read(LIMIT * 8 + 1)
        if len(raw) > LIMIT * 8:
            raise ValueError("Kodi sent a reply that is far too large.")
        reply = json.loads(raw)
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise ValueError("Kodi rejected the username or password.")
        if 300 <= e.code < 400:
            raise ValueError("Kodi redirected the request. Use the final address.")
        if e.code == 404:
            raise ValueError("Kodi's web server did not answer at /jsonrpc. Check the port, and that "
                             "\"Allow remote control via HTTP\" is on in Kodi.")
        raise ValueError(f"Kodi returned HTTP {e.code}.")
    except urllib.error.URLError as e:
        raise ValueError(f"Could not reach Kodi: {e.reason}. Is the web server on, and the port right?")
    except json.JSONDecodeError:
        raise ValueError("That address did not return Kodi data. Check the port.")
    except OSError as e:
        raise ValueError(f"Could not reach Kodi: {e}")
    if not isinstance(reply, dict) or "result" not in reply:
        message = (reply.get("error") or {}).get("message") if isinstance(reply, dict) else None
        raise ValueError(f"Kodi said: {message or 'unexpected reply'}")
    return reply["result"]


def test_connection(url, user="", password=""):
    """Check that Kodi's web server answers and accepts the login, without reading the library."""
    call(url, user, password, "JSONRPC.Ping", timeout=10)


def _on_disk(path):
    try:
        return os.path.isfile(path)
    except (OSError, ValueError):
        return False


def drop_missing_files(entries):
    """Leave out Kodi entries whose file is gone from disk (a library that was never cleaned).

    This is only possible, and only done, when this computer can see the files: more than half of the
    entries with a plain local path must exist. Otherwise the paths mean nothing here (Kodi on another
    device, a drive that is not connected) and everything is kept. Returns (kept entries, number dropped)."""
    local = [e for e in entries if e.get("file") and not re.match(r"[a-z][a-z0-9+.-]+://", e["file"], re.I)]
    present = {id(e) for e in local if _on_disk(e["file"])}
    if not local or len(present) * 2 <= len(local):
        return entries, 0
    gone = {id(e) for e in local} - present
    return [e for e in entries if id(e) not in gone], len(gone)


def read_entries(url, user, password, properties):
    """Every movie in the Kodi library, with the given properties, read in pages."""
    entries, start = [], 0
    for _ in range(MAX_PAGES):
        part = call(url, user, password, "VideoLibrary.GetMovies", {
            "properties": properties, "sort": {"method": "title"}, "limits": {"start": start, "end": start + PAGE}})
        got = part.get("movies") or []
        entries += got
        total = (part.get("limits") or {}).get("total", 0)
        start += PAGE
        if not got or start >= total:
            break
    return entries


def movies_with_files(url, user="", password=""):
    """All movies in the Kodi library that are one playable file. Returns (movies, notes).

    `notes` says what was left out and why, for the person to read."""
    notes = []
    entries, missing = drop_missing_files(read_entries(url, user, password, PROPERTIES))
    if missing:
        notes.append(f"{missing} Kodi movie{'s' if missing != 1 else ''} left out because the file is not on disk. "
                     "Kodi's library is out of date: Clean library in Kodi removes them.")
    movies = [m for m in (to_movie(e) for e in entries) if m]
    left_out = len(entries) - len(movies)
    if left_out:
        notes.append(f"{left_out} Kodi movie{'s' if left_out != 1 else ''} left out: stacked files, add-on or "
                     "disc-folder paths have no single file name for a track to match.")
    return movies, notes


# ---- tagging (the only place this program writes to Kodi) ----------------------------------------------

def plan_tags(entries, track_names, tag):
    """Work out which movies need the tag added or removed. Nothing is changed here.

    A movie has a wind track when a file in windtracks has exactly the name HTFanControl will look for.
    Returns {"add": [(movieid, title, new tag list)], "remove": [...], "unchanged": number}.
    Only this one tag is ever touched; a movie's other tags are carried over as they are."""
    names = {name.lower() for name in track_names}
    plan = {"add": [], "remove": [], "unchanged": 0}
    for entry in entries:
        name = track_name(entry.get("file"))
        if not name or entry.get("movieid") is None:
            continue
        current = [t for t in (entry.get("tag") or []) if isinstance(t, str)]
        tagged = any(t.lower() == tag.lower() for t in current)
        has_track = name.lower() in names
        title = f"{entry.get('title')} ({year_of(name, entry.get('year')) or '?'})"
        if has_track and not tagged:
            plan["add"].append((entry["movieid"], title, current + [tag]))
        elif tagged and not has_track:
            plan["remove"].append((entry["movieid"], title, [t for t in current if t.lower() != tag.lower()]))
        else:
            plan["unchanged"] += 1 if tagged else 0
    return plan


def set_tags(url, user, password, movieid, tags):
    """Give one movie exactly this list of tags (the caller passes the full list, other tags included)."""
    call(url, user, password, "VideoLibrary.SetMovieDetails", {"movieid": int(movieid), "tag": tags})
