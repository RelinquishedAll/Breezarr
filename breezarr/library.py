"""The HTFanControl folder: Import (waiting room), windtracks (in use) and the index."""
import csv
import datetime
import io
import json
import re
import zipfile
from pathlib import Path

from .matching import video_name
from .tracks import is_split_name, normalise

INDEX = "windtracks_index.csv"
FIELDS = ["title", "year", "file", "source", "imported", "radarr_id", "split"]
TYPES = (".txt", ".zip")
LIMIT = 20 * 1024 * 1024  # far larger than any real wind track


def find_home(text):
    """Check that the folder really is HTFanControl's."""
    text = (text or "").strip().strip('"')
    if not text:
        raise ValueError("Choose your HTFanControl folder first.")
    path = Path(text)
    if path.is_file():
        path = path.parent
    if not any((path / name).is_file() for name in ("HTFanControl.exe", "HTFanControl")):
        raise ValueError(f"HTFanControl.exe was not found in {path}")
    return path


def missing_folders(home):
    """Names of the Import and windtracks folders that do not exist yet."""
    return [name for name in ("Import", "windtracks") if not (home / name).is_dir()]


def create_folders(home):
    """Create the Import and windtracks folders if they are missing."""
    for name in ("Import", "windtracks"):
        (home / name).mkdir(exist_ok=True)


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
    """Best guess at (title, year) for a track that was added by hand."""
    found = re.match(r"(.+?)[ ._\[(]+((?:19|20)\d\d)(?!\d)", stem)
    if not found:
        return stem, ""
    return re.sub(r"[._]+", " ", found.group(1)).strip(), found.group(2)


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
    """Move one file from Import to windtracks. Returns the new filename."""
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
    if clashes and not replace:
        raise ValueError(f"{clashes[0].name} already exists in windtracks")
    target.write_bytes(data)
    for old in clashes:
        if old.name.lower() != target.name.lower():
            old.unlink()  # HTFanControl would otherwise keep loading the old one
    source.unlink()  # only after the new copy is safely written
    return target.name


def index_row(movie, saved, source):
    """One row of the index file: which movie a saved track belongs to and where it came from."""
    return {"title": movie["title"], "year": str(movie["year"]), "file": saved, "source": source,
            "imported": datetime.date.today().isoformat(), "radarr_id": str(movie.get("radarr_id") or ""),
            "split": "yes" if movie.get("split") else ""}
