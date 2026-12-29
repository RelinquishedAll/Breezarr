"""The local web page and the small API behind it.

Security: listens on this computer only, checks the Host header, and every
action needs a random token that only our own page receives.
"""
import collections
import json
import os
import secrets
import subprocess
import sys
import threading
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import config, downloads, kodi, library, matching, radarr, tracks, upgrades

PORT = 8765
WEB = Path(__file__).parent / "web"
TOKEN = secrets.token_urlsafe(32)
PAGES = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
         "/style.css": ("style.css", "text/css"), "/wind.png": ("wind.png", "image/png")}

movies = {}               # results of the last search, by id
renames = {}              # results of the last upgrade check, by id
orphans = {}              # tracks with no movie, from the last upgrade check, by id
lock = threading.Lock()   # one action at a time, so files are never written twice at once


# ---- actions: each takes the page's request and returns a reply ---------------

def settings(params):
    """Saved settings for the page (never includes the API key)."""
    return config.public_settings()


def forget(params):
    """Delete the saved settings."""
    config.forget()
    return config.public_settings()


def connection_details(params):
    """Address, login and source from the page. A saved password is used only for the address and user it was saved with."""
    url = radarr.clean_url(params.get("url"))
    if params.get("source") == "kodi":
        if not url:
            raise ValueError("Enter your Kodi address.")
        user = (params.get("user") or "").strip()
        return "kodi", url, user, params.get("key") or config.stored_kodi_key(url, user)
    key = (params.get("key") or "").strip() or config.stored_key(url)
    if not url or not key:
        raise ValueError("Enter your Radarr address and API key.")
    return "radarr", url, "", key


def test_connection(params):
    """Check the address and login, nothing else. Errors come back as readable messages."""
    source, url, user, key = connection_details(params)
    if source == "kodi":
        kodi.test_connection(url, user, key)
    else:
        radarr.test_connection(url, key)
    return {"ok": True}


def kodi_tags(params):
    """Tag the Kodi movies that have a wind track, so Kodi can group them (say, in a smart playlist).

    Without "apply" this only counts what would change. With it, the tag is added to movies that have a
    track in windtracks and removed from movies that no longer do. Other tags are left as they are."""
    source, url, user, key = connection_details(params)
    if source != "kodi":
        raise ValueError("Tagging needs Kodi as the library source.")
    tag = (params.get("tag") or "").strip()
    if not tag or len(tag) > 64 or any(ord(c) < 32 for c in tag):
        raise ValueError("Enter a tag name (up to 64 characters).")
    home = library.find_home(params.get("home"))
    names = [f.stem for f in library.track_files(home / "windtracks")]

    def current_plan():
        entries = kodi.read_entries(url, user, key, ["title", "year", "file", "tag"])
        entries, _ = kodi.drop_missing_files(entries)   # an entry for a file that is gone must not be tagged
        return kodi.plan_tags(entries, names, tag)

    plan = current_plan()
    summary = {"add": len(plan["add"]), "remove": len(plan["remove"]), "unchanged": plan["unchanged"],
               "examples": [t for _, t, _ in (plan["add"] + plan["remove"])[:5]]}
    if not params.get("apply"):
        return summary
    failed = []
    for movieid, title, tags in plan["add"] + plan["remove"]:
        try:
            kodi.set_tags(url, user, key, movieid, tags)
        except ValueError as e:
            failed.append(f"{title}: {e}")
            if len(failed) >= 3:      # something is wrong (permissions?): do not keep hammering Kodi
                break
    again = current_plan()
    return dict(summary, failed=failed, remaining=len(again["add"]) + len(again["remove"]))


def read_library(params):
    """Read the movie library from Radarr or Kodi, with the address and key the page sent (or the saved key).
    Returns (address, movies, folder text, notes about anything left out)."""
    source, url, user, key = connection_details(params)
    home_text = (params.get("home") or "").strip()
    if source == "kodi":
        movies, notes = kodi.movies_with_files(url, user, key)
    else:
        movies, notes = radarr.movies_with_files(url, key), []
    if params.get("remember"):
        config.save(url, home_text, key, source, user)
    return url, movies, home_text, notes


