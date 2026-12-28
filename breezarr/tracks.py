"""Where the wind track list comes from, and how its titles are read."""
import csv
import re
import time
import unicodedata
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

from . import __version__, config

FINDER = "https://sreenathkc.github.io/avs-windtracks/"
PROGRAM_DIR = Path(__file__).resolve().parent.parent
AGENT = f"Breezarr/{__version__}"  # we identify ourselves honestly to every site

# HTFanControl's own list of tracks on Google Drive, one "title==link" per line.
APP_INDEX = "https://drive.google.com/uc?export=download&id=1spYA4n3g2QTh0hVLrRulLkL9J0wmRYKa"
DAY = 24 * 60 * 60

# Roman numerals and "Part Two" are turned into digits so both spellings match.
NUMBERS = {"ii": "2", "iii": "3", "iv": "4", "vi": "6", "vii": "7", "viii": "8", "ix": "9",
           "one": "1", "two": "2", "three": "3"}
EDITION = re.compile(r"\b(?:(extended|theatrical|directors|unrated|imax)(?:\s+(?:edition|cut))?"
                     r"|(international|signature)\s+(?:edition|cut)|(redux))\b")


def normalise(title):
    """Reduce a title to plain lowercase words, so punctuation never matters."""
    text = unicodedata.normalize("NFKD", title.replace("\u00b7", "-"))
    text = text.encode("ascii", "ignore").decode().lower()
    text = re.sub(r"^(.*), (the|a|an)\b", r"\2 \1", text.strip())  # "Game, The" -> "The Game"
    text = text.replace("&", " and ").replace("'", "")
    words = re.sub(r"[^a-z0-9]+", " ", text).split()
    words = [NUMBERS[w] if w in NUMBERS and i and (w not in ("one", "two", "three") or words[i - 1] == "part")
             else w for i, w in enumerate(words)]
    if len(words) > 1 and words[0] in ("the", "a", "an"):
        words = words[1:]
    return " ".join(words)


def edition_of(text):
    """The cut named in a normalised title. Theatrical counts as the normal cut."""
    found = EDITION.search(text)
    name = next((g for g in found.groups() if g), "") if found else ""
    return "" if name == "theatrical" else name


def parse_track(label, url="", file="", source=""):
    """Split a track title into the parts used for matching."""
    text = re.sub(r"\[[^\]]*\](\s*v\d+)?", " ", label, flags=re.I)  # author tags
    service = re.search(r"\s-\s(Disney\+|Amazon)\s*$", text)
    if service:
        text = text[:service.start()]
    years = list(re.finditer(r"\(((?:19|20)\d\d)\)", text))
    year = int(years[-1].group(1)) if years else None
    if years:
        text = text[:years[-1].start()] + text[years[-1].end():]
    key = normalise(text)
    edition = service.group(1).lower() if service else edition_of(key)
    key = " ".join(EDITION.sub(" ", key).split())
    part = re.match(r"(lord of the rings .*?)(?: part)? ([12])$", key)
    if part:
        key = part.group(1)
    return {"label": label, "url": url, "file": file, "source": source,
            "year": year, "key": key, "edition": edition, "split": bool(part)}


def part_number(stem):
    """1 or 2 when a filename is one half of a split Lord of the Rings track, else 0.

    Also reads names as saved from AVS, such as "..._Ring_1__2001_". Titles that merely
    contain "Part 1" (Deathly Hallows) are real films with their own file and are not split tracks.
    """
    key = re.sub(r" (?:19|20)\d\d$", "", normalise(re.sub(r"(?i)\.(?:txt|zip)$", "", stem)))
    key = " ".join(EDITION.sub(" ", key).split())
    found = re.match(r"lord of the rings .*?(?: part)? ([12])$", key)
    return int(found.group(1)) if found else 0


def is_split_name(stem):
    """True if the file name looks like one part of a split movie."""
    return part_number(stem) > 0


