"""The HTFanControl folder: Import (waiting room), windtracks (in use) and the index."""
import csv
import datetime
import io
import json
import os
import re
import sys
import zipfile
from pathlib import Path

from .matching import video_name
from .tracks import is_split_name, normalise

INDEX = "windtracks_index.csv"
FIELDS = ["title", "year", "file", "source", "imported", "radarr_id", "split"]
TYPES = (".txt", ".zip")
LIMIT = 20 * 1024 * 1024  # far larger than any real wind track


# Where HTFanControl's own installer puts it on a Raspberry Pi or other Linux computer.
LINUX_HOME = "/opt/HTFanControl"
PROGRAMS = ("HTFanControl.exe", "HTFanControl")   # Windows, then Linux and macOS


def program_name():
    """The file that marks an HTFanControl folder on this computer."""
    return PROGRAMS[0] if sys.platform == "win32" else PROGRAMS[1]


def sample_home():
    """An example folder to show in the empty box."""
    return "C:\\HTFanControl" if sys.platform == "win32" else LINUX_HOME


def is_home(path):
    """True if this folder holds HTFanControl itself."""
    return any((Path(path) / name).is_file() for name in PROGRAMS)


def default_home():
    """The folder to fill in when none is saved yet: HTFanControl's usual place on Linux, if it is there."""
    return LINUX_HOME if sys.platform != "win32" and is_home(LINUX_HOME) else ""


def find_home(text):
    """Check that the folder really is HTFanControl's."""
    text = (text or "").strip().strip('"')
    if not text:
        raise ValueError("Choose your HTFanControl folder first.")
    path = Path(text)
    if path.is_file():
        path = path.parent
    if not is_home(path):
        raise ValueError(f"HTFanControl was not found in {path}")
    return path


def missing_folders(home):
    """Names of the Import and windtracks folders that do not exist yet."""
    return [name for name in ("Import", "windtracks") if not (home / name).is_dir()]


def unwritable(home):
    """Names of the folders Breezarr would write to but may not (this user lacks permission).

    Better to say so when the folder is checked than to fail halfway through an import. A folder
    that does not exist yet counts as writable if the HTFanControl folder around it is."""
    bad = []
    for name in ("Import", "windtracks"):
        folder = home / name
        place = folder if folder.is_dir() else home
        if not os.access(place, os.W_OK | os.X_OK):
            bad.append(name)
    return bad


def create_folders(home):
    """Create the Import and windtracks folders if they are missing."""
    for name in ("Import", "windtracks"):
        try:
            (home / name).mkdir(exist_ok=True)
        except PermissionError:
            raise ValueError(f"Breezarr is not allowed to create {home / name}. Run Breezarr as the user "
                             "that owns the HTFanControl folder, or create the folder yourself.")


def track_files(folder):
    """The .txt and .zip wind track files in a folder, sorted by name."""
    if not folder.is_dir():
        return []
    return sorted(f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in TYPES)


# ---- index -------------------------------------------------------------------

def read_index(folder):
    """The index rows, always with every column (older indexes lack radarr_id)."""
    try:
        with (folder / INDEX).open(newline="", encoding="utf-8-sig") as f:
            return [{k: row.get(k) or "" for k in FIELDS} for row in csv.DictReader(f) if row.get("file")]
    except OSError:
        return []


def title_from_filename(stem):
    """Best guess at (title, year) for a track that was added by hand.

    A year in brackets, like Radarr writes it, wins: "Blade Runner 2049 (2017)" is the
    film from 2017, not "Blade Runner" from 2049. Only without brackets is a bare year used.
    """
    found = re.match(r"(.+?)[ ._]*[(\[]((?:19|20)\d\d)[)\]]", stem)
    if found:
        title, year = found.group(1), found.group(2)
    else:  # no brackets: the last bare year, so "Blade.Runner.2049.2017.1080p" is 2017
        bare = list(re.finditer(r"[ ._]((?:19|20)\d\d)(?!\d)", stem))
        if not bare or not stem[:bare[-1].start()].strip(" ._"):
            return stem, ""
        title, year = stem[:bare[-1].start()], bare[-1].group(1)
    return re.sub(r"[._]+", " ", title).strip(), year


def id_tags(stem):
    """The movie ids Radarr puts in file names, e.g. {imdb-tt1856101} {tmdb-335984}, as ("imdb", "tt1856101")."""
    return [(kind.lower(), value.lower()) for kind, value in re.findall(r"\{(imdb|tmdb)-([^}]+)\}", stem, re.I)]


def movie_ids(movie):
    """The same kind of ids for a Radarr movie."""
    ids = []
    if movie.get("imdbId"):
        ids.append(("imdb", str(movie["imdbId"]).lower()))
    if movie.get("tmdbId"):
        ids.append(("tmdb", str(movie["tmdbId"]).lower()))
    return ids