def search(params):
    """Read the library (Radarr or Kodi), match it to the available tracks and return the result rows for the page."""
    url, library_movies, home_text, notes = read_library(params)

    home, warning, owned = None, "", None
    if home_text or params.get("exclude"):
        home = library.find_home(home_text)
        warning = library.sync_index(home, library_movies=library_movies)
    if params.get("exclude"):
        owned = library.owned_checker(home)

    track_list, origin = tracks.load_tracks()
    movies.clear()
    rows = []
    copies = collections.Counter((m["title"], m.get("year")) for m in library_movies)
    for movie in sorted(library_movies, key=lambda m: tracks.normalise(m["title"])):
        video = matching.video_name(movie)
        if owned and owned(movie, video):
            continue
        status, hits = matching.match(movie, track_list)
        if status == "close":
            for hit in hits:
                hit["marks"] = matching.marks(hit["label"], f"{movie['title']} {movie.get('year')} {video}")
        ident = str(len(rows))
        movies[ident] = {"title": movie["title"], "year": movie.get("year"), "video": video, "tracks": hits,
                         "radarr_id": movie.get("id")}
        rows.append({"id": ident, "title": f"{movie['title']} ({movie.get('year')})", "status": status,
                     "file": video if copies[(movie["title"], movie.get("year"))] > 1 else "",   # tells copies of one movie apart
                     "link": "" if params.get("source") == "kodi" else f"{url}/movie/{movie.get('titleSlug') or movie.get('tmdbId')}",
                     "tracks": hits})
    return {"rows": rows, "total": len(library_movies), "excluded": len(library_movies) - len(rows),
            "tracks": len(track_list), "origin": origin, "warning": warning, "notice": " ".join(notes), "timeouts": downloads.TIMEOUT}


def setup(params):
    """Check (and optionally create) the Import and windtracks folders and refresh the index."""
    home = library.find_home(params.get("home"))
    if params.get("create"):
        library.create_folders(home)
    warning = library.sync_index(home)
    return {"home": str(home), "missing": library.missing_folders(home), "warning": warning}


def browse(params):
    """Show the system's file picker. A separate process keeps tkinter happy."""
    code = ("import tkinter, tkinter.filedialog as f; r = tkinter.Tk(); r.withdraw(); r.attributes('-topmost', True);"
            "print(f.askopenfilename(title='Locate HTFanControl.exe',"
            "filetypes=[('HTFanControl', 'HTFanControl*'), ('All files', '*')]))")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, encoding="utf-8",
                          env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    if done.returncode:
        raise ValueError("Could not open a file dialog. Type the folder path instead.")
    chosen = done.stdout.strip()
    return {"home": str(Path(chosen).parent) if chosen else ""}


def download(params):
    """Download one track. The page asks one at a time, so Cancel can stop between files.

    With app=true the HTFanControl app's file (on Google Drive, may include fingerprints) is
    fetched instead of the AVS attachment.
    """
    folder = library.find_home(params.get("home")) / "Import"
    if not folder.is_dir():
        raise ValueError("The Import folder does not exist yet. Click Check folder.")
    movie = movies.get(str(params.get("id")))
    number = params.get("track")
    if not movie or not isinstance(number, int) or not 0 <= number < len(movie["tracks"]):
        raise ValueError("Search results have expired. Search again.")
    # The address comes from our own track list, never from the page.
    track = movie["tracks"][number]
    kind = "app" if params.get("app") else "file"
    url = track.get("app_file") if kind == "app" else track.get("file")
    if not url:
        return {"ok": False, "kind": kind, "stop": False, "reason": "no download link",
                "message": f"FAILED: {movie['title']}: no download link"}
    try:
        name, data = downloads.fetch(url, kind)
        saved = downloads.save_new(folder, name, track["label"], data)
    except downloads.Blocked as e:
        return {"ok": False, "kind": kind, "stop": True, "reason": str(e), "message": f"FAILED: {movie['title']}: {e}"}
    except (ValueError, OSError) as e:
        return {"ok": False, "kind": kind, "stop": False, "reason": str(e), "message": f"FAILED: {movie['title']}: {e}"}
    log = library.downloads_log(folder)
    log[saved] = dict({k: movie[k] for k in ("title", "year", "video", "radarr_id")}, split=track["split"])
    library.downloads_log(folder, log)
    return {"ok": True, "kind": kind, "stop": False, "message": f"Downloaded: {movie['title']}"}