class _FinderPage(HTMLParser):
    """Collect the table rows of the Wind Track Finder page."""

    def __init__(self):
        """Start with no rows read yet."""
        super().__init__()
        self.rows, self.row, self.href = [], None, ""

    def handle_starttag(self, tag, attrs):
        """Note table rows, cells and links as they open."""
        attrs = dict(attrs)
        if tag == "tr" and "data-s" in attrs:
            self.row = {"cells": [], "links": {}}
            self.rows.append(self.row)
        elif self.row is None:
            return
        elif tag == "td":
            self.row["cells"].append("")
        elif tag == "a":
            self.href = attrs.get("href") or ""
        elif tag == "br" and self.row["cells"]:
            self.row["cells"][-1] += " "

    def handle_endtag(self, tag):
        """Close the cell or row that just ended."""
        if tag == "tr":
            self.row = None
        elif tag == "a":
            self.href = ""

    def handle_data(self, data):
        """Collect the text inside the current cell."""
        if self.row is None or not self.row["cells"]:
            return
        self.row["cells"][-1] += data
        if self.href:
            kind = "url" if data.strip() == "post" else "file"
            self.row["links"].setdefault(kind, self.href)  # the first file link is the newest


def parse_finder(html):
    """Read the Wind Track Finder page source into track entries."""
    page = _FinderPage()
    page.feed(html)
    result = []
    for row in page.rows:
        if not row["cells"]:
            continue
        who = row["cells"][3].split() if len(row["cells"]) > 3 else []
        source = who[-1] if len(who) > 1 else "in HTFanControl app"
        result.append(parse_track(row["cells"][0].strip(), row["links"].get("url", ""),
                                  row["links"].get("file", ""), source))
    return result


def parse_app_index(text):
    """Return (title, link) pairs. Anything else, such as an error page, is ignored."""
    pairs = (line.split("==", 1) for line in text.splitlines() if "==https://" in line)
    return [(title.strip(), link.strip()) for title, link in pairs if title.strip()]


def app_index():
    """Read the app's list, asking Google at most once a day to be considerate."""
    cache = config.data_dir() / "app-index.txt"
    fresh = cache.exists() and time.time() - cache.stat().st_mtime < DAY
    if not fresh:
        try:
            request = urllib.request.Request(APP_INDEX, headers={"User-Agent": AGENT})
            with urllib.request.urlopen(request, timeout=15) as response:
                text = response.read(5_000_000).decode("utf-8-sig", errors="replace")
            if parse_app_index(text):
                cache.write_text(text, encoding="utf-8")
        except OSError:
            pass  # fall back to the saved copy, if there is one
    return parse_app_index(cache.read_text(encoding="utf-8")) if cache.exists() else []


def add_app_tracks(found, pairs):
    """Give listed tracks their app link, and add titles the other list lacks."""
    by_label = {track["label"].casefold(): track for track in found}
    for title, link in pairs:
        track = by_label.get(title.casefold())
        if not track:
            track = by_label[title.casefold()] = parse_track(title, source="in HTFanControl app")
            found.append(track)
        track["app_file"] = link
    return found


def load_tracks():
    """Return (tracks, where they came from), including the HTFanControl app's list."""
    found, origin = load_main_list()
    if origin != "tracks.csv":  # your own CSV is used exactly as written
        pairs = app_index()
        if pairs:
            add_app_tracks(found, pairs)
            origin += " and the HTFanControl app list"
    return found, origin


def load_main_list():
    """Return (tracks, where they came from). Your own files win over the website."""
    own_csv, own_html = PROGRAM_DIR / "tracks.csv", PROGRAM_DIR / "tracks.html"
    if own_csv.exists():
        with own_csv.open(newline="", encoding="utf-8-sig") as f:
            return [parse_track(r["title"], r.get("url") or "") for r in csv.DictReader(f)], "tracks.csv"
    if own_html.exists():
        found = parse_finder(own_html.read_text(encoding="utf-8-sig", errors="replace"))
        if not found:
            raise ValueError("No tracks in tracks.html. Save the page source, not the visible text.")
        return found, "tracks.html"

    cache = config.data_dir() / "finder-cache.html"
    try:
        request = urllib.request.Request(FINDER, headers={"User-Agent": AGENT})
        with urllib.request.urlopen(request, timeout=15) as response:
            html = response.read().decode("utf-8", errors="replace")
        found = parse_finder(html)
        if found:
            cache.write_text(html, encoding="utf-8")
            return found, "the live Wind Track Finder"
    except OSError:
        pass
    if cache.exists():
        return parse_finder(cache.read_text(encoding="utf-8")), "the last saved copy (website unreachable)"
    raise ValueError("Could not load the track list. Check your internet connection.")
