"""The web page and the small API behind it.

Security: by default it listens on this computer only. Either way it checks the Host header,
and every action needs a random token that only our own page receives.
"""
import argparse
import collections
import contextlib
import http.cookies
import ipaddress
import json
import os
import re
import secrets
import select
import socket
import subprocess
import sys
import threading
import urllib.parse
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__, auth, config, downloads, kodi, library, matching, radarr, tracks, upgrades

PORT = 8765
WEB = Path(__file__).parent / "web"
TOKEN = secrets.token_urlsafe(32)
PAGES = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
         "/style.css": ("style.css", "text/css"), "/wind.png": ("wind.png", "image/png"),
         "/login.js": ("login.js", "text/javascript")}
SESSIONS = auth.Sessions()       # who is signed in (only used when a password is set)
LIMITER = auth.Limiter()         # slows down password guessing
LOGIN_LOCK = threading.Lock()    # one password check at a time (see Handler.login)
NO_PASSWORD = ("Breezarr is listening on the network but no password is set, so it refuses to answer.\n"
               "On the device it runs on:  python3 breezarr.py --set-password")

# How this run is set up. main() fills it in; the defaults are a normal run on your own computer.
#   network    listening beyond this computer (then a login is required)
#   desktop    the person using the page sits at this computer, so it may open file dialogs and folders
RUN = {"host": "127.0.0.1", "port": PORT, "network": False, "desktop": True, "allow_hosts": [], "own_names": []}

movies = {}               # results of the last search, by id
renames = {}              # results of the last upgrade check, by id
orphans = {}              # tracks with no movie, from the last upgrade check, by id
lock = threading.Lock()   # one action at a time, so files are never written twice at once
UNLOCKED = {"/test"}      # actions that touch no files, so they may run while another action is busy (and can be cancelled)


# ---- actions: each takes the page's request and returns a reply ---------------

def has_desktop():
    """True if this computer has a screen the person could be looking at."""
    return sys.platform in ("win32", "darwin") or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def need_desktop(what):
    """File dialogs and folder windows open on this computer. Without someone sitting at it, they would
    wait for nobody, so refuse with a pointer to the browser-based way."""
    if not RUN["desktop"]:
        raise ValueError(f"{what} is only possible on the computer Breezarr runs on. Use the browser instead.")


def settings(params):
    """Saved settings for the page (never includes the API key), and what kind of run this is."""
    saved = config.public_settings()
    saved["home"] = saved["home"] or library.default_home()
    saved.update(desktop=RUN["desktop"], remote=RUN["network"] or not RUN["desktop"], device=socket.gethostname(),
                 sample_home=library.sample_home(), program=library.program_name(), user=params.get("_user", ""))
    return saved


def forget(params):
    """Delete the saved settings."""
    config.forget()
    return settings(params)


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
    """Check the address and login. If it works and the person ticked Remember, keep these settings, so
    they do not have to search first. Errors come back as readable messages."""
    source, url, user, key = connection_details(params)
    if source == "kodi":
        kodi.test_connection(url, user, key)
    else:
        radarr.test_connection(url, key)
    still_waiting = params.get("_waiting")          # set by the server, see Handler.waiting
    if params.get("remember") and (not callable(still_waiting) or still_waiting()):   # Cancel must not save in secret
        with lock:      # this action runs without the lock (see UNLOCKED), but saving must not overlap another save
            config.save(url, (params.get("home") or "").strip(), key, source, user)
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
    locked = library.unwritable(home)
    if locked and not warning:
        warning = (f"Breezarr is not allowed to write to {' and '.join(locked)}. Run Breezarr as the user that "
                   "owns the HTFanControl folder.")
    return {"home": str(home), "missing": library.missing_folders(home), "warning": warning}


def browse(params):
    """Show the system's file picker. A separate process keeps tkinter happy."""
    need_desktop("Choosing the HTFanControl file with a dialog")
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
    need_desktop("Collecting files from your Downloads folder")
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


def upload_file(home_text, name, data):
    """Add one file sent from the browser to the Import folder. Used when you are not sitting at the
    computer Breezarr runs on, and by drag and drop everywhere. Returns the name it was saved as."""
    home = library.find_home(home_text)
    library.create_folders(home)
    return {"saved": downloads.add_upload(home / "Import", name, data)}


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
    need_desktop("Opening the Import folder")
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


# ---- which addresses we answer to ----------------------------------------------------

