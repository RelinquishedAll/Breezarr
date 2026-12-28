"""Decide which wind tracks belong to which movie."""
import difflib
import re
from pathlib import Path

from .tracks import edition_of, normalise


def video_name(movie):
    """The movie's filename without extension: the name HTFanControl looks for."""
    path = (movie.get("movieFile") or {}).get("relativePath") or ""
    return Path(path.replace("\\", "/")).stem


def compare(movie, track):
    """Return ("found" | "close" | None, reason)."""
    year, track_year = movie.get("year"), track["year"]
    gap = abs(year - track_year) if year and track_year else None
    if gap is not None and gap > 1:
        return None, ""

    main, key = normalise(movie["title"]), track["key"]
    if key == main:
        reasons = []
        if gap != 0:
            reasons.append("year differs or is missing")
        edition = edition_of(normalise(f"{(movie.get('movieFile') or {}).get('edition') or ''} {video_name(movie)}"))
        if edition != track["edition"]:
            reasons.append(f"cut may differ (file: {edition or 'unlabelled'}, track: {track['edition'] or 'unlabelled'})")
        if track["split"]:
            reasons.append("track is split into parts; HTFanControl needs one track per movie file")
        return ("close", "; ".join(reasons)) if reasons else ("found", "")

    others = [movie.get("originalTitle")] + [a.get("title") for a in movie.get("alternateTitles") or []]
    if key in [normalise(t or "") for t in others]:
        return "close", "matched on an alternate title"
    # Different numbers mean different films (sequels).
    if re.findall(r"\d+", key) != re.findall(r"\d+", main):
        return None, ""
    a, b = set(key.split()), set(main.split())
    if gap == 0 and min(len(a), len(b)) >= 2 and (a <= b or b <= a):
        return "close", "title partly matches"
    if difflib.SequenceMatcher(None, key, main).ratio() >= 0.88:
        return "close", "similar title"
    return None, ""


def match(movie, track_list):
    """Best status for one movie, with the tracks that earned it."""
    hits = {"found": [], "close": []}
    for track in track_list:
        status, reason = compare(movie, track)
        if status:
            hits[status].append(dict(track, reason=reason))
    status = "found" if hits["found"] else "close" if hits["close"] else "none"
    return status, hits.get(status, [])


def guess_movie(filename, movies):
    """Suggest a movie for a file you downloaded yourself. `movies` maps id -> movie."""
    stem = Path(filename).stem
    year = re.search(r"(?:19|20)\d\d(?!.*(?:19|20)\d\d)", stem)
    name = normalise(stem[:year.start()] if year and year.start() else stem)

    # "MASTER AND COMMANDER" should find "Master and Commander: The Far Side of the World".
    if len(name.split()) >= 3:
        starts = [k for k, m in movies.items() if (normalise(m["title"]) + " ").startswith(name + " ")]
        if len(starts) == 1:
            return starts[0]

    best, score = "", 0.8
    for key, movie in movies.items():
        if year and str(movie["year"]) != year.group() and normalise(movie["title"]) != normalise(stem):
            continue
        ratio = difflib.SequenceMatcher(None, name, normalise(movie["title"])).ratio()
        if ratio > score:
            best, score = key, ratio
    return best
