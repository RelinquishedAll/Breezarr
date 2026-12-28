"""Command line: check for movie files Radarr has renamed, without opening the page.

    python breezarr.py --check            list tracks that no longer match their movie file
    python breezarr.py --check --apply    also rename the ones that are certain

Settings come from the saved settings or RADARR_URL, RADARR_API_KEY and HTFC_DIR.
Suitable for a scheduled task, or for a Radarr custom script (see the README).
Tracks matched only by title and year are never renamed here; use the page for those.
"""
import os
import sys

from . import config, library, radarr, upgrades


def check(argv):
    """Returns the exit code: 0 fine, 1 a problem."""
    if os.environ.get("radarr_eventtype") == "Test":  # Radarr's "Test" button for custom scripts
        print("Breezarr: test OK")
        return 0
    saved = config.load()
    url = radarr.clean_url(saved.get("url") or os.environ.get("RADARR_URL"))
    home_text = saved.get("home") or os.environ.get("HTFC_DIR") or ""
    try:
        key = config.stored_key(url) if url else ""
        if not url or not key or not home_text:
            raise ValueError("Missing settings. Save them once in the page (tick Remember), "
                             "or set RADARR_URL, RADARR_API_KEY and HTFC_DIR.")
        home = library.find_home(home_text)
        if not (home / "windtracks").is_dir():
            raise ValueError("The windtracks folder does not exist yet.")
        movies = radarr.movies_with_files(url, key)
        warning = library.sync_index(home, library_movies=movies)
        found = upgrades.find(home, movies)
        parts = upgrades.split_parts(home)
    except (ValueError, OSError) as e:
        print(f"Breezarr: {e}", file=sys.stderr)
        return 1

    if warning:
        print(f"Breezarr: {warning}", file=sys.stderr)
    if parts:
        print(f"Breezarr: left alone, parts of a split movie ({len(parts)}): " + "; ".join(parts))
    if not found:
        print("Breezarr: every other track matches its movie file.")
        return 0
    sure = [f for f in found if not f["guess"] and not f["clash"]]
    for item in found:
        note = " (title and year only: confirm in the page)" if item["guess"] else \
               " (a track with that name already exists)" if item["clash"] else ""
        print(f"  {item['file']} -> {item['new']}{note}")
    if "--apply" in argv:
        for line in upgrades.apply(home, sure):
            print(line)
    else:
        print(f"Breezarr: {len(found)} track(s) need renaming. Run with --apply, or use the page.")
    return 0