# Host names that only exist inside a home network (so a website on the internet cannot own one).
HOME_SUFFIXES = (".local", ".lan", ".home.arpa", ".internal", ".localdomain")
HOST_FORMAT = r"[A-Za-z0-9._-]+(:\d{1,5})?|\[[0-9A-Fa-f:.]+\](:\d{1,5})?"


def host_name(header):
    """The name or address in a Host header, lower case and without the port. None if it is malformed."""
    if not header or not re.fullmatch(HOST_FORMAT, header):
        return None
    name = header.rsplit(":", 1)[0] if re.search(r":\d+$", header) else header
    return name.strip("[]").lower()


def is_loopback(name):
    """localhost, 127.0.0.1 or ::1: this very computer, which a tunnel also arrives as."""
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def host_allowed(header, network=False, names=()):
    """Do we answer to this Host header? This blocks DNS rebinding: a website that points its own
    domain at this computer would otherwise be able to talk to us from your browser.

    Local runs answer to this computer's own address only, on any port (a tunnel can use another one).
    A run on the network also answers to IP addresses, one-word names ("raspberrypi"), names that only
    exist in home networks (raspberrypi.local), this device's own names, and names you allowed."""
    name = host_name(header)
    if not name:
        return False
    if is_loopback(name):
        return True
    if not network:
        return False
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    return "." not in name or name.endswith(HOME_SUFFIXES) or name in {n.lower() for n in names}