def pick_files(start):
    """Show the system's file picker for several .txt or .zip files. Returns their paths."""
    code = ("import json, sys, tkinter, tkinter.filedialog as f; r = tkinter.Tk(); r.withdraw();"
            "r.attributes('-topmost', True);"
            "chosen = f.askopenfilenames(title='Select downloaded wind tracks', initialdir=sys.argv[1],"
            "filetypes=[('Wind tracks', '*.txt *.zip'), ('All files', '*')]);"
            "print(json.dumps(list(r.tk.splitlist(chosen))))")
    done = subprocess.run([sys.executable, "-c", code, start], capture_output=True, encoding="utf-8",
                          env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    if done.returncode:
        raise ValueError("Could not open a file dialog. Copy the files into the Import folder by hand.")
    return json.loads(done.stdout.strip() or "[]")


def collect(params):
    """Move wind tracks you downloaded by hand into Import. The files are picked in our own
    dialog (never named by the page), and only .txt and .zip files are accepted."""
    home = library.find_home(params.get("home"))
    library.create_folders(home)
    downloads_folder = Path.home() / "Downloads"
    chosen = pick_files(str(downloads_folder if downloads_folder.is_dir() else Path.home()))
    messages = []
    for path in chosen:
        try:
            messages.append(f"Moved: {downloads.move_in(home / 'Import', path)}")
        except (ValueError, OSError) as e:
            messages.append(f"SKIPPED: {Path(path).name}: {e}")
    if not chosen:
        messages.append("No files selected.")
    return {"messages": messages, "moved": sum(m.startswith("Moved") for m in messages)}


def pending(params):
    """List what is waiting in Import, with a movie for each where possible."""
    folder = library.find_home(params.get("home")) / "Import"
    log = library.downloads_log(folder)
    files = []
    for f in library.track_files(folder):
        info = log.get(f.name)
        files.append({"name": f.name, "movie": f"{info['title']} ({info['year']})" if info else "",
                      "guess": "" if info else matching.guess_movie(f.name, movies)})
    copies = collections.Counter((m["title"], m["year"]) for m in movies.values())
    # Several files of one movie (say two releases in Kodi) get their file name added, so they can be told apart.
    label = lambda m: f"{m['title']} ({m['year']})" + (f" - {m['video']}" if copies[(m["title"], m["year"])] > 1 else "")
    return {"files": files, "movies": [{"id": k, "title": label(m)} for k, m in movies.items()]}


def import_files(params):
    """Import or rename the files the person ticked in the Import folder.

    Returns what was imported, what was skipped and why, and the detailed log lines.
    """
    home = library.find_home(params.get("home"))
    library.create_folders(home)
    log = library.downloads_log(home / "Import")
    # Only names that really are in Import are accepted, never paths from the page.
    present = {f.name for f in library.track_files(home / "Import")}
    messages, rows, imported, skipped = [], [], [], []
    for item in params.get("items", []):
        name = item.get("name")
        if name not in present:
            continue
        movie = log.get(name) or movies.get(str(item.get("id"))) or {}
        try:
            saved, note = library.import_file(home, name, movie, params.get("rename"), params.get("replace"), params.get("lite"))
        except (ValueError, OSError, zipfile.BadZipFile) as e:
            skipped.append({"name": name, "reason": str(e)})
            messages.append(f"SKIPPED: {name}: {e}")
            continue
        present.discard(name)
        log.pop(name, None)
        imported.append({"name": name, "saved": saved, "note": note})
        messages.append(f"Imported: {name} -> {saved}" + (f" ({note})" if note else ""))
        if movie.get("title"):
            rows.append(library.index_row(movie, saved, name))
    library.downloads_log(home / "Import", log)
    warning = library.sync_index(home, rows)
    return {"messages": messages + ([warning] if warning else []), "imported": imported, "skipped": skipped}


def open_import(params):
    """Show the Import folder in the system file browser (Explorer on Windows)."""
    home = library.find_home(params.get("home"))
    library.create_folders(home)
    folder = str(home / "Import")
    try:
        if sys.platform == "win32":
            os.startfile(folder)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", folder])
    except (OSError, AttributeError) as e:
        raise ValueError(f"Could not open the folder: {e}. It is {folder}")
    return {}


def empty_import(params):
    """Delete the wind track files waiting in Import (and the note of where they came from).
    The page asks for confirmation first. Anything else in the folder is left alone."""
    home = library.find_home(params.get("home"))
    folder = home / "Import"
    removed = 0
    for f in library.track_files(folder):
        try:
            f.unlink()
            removed += 1
        except OSError:
            pass
    library.downloads_log(folder, {})
    return {"removed": removed}


def upgrades_check(params):
    """Find tracks whose movie file has been renamed since the track was imported."""
    url, library_movies, home_text, notes = read_library(params)
    home = library.find_home(home_text)
    if not (home / "windtracks").is_dir():
        raise ValueError("The windtracks folder does not exist yet. Click Check folder.")
    warning = library.sync_index(home, library_movies=library_movies)
    renames.clear()
    items, found = [], upgrades.find(home, library_movies)
    for number, item in enumerate(found):
        renames[str(number)] = item
        items.append(dict(item, id=str(number)))
    orphans.clear()
    for number, name in enumerate(upgrades.without_movie(home, library_movies, found)):
        orphans[str(number)] = name
    return {"items": items, "parts": upgrades.split_parts(home), "warning": warning,
            "orphans": [{"id": number, "name": name} for number, name in orphans.items()],
            "checked": len(library.track_files(home / "windtracks"))}


def upgrades_rename(params):
    """Rename the ticked tracks. Names come from our last check, never from the page."""
    home = library.find_home(params.get("home"))
    chosen = []
    for ident in params.get("ids", []):
        item = renames.pop(str(ident), None)
        if item and not item["clash"]:
            chosen.append(item)
    if not chosen:
        raise ValueError("Nothing to rename. Check for upgraded files again.")
    return {"messages": upgrades.apply(home, chosen)}


def orphans_remove(params):
    """Delete orphaned tracks: tracks that belong to no movie in the library. The page asks for confirmation first.
    Names come from our last check, never from the page."""
    folder = library.find_home(params.get("home")) / "windtracks"
    messages = []
    for ident in params.get("ids", []):
        name = orphans.pop(str(ident), None)
        if not name or Path(name).name != name or not (folder / name).is_file():
            continue
        try:
            (folder / name).unlink()
            messages.append(f"Deleted: {name}")
        except OSError as e:
            messages.append(f"SKIPPED: {name}: {e}")
    if not messages:
        raise ValueError("Nothing to delete. Check for upgraded files again.")
    warning = library.sync_index(folder.parent)
    return {"messages": messages + ([warning] if warning else [])}


def upgrades_remove(params):
    """Delete leftover tracks: old tracks whose renamed twin already exists in windtracks.
    Names come from our last check, never from the page; nothing else can be deleted here.
    The page asks for confirmation first."""
    home = library.find_home(params.get("home"))
    folder = home / "windtracks"
    messages = []
    for ident in params.get("ids", []):
        item = renames.pop(str(ident), None)
        if not item:
            continue
        if not item["clash"] or not (folder / item["new"]).is_file():
            messages.append(f"SKIPPED: {item['file']}: there is no track with the new name, so it is not a leftover")
            continue
        try:
            (folder / item["file"]).unlink()
            messages.append(f"Removed: {item['file']}")
        except OSError as e:
            messages.append(f"SKIPPED: {item['file']}: {e}")
    if not messages:
        raise ValueError("Nothing to remove. Check for upgraded files again.")
    warning = library.sync_index(home)
    return {"messages": messages + ([warning] if warning else [])}


ACTIONS = {"/settings": settings, "/forget": forget, "/search": search, "/test": test_connection, "/kodi_tags": kodi_tags, "/setup": setup, "/browse": browse,
           "/download": download, "/collect": collect, "/pending": pending, "/import": import_files,
           "/upgrades": upgrades_check, "/rename": upgrades_rename, "/remove": upgrades_remove, "/removeorphans": orphans_remove,
           "/openimport": open_import, "/emptyimport": empty_import}


# ---- web server ---------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    """Serves the page and the actions, only to this computer and only with the per-run token."""
    def reply(self, code, body, kind="application/json"):
        """Send a response with the security headers on every reply."""
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def local_host(self):
        """Refuse other host names: blocks a website that points its domain at 127.0.0.1."""
        port = self.server.server_address[1]
        return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def do_GET(self):
        """Serve the page files."""
        if not self.local_host() or self.path not in PAGES:
            return self.reply(404, b"{}")
        name, kind = PAGES[self.path]
        body = (WEB / name).read_bytes()
        if name == "index.html":
            body = body.replace(b"__TOKEN__", TOKEN.encode())
        self.reply(200, body, kind)

    def do_POST(self):
        """Run an action: needs a local Host header and the per-run token."""
        sent = self.headers.get("X-Token", "").encode()
        if not self.local_host() or self.path not in ACTIONS or not secrets.compare_digest(sent, TOKEN.encode()):
            return self.reply(403, b'{"error": "Please reload the page."}')
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 <= length <= 1_000_000:
                raise ValueError("Request too large.")
            params = json.loads(self.rfile.read(length))
            with lock:
                result = ACTIONS[self.path](params)
            self.reply(200, json.dumps(result).encode())
        except Exception as e:  # show the reason in the page instead of failing silently
            self.reply(400, json.dumps({"error": str(e)}).encode())

    def log_message(self, *args):
        """Keep the console quiet."""
        pass  # keep the console quiet


def main():
    """Start the local server and open the page."""
    address = f"http://127.0.0.1:{PORT}"
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        sys.exit(f"Port {PORT} is busy. Is Breezarr already running?")
    print(f"Breezarr: {address}  (Ctrl+C to stop)")
    if "--no-browser" not in sys.argv:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
