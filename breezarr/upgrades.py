"""Follow a movie file that Radarr has renamed (for example after a quality upgrade).

HTFanControl finds a track by the movie's filename. When Radarr replaces a file, the
track in windtracks no longer matches and must be renamed too. Nothing here talks to
Radarr: it is given the library and compares names.
"""
import datetime
from pathlib import Path

from . import library
from .matching import video_name
from .tracks import is_split_name, normalise


def _is_part(row):
    """Flagged when imported, or recognised by its name (covers older indexes without the flag)."""
    return bool(row["split"]) or is_split_name(Path(row["file"]).stem)


def split_parts(home):
    """Tracks that are one part of a movie cut in two (e.g. Lord of the Rings parts 1 and 2).

    HTFanControl loads exactly one track, named after the movie file, so a part can
    never be renamed to a single-file movie: it would play half a track over the whole film.
    """
    folder = home / "windtracks"
    present = {f.name for f in library.track_files(folder)}
    return [row["file"] for row in library.read_index(folder) if row["file"] in present and _is_part(row)]


def without_movie(home, library_movies, found):
    """Tracks in windtracks that belong to no movie in the library.

    These are not named like any movie file, would not be renamed by find(), and are not parts of a split
    movie. Typical: a track for a movie you no longer have, or for a release that was replaced.
    """
    folder = home / "windtracks"
    names = {video_name(m).lower() for m in library_movies if video_name(m)}
    skip = {item["file"] for item in found} | set(split_parts(home))
    return sorted(f.name for f in library.track_files(folder) if f.stem.lower() not in names and f.name not in skip)


def find(home, library_movies):
    """List the tracks whose name no longer matches their movie's current file.

    A track is tied to its movie by its library id (exact), then by the {imdb-}/{tmdb-} tag in
    its name (exact), and last by title and year (a guess, flagged so the person confirms it).
    """
    folder = home / "windtracks"
    present = {f.name for f in library.track_files(folder)}
    by_id = {str(m["id"]): m for m in library_movies if m.get("id") is not None}
    by_tag = {}
    for m in library_movies:
        for tag in library.movie_ids(m):
            by_tag.setdefault(tag, []).append(m)
    by_title = {}
    for m in library_movies:
        by_title.setdefault((normalise(m["title"]), str(m.get("year"))), []).append(m)

    found, taken = [], set()
    for row in library.read_index(folder):
        if row["file"] not in present or _is_part(row):
            continue
        movie, guess = by_id.get(row["radarr_id"]), False
        if not movie:  # a hand-renamed track still carries the {imdb-...} / {tmdb-...} tag of its movie
            tagged = {id(m): m for t in library.id_tags(Path(row["file"]).stem) for m in by_tag.get(t, [])}
            movie = next(iter(tagged.values())) if len(tagged) == 1 else None
        if not movie:
            candidates = by_title.get((normalise(row["title"]), row["year"]), [])
            movie, guess = (candidates[0], True) if len(candidates) == 1 else (None, False)
        current = video_name(movie) if movie else ""
        if not current:
            continue
        path = Path(row["file"])
        if path.stem.lower() == current.lower():
            continue  # already matches
        new = current + path.suffix
        # Never replace another track, including one we are about to rename to the same name.
        clash = new.lower() in taken or (folder / new).exists()
        taken.add(new.lower())
        found.append({"file": row["file"], "new": new, "title": movie["title"], "year": movie.get("year"),
                      "radarr_id": "" if movie.get("id") is None else str(movie["id"]), "guess": guess, "clash": clash})
    return found


def apply(home, renames):
    """Rename the given tracks (as returned by find). Returns messages."""
    folder = home / "windtracks"
    old_rows = {row["file"]: row for row in library.read_index(folder)}
    messages, rows = [], []
    for item in renames:
        source, target = folder / item["file"], folder / item["new"]
        if not source.is_file():
            messages.append(f"SKIPPED: {item['file']}: the file is no longer there")
            continue
        if target.exists() and target.name.lower() != source.name.lower():
            messages.append(f"SKIPPED: {item['file']}: {item['new']} already exists")
            continue
        try:
            source.rename(target)
        except OSError as e:
            messages.append(f"SKIPPED: {item['file']}: {e}")
            continue
        messages.append(f"Renamed: {item['file']} -> {item['new']}")
        row = dict(old_rows.get(item["file"], {}), title=item["title"], year=str(item["year"]), file=item["new"],
                   radarr_id=item["radarr_id"])
        row.setdefault("source", "renamed after upgrade")
        row["imported"] = row.get("imported") or datetime.date.today().isoformat()
        rows.append(row)
    warning = library.sync_index(home, rows)
    return messages + ([warning] if warning else [])