# ---- web server ---------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    """Serves the page and the actions. Every request must come to an address we serve (host_allowed), and
    every action needs the per-run token that only our own page receives. When a password is set, it also
    needs a signed-in browser."""
    timeout = 120   # seconds a client may stay silent mid-request, so a stuck upload cannot hold a thread forever

    def reply(self, code, body, kind="application/json", extra=()):
        """Send a response with the security headers on every reply."""
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for name, value in extra:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def say(self, text):
        """Security-relevant events go to the console (on a service: the journal)."""
        print("Breezarr: " + text, file=sys.stderr, flush=True)

    def local_host(self):
        """Refuse host names we do not serve (see host_allowed)."""
        return host_allowed(self.headers.get("Host"), RUN["network"], RUN["allow_hosts"] + RUN["own_names"])

    # -- who is asking --

    def cookie_name(self):
        """One cookie per port the browser used. A tunnel and a Breezarr on this computer both look like
        127.0.0.1 to the browser, and cookies ignore ports, so without this they would sign each other out."""
        port = re.search(r":(\d+)$", self.headers.get("Host", ""))
        return "breezarr_" + (port.group(1) if port else "80")

    def cookie(self):
        """This browser's session cookie, or an empty string."""
        try:
            jar = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
        except http.cookies.CookieError:
            return ""
        morsel = jar.get(self.cookie_name())
        return morsel.value if morsel else ""

    def access(self):
        """(may use Breezarr, signed-in user name, state). State: "open" no login in use (a run on this
        computer), "yes" signed in, "login" has to sign in, "unset" listening on the network without a
        password, which is refused outright."""
        saved = auth.credentials()
        if not saved:
            return (False, "", "unset") if RUN["network"] else (True, "", "open")
        user = SESSIONS.user(self.cookie(), saved)
        return (True, user, "yes") if user else (False, "", "login")

    def read_json(self, limit):
        """The JSON body of this request."""
        length = int(self.headers.get("Content-Length", 0))
        if not 0 <= length <= limit:
            raise ValueError("Request too large.")
        return json.loads(self.rfile.read(length))

    # -- pages --

    def do_GET(self):
        """Serve the page files; the main page is the login page until you have signed in."""
        if not self.local_host():
            host = re.sub(r"[^\x21-\x7e]", "", self.headers.get("Host", ""))[:100]
            return self.reply(403, ("Breezarr does not answer to the address " + host + ". Use the device's IP "
                                    "address, or start Breezarr with --allow-host " + host.split(":")[0]).encode(), "text/plain")
        path = self.path.split("?")[0]
        if path not in PAGES:
            return self.reply(404, b"{}")
        allowed, user, state = self.access()
        if state == "unset":
            return self.reply(503, NO_PASSWORD.encode(), "text/plain")
        name, kind = PAGES[path]
        if path == "/":
            if not allowed:
                name = "login.html"          # no token, nothing of the real page, until you have signed in
            body = (WEB / name).read_bytes().replace(b"__TOKEN__", TOKEN.encode() if allowed else b"")
        else:
            body = (WEB / name).read_bytes()
        self.reply(200, body, kind)

    # -- actions --

    def do_POST(self):
        """Sign in, or run an action: needs an allowed Host header, a signed-in browser (if a password is
        set) and the per-run token."""
        if not self.local_host():
            return self.reply(403, b'{"error": "Please reload the page."}')
        try:
            if self.path == "/login":
                return self.login()
            allowed, user, state = self.access()
            if state == "unset":
                return self.reply(503, json.dumps({"error": NO_PASSWORD}).encode())
            if not allowed:
                return self.reply(401, b'{"error": "Your session has ended. Please sign in again.", "signin": true}')
            sent = self.headers.get("X-Token", "").encode()
            if (self.path not in ACTIONS and self.path not in ("/upload", "/logout")) \
                    or not secrets.compare_digest(sent, TOKEN.encode()):
                return self.reply(403, b'{"error": "Please reload the page."}')
            if self.path == "/logout":
                SESSIONS.end(self.cookie())
                return self.reply(200, b"{}", extra=[("Set-Cookie", self.cookie_name() + "=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax")])
            if self.path == "/upload":   # the body is the file itself, not JSON
                length = int(self.headers.get("Content-Length", 0))
                if not 0 <= length <= downloads.LIMIT:
                    raise ValueError("file is too large" if length > 0 else "the file is empty")
                name = urllib.parse.unquote(self.headers.get("X-Filename", ""))
                home = urllib.parse.unquote(self.headers.get("X-Home", ""))
                data = self.rfile.read(length)
                with lock:
                    result = upload_file(home, name, data)
            else:
                params = self.read_json(1_000_000)
                params["_user"] = user      # what the page may show; whatever the page sent under this name is replaced
                params["_waiting"] = self.waiting     # likewise: lets a slow action see that the page hung up (Cancel)
                with (contextlib.nullcontext() if self.path in UNLOCKED else lock):
                    result = ACTIONS[self.path](params)
            self.reply(200, json.dumps(result).encode())
        except (BrokenPipeError, ConnectionResetError):
            pass            # the page hung up before the answer was ready (Cancel, or a closed tab): nobody to tell
        except Exception as e:  # show the reason in the page instead of failing silently
            try:
                self.reply(400, json.dumps({"error": str(e)}).encode())
            except (BrokenPipeError, ConnectionResetError):
                pass

    def waiting(self):
        """True while the browser is still waiting for the answer. It hangs up when Cancel is pressed or the
        tab is closed; a hung-up connection shows as readable with nothing to read. Peeks, so takes no data."""
        try:
            if not select.select([self.connection], [], [], 0)[0]:
                return True
            return self.connection.recv(1, socket.MSG_PEEK) != b""
        except OSError:
            return False

    def refuse_login_wait(self, wait):
        """The reply for an address that has guessed wrong too often."""
        minutes = -(-wait // 60)
        self.reply(429, json.dumps({"error": f"Too many wrong attempts. Try again in {minutes} minute"
                                             f"{'' if minutes == 1 else 's'}."}).encode(),
                   extra=[("Retry-After", str(wait))])

    def login(self):
        """Check a user name and password and, if right, start a session."""
        if self.headers.get("X-Breezarr") != "1":     # a form on another website cannot add this header
            return self.reply(403, b'{"error": "Please reload the page."}')
        if not auth.credentials():
            return self.reply(400, json.dumps({"error": NO_PASSWORD if RUN["network"] else "No password is set."}).encode())
        address = self.client_address[0]
        wait = LIMITER.wait(address)
        if wait:                                       # a quick refusal, before any work is done
            return self.refuse_login_wait(wait)
        try:
            sent = self.read_json(10_000)              # read before taking the lock: a slow sender must not hold it
            user, password = str(sent.get("user", "")), str(sent.get("password", ""))
        except (ValueError, AttributeError):
            return self.reply(400, b'{"error": "Please reload the page."}')
        # One check at a time. A password check is slow and uses memory on purpose; without the lock, a flood of
        # simultaneous guesses would all pass the limit before the first failure was counted.
        with LOGIN_LOCK:
            wait = LIMITER.wait(address)
            if wait:
                return self.refuse_login_wait(wait)
            saved = auth.check(user, password)
            if saved:
                LIMITER.succeeded(address)
            else:
                LIMITER.failed(address)
        if not saved:
            self.say(f"wrong sign-in for {user[:40]!r} from {address}")
            return self.reply(401, b'{"error": "Wrong username or password."}')
        self.say(f"{saved['user']!r} signed in from {address}")
        cookie = SESSIONS.start(saved)
        # Lax, not Strict: a link to Breezarr from another page (a forum post, a bookmark app) should still find
        # you signed in. Lax still keeps the cookie out of requests that other websites make on your behalf.
        self.reply(200, b'{"ok": true}', extra=[("Set-Cookie", f"{self.cookie_name()}={cookie}; Path=/; "
                                                             f"Max-Age={auth.SESSION_SECONDS}; HttpOnly; SameSite=Lax")])

    def log_message(self, *args):
        """Keep the console quiet."""
        pass


# ---- starting ---------------------------------------------------------------------------

def parse_args(argv):
    """The options for starting the server."""
    parser = argparse.ArgumentParser(
        prog="breezarr.py", description="Breezarr: match your movies to HTFanControl wind tracks.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Other commands:\n"
               "  --check [--apply]  look for renamed movie files, without the page\n"
               "  --set-password     set the username and password for network access\n"
               "  --clear-password   remove that login")
    parser.add_argument("--no-browser", action="store_true", help="do not open the page")
    parser.add_argument("--listen", action="store_true",
                        help="answer to other devices on your network, not only this one (needs a password)")
    parser.add_argument("--host", default=os.environ.get("BREEZARR_HOST"),
                        help="the address to listen on (default 127.0.0.1; --listen means 0.0.0.0)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("BREEZARR_PORT") or PORT),
                        help=f"the port to listen on (default {PORT})")
    parser.add_argument("--allow-host", action="append", default=None, metavar="NAME",
                        help="another host name this device is reached by (repeat for several)")
    args = parser.parse_args(argv)
    # Names can also come from BREEZARR_ALLOW_HOST (comma separated), which is how the service is set up.
    args.allow_host = (args.allow_host or []) + [n.strip() for n in os.environ.get("BREEZARR_ALLOW_HOST", "").split(",") if n.strip()]
    if not 1 <= args.port <= 65535:
        parser.error("the port must be between 1 and 65535")
    args.host = "0.0.0.0" if args.listen and not args.host else (args.host or "127.0.0.1")
    return args


def startup_problem(network, saved_login):
    """Why Breezarr must not start like this, or "". Listening on the network without a password would
    hand its buttons (delete files, change your Kodi library, use your Radarr key) to everyone on it."""
    if network and not saved_login:
        return ("Listening on the network needs a password. Set one first, then start again:\n"
                "    python3 breezarr.py --set-password")
    return ""


def lan_address():
    """This device's address on the network (found without sending anything), or an empty string."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("10.255.255.255", 1))
            return probe.getsockname()[0]
    except OSError:
        return ""


def main(argv=None):
    """Start the server, and open the page if someone is sitting at this computer."""
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        sys.stdout.reconfigure(line_buffering=True)   # as a service the output goes to a pipe, which is otherwise held back
    except (AttributeError, ValueError):
        pass
    network = not is_loopback(args.host)
    problem = startup_problem(network, auth.credentials())
    if problem:
        sys.exit("Breezarr: " + problem)
    RUN.update(host=args.host, port=args.port, network=network, desktop=not network and has_desktop(),
               allow_hosts=args.allow_host, own_names=[socket.gethostname().lower()])

    class Server(ThreadingHTTPServer):
        address_family = socket.AF_INET6 if ":" in args.host else socket.AF_INET

    try:
        httpd = Server((args.host, args.port), Handler)
    except OSError as e:
        sys.exit(f"Breezarr: could not listen on {args.host}:{args.port} ({e.strerror}). Is Breezarr already running?")
    local = f"http://127.0.0.1:{args.port}"
    print(f"Breezarr {__version__} is running.  (Ctrl+C to stop)")
    if network:
        found = lan_address() if args.host in ("0.0.0.0", "::") else args.host
        names = [f"http://{found}:{args.port}"] if found else []
        names.append(f"http://{socket.gethostname()}:{args.port}")
        print("  On your network:  " + "   or   ".join(names))
        print("  The login was set with --set-password. The connection is not encrypted: use it at home.")
    else:
        print(f"  On this device:   {local}")
    if not args.no_browser and RUN["desktop"]:
        webbrowser.open(local)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