def sync_index(home, new_rows=(), library_movies=()):
    """Make the index list exactly the files in windtracks.

    Comparing names (not just counting) also catches renames and replacements.
    Given the Radarr library, a track named exactly like a movie's current file is
    tied to that movie (radarr_id), so a later upgrade can be followed reliably.
    Returns a warning if the file could not be written, otherwise "".
    """
    folder = home / "windtracks"
    if not folder.is_dir():
        return ""
    old = read_index(folder)
    known = {row["file"]: dict(row) for row in [*old, *new_rows]}
    current = {video_name(m).lower(): str(m["id"]) for m in library_movies if m.get("id") is not None and video_name(m)}
    by_tag = {tag: str(m["id"]) for m in library_movies if m.get("id") is not None for tag in movie_ids(m)}
    rows = []
    for f in track_files(folder):
        row = known.get(f.name)
        if not row:
            title, year = title_from_filename(f.stem)
            row = {"title": title, "year": year, "file": f.name, "source": "found in folder", "imported": ""}
            row["split"] = "yes" if is_split_name(f.stem) else ""
        row = {k: row.get(k) or "" for k in FIELDS}
        if not row["radarr_id"] and f.stem.lower() in current:
            row["radarr_id"] = current[f.stem.lower()]
        if not row["radarr_id"]:  # a hand-renamed track still carries the movie's id tag
            row["radarr_id"] = next((by_tag[t] for t in id_tags(f.stem) if t in by_tag), "")
        rows.append(row)
    try:
        with (folder / INDEX).open(encoding="utf-8-sig") as f:
            header = f.readline().strip().split(",")
    except OSError:
        header = []
    if rows == old and header == FIELDS:  # nothing changed, and the file already has every column
        return ""
    temp = folder / (INDEX + ".tmp")
    try:
        with temp.open("w", newline="", encoding="utf-8-sig") as f:  # -sig so Excel shows accents
            writer = csv.DictWriter(f, FIELDS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        temp.replace(folder / INDEX)
    except OSError:
        return "The index could not be updated. Is it open in another program?"
    return ""


def owned_checker(home):
    """Return a test for "do I already have a track for this movie?"."""
    folder = home / "windtracks"
    files = track_files(folder)
    stems = {f.stem.lower() for f in files}
    names = {f.name for f in files}
    titles = {(normalise(r["title"]), r["year"]) for r in read_index(folder) if r["file"] in names}
    titles |= {(normalise(t), y) for t, y in (title_from_filename(f.stem) for f in files) if y}

    def owned(movie, video):
        """True if this movie already has a track, by exact file name or by title and year."""
        return video.lower() in stems or (normalise(movie["title"]), str(movie.get("year"))) in titles

    return owned


# ---- import ------------------------------------------------------------------

def downloads_log(folder, value=None):
    """Remembers which movie each file the app downloaded belongs to."""
    path = folder / ".downloads.json"
    if value is not None:
        path.write_text(json.dumps(value, indent=1), encoding="utf-8")
        return value
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def inspect(data, lite=False):
    """Check the content and return (extension, data) that HTFanControl can load.

    lite=True keeps only the wind track (commands.txt) of an HTFanControl zip. The audio
    fingerprints are only needed to sync with a microphone, and they make up most of the size.
    """
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = [n for n in z.namelist() if not n.startswith("__MACOSX") and not n.endswith("/")]
            if "commands.txt" in names and not lite:  # HTFanControl's own zip format
                return ".zip", data
            texts = ["commands.txt"] if "commands.txt" in names else [n for n in names if n.lower().endswith(".txt")]
            if len(texts) != 1:
                raise ValueError(f"zip holds {len(texts)} text files; unpack it and keep the one you want")
            if z.getinfo(texts[0]).file_size > LIMIT:
                raise ValueError("file in zip is too large")
            data = z.read(texts[0])
    if not re.search(rb"(?m)^\s*\d{1,2}:\d{2}:\d{2}(\.\d+)?\s*,", data):
        raise ValueError("this does not look like a wind track (no timecodes found)")
    return ".txt", data


def import_file(home, name, movie, rename, replace, lite=False):
    """Move one file from Import to windtracks. Returns (new filename, note).

    A track that already exists is left alone unless "replace" is on, with one exception:
    a full zip (with fingerprints) takes the place of a plain .txt for the same movie, because
    it is the same track plus more. Raises ValueError, with the reason, when the file is skipped.
    """
    source = home / "Import" / name
    if source.stat().st_size > LIMIT:
        raise ValueError("file is too large")
    extension, data = inspect(source.read_bytes(), lite)
    stem = source.stem
    if rename:
        if movie.get("split"):
            raise ValueError("this is one part of a split movie. HTFanControl plays one track per movie file, "
                             "so a part cannot be renamed to it. Use a whole-movie track, or plain Import")
        stem = movie.get("video")
        if not stem:
            raise ValueError("no movie chosen")

    target = home / "windtracks" / (stem + extension)
    clashes = [p for p in (target.with_name(stem + e) for e in TYPES) if p.exists()]
    note = ""
    if clashes and not replace:
        existing = clashes[0].name
        if extension == ".zip" and all(c.suffix.lower() == ".txt" for c in clashes):
            note = f"replaced {existing}, which has no fingerprints"
        elif source.suffix.lower() == ".zip" and lite and extension == ".txt":
            raise ValueError(f"{existing} already exists, and Lite import would add nothing to it")
        elif extension == ".txt" and any(c.suffix.lower() == ".zip" for c in clashes):
            raise ValueError(f"{existing} already exists and has fingerprints. Tick Replace tracks to overwrite it")
        else:
            raise ValueError(f"{existing} already exists. Tick Replace tracks to overwrite it")
    target.write_bytes(data)
    for old in clashes:
        if old.name.lower() != target.name.lower():
            old.unlink()  # HTFanControl would otherwise keep loading the old one
    source.unlink()  # only after the new copy is safely written
    return target.name, note


def index_row(movie, saved, source):
    """One row of the index file: which movie a saved track belongs to and where it came from."""
    return {"title": movie["title"], "year": str(movie["year"]), "file": saved, "source": source,
            "imported": datetime.date.today().isoformat(), "radarr_id": str(movie.get("radarr_id") or ""),
            "split": "yes" if movie.get("split") else ""}
