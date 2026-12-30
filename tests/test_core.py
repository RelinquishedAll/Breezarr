import base64
import http.server
import json
import os
import sys
import io
import threading
import tempfile
import zipfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["BREEZARR_DATA"] = tempfile.mkdtemp()  # never touch real settings

from breezarr import config, downloads, kodi, library, matching, server, tracks, upgrades  # noqa: E402

TRACK = b"00:00:01.000,ECO\n"


def movie(title, year, file=None):
    return {"title": title, "year": year, "movieFile": {"relativePath": file or f"{title} ({year}).mkv"}}


class Matching(unittest.TestCase):
    def status(self, m, label):
        return matching.compare(m, tracks.parse_track(label))[0]

    def test_statuses(self):
        self.assertEqual(self.status(movie("The Game", 1997), "Game, The (1997)"), "found")
        self.assertEqual(self.status(movie("Ex Machina", 2014), "Ex Machina (2015)"), "close")
        self.assertIsNone(self.status(movie("Cars 2", 2011), "Cars 3 (2017)"))

    def test_guess_from_shortened_name(self):
        films = {"0": {"title": "Master and Commander: The Far Side of the World", "year": 2003}}
        self.assertEqual(matching.guess_movie("MASTER AND COMMANDER.txt", films), "0")


class AppList(unittest.TestCase):
    def test_merge(self):
        pairs = tracks.parse_app_index("Alien (1979)==https://x/1\nJaws (1975)==https://x/2\n<html>\n")
        found = tracks.add_app_tracks([tracks.parse_track("Alien (1979)")], pairs)
        self.assertEqual([(t["label"], t["app_file"]) for t in found],
                         [("Alien (1979)", "https://x/1"), ("Jaws (1975)", "https://x/2")])


class Library(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        library.create_folders(self.home)

    def test_index_follows_folder(self):
        old = self.home / "windtracks" / "Alien.1979.1080p.txt"
        old.write_bytes(TRACK)
        library.sync_index(self.home)
        rows = library.read_index(self.home / "windtracks")
        self.assertEqual((rows[0]["title"], rows[0]["year"]), ("Alien", "1979"))
        old.unlink()
        library.sync_index(self.home)
        self.assertEqual(library.read_index(self.home / "windtracks"), [])

    def test_lite_import_drops_fingerprints(self):
        import io
        import zipfile
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as z:
            z.writestr("commands.txt", TRACK)
            z.writestr("full.fingerprints", b"x" * 5000)
        zipped = buffer.getvalue()
        self.assertEqual(library.inspect(zipped), (".zip", zipped))      # normal import keeps everything
        self.assertEqual(library.inspect(zipped, lite=True), (".txt", TRACK))

    def test_import_renames_and_never_overwrites(self):
        for expected_error in (False, True):
            (self.home / "Import" / "a.txt").write_bytes(TRACK)
            if expected_error:
                with self.assertRaises(ValueError):
                    library.import_file(self.home, "a.txt", {"video": "Film"}, True, False)
            else:
                self.assertEqual(library.import_file(self.home, "a.txt", {"video": "Film"}, True, False), ("Film.txt", ""))
        self.assertTrue((self.home / "Import" / "a.txt").exists())


class ImportRules(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        library.create_folders(self.home)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as z:
            z.writestr("commands.txt", TRACK)
            z.writestr("full.fingerprints", b"x" * 100)
        self.zipped = buffer.getvalue()

    def put(self, folder, name, data):
        (self.home / folder / name).write_bytes(data)

    def present(self):
        return sorted(f.name for f in (self.home / "windtracks").iterdir())

    def run_import(self, name, replace=False, lite=False):
        return library.import_file(self.home, name, {"video": "Film"}, True, replace, lite)

    def test_a_zip_takes_the_place_of_a_txt(self):
        self.put("windtracks", "Film.txt", TRACK)
        self.put("Import", "x.zip", self.zipped)
        saved, note = self.run_import("x.zip")
        self.assertEqual((saved, self.present()), ("Film.zip", ["Film.zip"]))
        self.assertIn("Film.txt", note)

    def test_lite_zip_is_skipped_when_the_txt_exists(self):
        self.put("windtracks", "Film.txt", b"keep me " + TRACK)
        self.put("Import", "x.zip", self.zipped)
        with self.assertRaisesRegex(ValueError, "Lite import would add nothing"):
            self.run_import("x.zip", lite=True)
        self.assertEqual((self.home / "windtracks" / "Film.txt").read_bytes()[:7], b"keep me")
        self.assertTrue((self.home / "Import" / "x.zip").exists())
        self.assertEqual(self.run_import("x.zip", lite=True, replace=True)[0], "Film.txt")   # Replace still overrides

    def test_a_txt_never_replaces_a_zip_unless_asked(self):
        self.put("windtracks", "Film.zip", self.zipped)
        self.put("Import", "y.txt", TRACK)
        with self.assertRaisesRegex(ValueError, "has fingerprints"):
            self.run_import("y.txt")
        self.assertEqual(self.present(), ["Film.zip"])
        self.assertEqual(self.run_import("y.txt", replace=True)[0], "Film.txt")
        self.assertEqual(self.present(), ["Film.txt"])

    def test_zip_over_zip_needs_replace(self):
        self.put("windtracks", "Film.zip", self.zipped)
        self.put("Import", "x.zip", self.zipped)
        with self.assertRaises(ValueError):
            self.run_import("x.zip")
        self.assertEqual(self.run_import("x.zip", replace=True)[0], "Film.zip")


def library_movie(ident, title, year, file):
    return {"id": ident, "title": title, "year": year, "movieFile": {"relativePath": file}}


class Upgrades(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        (self.home / "HTFanControl.exe").write_bytes(b"")
        library.create_folders(self.home)
        self.folder = self.home / "windtracks"

    def names(self):
        return sorted(f.name for f in library.track_files(self.folder))

    def test_follows_an_upgrade_by_movie_id(self):
        (self.folder / "Alien (1979) 1080p.txt").write_bytes(TRACK)
        hd = [library_movie(7, "Alien", 1979, "Alien (1979) 1080p.mkv")]
        library.sync_index(self.home, library_movies=hd)  # exact name: tied to movie 7
        self.assertEqual(library.read_index(self.folder)[0]["radarr_id"], "7")
        self.assertEqual(upgrades.find(self.home, hd), [])

        uhd = [library_movie(7, "Alien", 1979, "Alien (1979) 2160p.mkv")]
        found = upgrades.find(self.home, uhd)
        self.assertEqual([(f["file"], f["new"], f["guess"], f["clash"]) for f in found],
                         [("Alien (1979) 1080p.txt", "Alien (1979) 2160p.txt", False, False)])
        upgrades.apply(self.home, found)
        self.assertEqual(self.names(), ["Alien (1979) 2160p.txt"])
        row = library.read_index(self.folder)[0]
        self.assertEqual((row["file"], row["radarr_id"]), ("Alien (1979) 2160p.txt", "7"))

    def test_hand_added_track_is_only_a_guess(self):
        (self.folder / "Alien.1979.txt").write_bytes(TRACK)
        library.sync_index(self.home)
        found = upgrades.find(self.home, [library_movie(7, "Alien", 1979, "Alien (1979) 2160p.mkv")])
        self.assertTrue(found[0]["guess"])
        # two movies with the same title and year: too uncertain to guess
        twin = [library_movie(7, "Alien", 1979, "a.mkv"), library_movie(8, "Alien", 1979, "b.mkv")]
        self.assertEqual(upgrades.find(self.home, twin), [])

    def test_never_replaces_another_track(self):
        (self.folder / "Old.txt").write_bytes(TRACK)
        (self.folder / "Alien (1979) 2160p.txt").write_bytes(b"00:00:09.000,KEEP\n")
        library.sync_index(self.home, [{"title": "Alien", "year": "1979", "file": "Old.txt", "radarr_id": "7"}])
        found = upgrades.find(self.home, [library_movie(7, "Alien", 1979, "Alien (1979) 2160p.mkv")])
        self.assertTrue(found[0]["clash"])
        self.assertEqual(upgrades.apply(self.home, [dict(found[0], clash=False)])[0][:7], "SKIPPED")
        self.assertIn(b"KEEP", (self.folder / "Alien (1979) 2160p.txt").read_bytes())

    def test_split_parts_are_never_renamed_to_the_movie_file(self):
        part1 = "The Lord of the Rings - The Fellowship of the Ring 1 (2001).txt"
        part2 = "The Lord of the Rings - The Fellowship of the Ring 2  (2001).txt"
        for name in (part1, part2):
            (self.folder / name).write_bytes(TRACK)
        # imported with plain Import under the movie: tied to it by id, but flagged as a part
        movie_row = {"title": "The Lord of the Rings: The Fellowship of the Ring", "year": "2001", "radarr_id": "5"}
        library.sync_index(self.home, [dict(movie_row, file=part1, split="yes"), dict(movie_row, file=part2)])
        films = [library_movie(5, "The Lord of the Rings: The Fellowship of the Ring", 2001, "LOTR Fellowship (2001).mkv")]
        self.assertEqual(upgrades.find(self.home, films), [])
        self.assertEqual(sorted(upgrades.split_parts(self.home)), sorted([part1, part2]))
        self.assertEqual(tracks.part_number("The_Lord_of_the_Rings_-_The_Fellowship_of_the_Ring_2__2001_.txt"), 2)
        self.assertEqual(tracks.part_number("Lord of the Rings - The Return Of The King Part 1 Extended Edition (2003)"), 1)
        # real two-film titles are not split tracks
        self.assertEqual(tracks.part_number("Harry Potter and the Deathly Hallows - Part 1 (2010)"), 0)
        self.assertEqual(tracks.part_number("Alien (1979)"), 0)
        with self.assertRaises(ValueError):  # Import & Rename refuses a part too
            (self.home / "Import" / "p.txt").write_bytes(TRACK)
            library.import_file(self.home, "p.txt", {"video": "Film", "split": True}, True, False)

    def test_old_index_without_radarr_id_still_reads(self):
        (self.folder / "A (2000).txt").write_bytes(TRACK)
        (self.folder / library.INDEX).write_text("title,year,file,source,imported\nA,2000,A (2000).txt,x,\n", encoding="utf-8")
        self.assertEqual(library.read_index(self.folder)[0]["radarr_id"], "")
        library.sync_index(self.home)
        self.assertIn("radarr_id", (self.folder / library.INDEX).read_text(encoding="utf-8-sig").splitlines()[0])


class AppFilesAndCollecting(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        (self.home / "HTFanControl.exe").write_bytes(b"")
        library.create_folders(self.home)
        server.movies.clear()
        server.movies["0"] = {"title": "Alien", "year": 1979, "video": "Alien (1979)", "radarr_id": 1, "tracks": [
            dict(tracks.parse_track("Alien (1979)", file="https://www.avsforum.com/attachments/1/", source="a"),
                 app_file="https://drive.google.com/uc?export=download&id=X")]}
        self.asked = []
        self.real_fetch, self.real_pick = downloads.fetch, server.pick_files
        downloads.fetch = lambda url, kind="file": (self.asked.append((kind, url)), ("Alien.zip", b"PK\x03\x04"))[1]

    def tearDown(self):
        downloads.fetch, server.pick_files = self.real_fetch, self.real_pick

    def test_redirects_only_stay_on_the_allowed_site(self):
        handler = downloads._SameSiteOnly()
        handler.kind = "app"
        with self.assertRaises(downloads.Blocked):
            handler.redirect_request(None, None, 302, "Found", {}, "https://example.com/x")

    def test_each_kind_of_link_only_goes_to_its_own_site(self):
        drive = "https://drive.google.com/uc?export=download&id=X"
        self.assertTrue(downloads.allowed(drive, "app"))
        self.assertFalse(downloads.allowed(drive, "file"))
        self.assertFalse(downloads.allowed("https://www.avsforum.com/attachments/1/", "app"))
        for bad in ("http://drive.google.com/x", "https://drive.google.com.evil.com/x", "https://evildrive.google.com/x"):
            self.assertFalse(downloads.allowed(bad, "app"), bad)
        with self.assertRaises(ValueError):                 # the real fetch refuses a wrong host before any request
            self.real_fetch("https://example.com/x", "app")

    def test_prefer_fingerprint_downloads_the_app_file(self):
        params = {"home": str(self.home), "id": "0", "track": 0}
        self.assertTrue(server.download(dict(params, app=True))["ok"])
        self.assertEqual(self.asked, [("app", "https://drive.google.com/uc?export=download&id=X")])
        self.assertTrue(server.download(params)["ok"])
        self.assertEqual(self.asked[1][0], "file")
        server.movies["0"]["tracks"][0]["app_file"] = ""
        reply = server.download(dict(params, app=True))      # no app file: nothing is fetched
        self.assertFalse(reply["ok"])
        self.assertEqual(len(self.asked), 2)

    def test_a_refusal_reports_the_reason_and_stops(self):
        def refuse(url, kind="file"):
            raise downloads.Blocked("nope")
        downloads.fetch = refuse
        reply = server.download({"home": str(self.home), "id": "0", "track": 0})
        self.assertEqual((reply["ok"], reply["stop"], reply["reason"], reply["kind"]), (False, True, "nope", "file"))

    def test_collect_moves_only_wind_tracks_and_never_overwrites(self):
        source = Path(tempfile.mkdtemp())
        (source / "a.txt").write_text("00:00:01.000,LOW\n")
        (source / "b.zip").write_bytes(b"PK\x03\x04")
        (source / "c.docx").write_text("x")
        (self.home / "Import" / "a.txt").write_text("already here")
        server.pick_files = lambda start: [str(source / n) for n in ("a.txt", "b.zip", "c.docx", "missing.txt")]
        reply = server.collect({"home": str(self.home)})
        self.assertEqual(reply["moved"], 2)
        self.assertEqual(sorted(f.name for f in (self.home / "Import").iterdir()), ["a (2).txt", "a.txt", "b.zip"])
        self.assertEqual((self.home / "Import" / "a.txt").read_text(), "already here")
        self.assertEqual(sorted(f.name for f in source.iterdir()), ["c.docx"])

    def test_marks_show_what_differs_from_the_movie(self):
        movie = "The Lord of the Rings: The Fellowship of the Ring 2001 Fellowship (2001) Extended 2160p"
        text = lambda label, ref: [label[a:b] for a, b in matching.marks(label, ref)]
        self.assertEqual(text("The Lord of the Rings - The Fellowship of the Ring 1 (2001)", movie), ["1"])
        self.assertEqual(text("Lord of the Rings - The Fellowship of the Ring Extended Edition (2001)", movie), [])
        self.assertEqual(text("Lord of the Rings - The Fellowship of the Ring (2000)", movie), ["2000"])
        self.assertEqual(text("Gladiator II (2024)", "Gladiator 2 2024"), [])           # II is 2
        self.assertEqual(text("Amélie (2001)", "Amelie 2001"), [])
        self.assertEqual(text("Alien Extended Edition (1979)", "Alien 1979 Alien (1979) Bluray-1080p"), ["Extended"])


class HandRenamedTracks(unittest.TestCase):
    """A track renamed by hand must still be followed when its movie is upgraded."""

    def test_title_with_a_number_is_not_read_as_a_year(self):
        name = "Blade Runner 2049 (2017) {imdb-tt1856101} [Bluray-720p][PQ][x265]-GRP"
        self.assertEqual(library.title_from_filename(name), ("Blade Runner 2049", "2017"))
        self.assertEqual(library.title_from_filename("Blade.Runner.2049.2017.1080p"), ("Blade Runner 2049", "2017"))
        self.assertEqual(library.title_from_filename("Heat 1995 1080p"), ("Heat", "1995"))
        self.assertEqual(library.title_from_filename("2012"), ("2012", ""))

    def test_renamed_track_is_found_through_its_id_tag(self):
        home = Path(tempfile.mkdtemp())
        library.create_folders(home)
        radarr_name = "Blade Runner 2049 (2017) {imdb-tt1856101} [Bluray-2160p][PQ][TrueHD Atmos 7.1][x265]-GRP"
        movie = {"id": 7, "title": "Blade Runner 2049", "year": 2017, "imdbId": "tt1856101", "tmdbId": 335984,
                 "hasFile": True, "movieFile": {"relativePath": radarr_name + ".mkv"}}
        old_name = radarr_name.replace("2160p", "720p").replace("TrueHD Atmos 7.1", "wablief")
        (home / "windtracks" / (old_name + ".txt")).write_text("00:00:01.000,LOW\n")
        self.assertEqual(library.sync_index(home), "")          # as when the index first sees a hand-renamed file
        found = upgrades.find(home, [movie])
        self.assertEqual([(f["file"], f["new"], f["guess"]) for f in found],
                         [(old_name + ".txt", radarr_name + ".txt", False)])
        self.assertEqual(library.sync_index(home, library_movies=[movie]), "")
        self.assertEqual(library.read_index(home / "windtracks")[0]["radarr_id"], "7")

    def test_tracks_that_belong_to_no_movie_are_reported(self):
        home = Path(tempfile.mkdtemp())
        library.create_folders(home)
        movie = lambda i, name: {"id": i, "title": name.split(" (")[0], "year": int(name.split("(")[1][:4]), "hasFile": True, "videoName": name}
        movies = [movie(1, "Alien (1979) 2160p"), movie(2, "Heat (1995) 2160p"), movie(3, "Jaws (1975) 2160p")]
        for name in ("Alien (1979) 2160p.txt", "Heat (1995) 2160p.zip", "Fargo (1996) HMAX.zip", "Fargo (1996) Remux.txt",
                     "Jaws (1975) 720p.txt"):
            (home / "windtracks" / name).write_bytes(TRACK)
        library.sync_index(home, library_movies=movies)
        found = upgrades.find(home, movies)
        self.assertEqual([f["file"] for f in found], ["Jaws (1975) 720p.txt"])      # will be renamed: not an orphan
        self.assertEqual(upgrades.without_movie(home, movies, found), ["Fargo (1996) HMAX.zip", "Fargo (1996) Remux.txt"])

    def test_two_movies_never_share_a_guess(self):
        home = Path(tempfile.mkdtemp())
        library.create_folders(home)
        movies = [{"id": i, "title": "Blade Runner 2049", "year": 2017, "hasFile": True,
                   "movieFile": {"relativePath": f"Blade Runner 2049 (2017) v{i}.mkv"}} for i in (1, 2)]
        (home / "windtracks" / "Blade Runner 2049 (2017) old.txt").write_text("x")
        library.sync_index(home)
        self.assertEqual(upgrades.find(home, movies), [])        # ambiguous: left alone


class RemoveLeftovers(unittest.TestCase):
    def test_only_a_leftover_with_an_existing_twin_can_be_removed(self):
        home = Path(tempfile.mkdtemp())
        (home / "HTFanControl.exe").write_bytes(b"")
        library.create_folders(home)
        folder = home / "windtracks"
        for name in ("Alien 1080p.txt", "Alien 2160p.txt", "Jaws 1080p.txt", "Heat 1080p.txt"):
            (folder / name).write_bytes(TRACK)
        server.renames.clear()
        server.renames.update({
            "0": {"file": "Alien 1080p.txt", "new": "Alien 2160p.txt", "clash": True},    # twin exists: leftover
            "1": {"file": "Jaws 1080p.txt", "new": "Jaws 2160p.txt", "clash": False},     # would just be renamed
            "2": {"file": "Heat 1080p.txt", "new": "Heat 2160p.txt", "clash": True}})     # clash with another rename, no twin yet
        reply = server.upgrades_remove({"home": str(home), "ids": ["0", "1", "2"]})
        self.assertEqual(sorted(f.name for f in folder.iterdir() if f.suffix == ".txt"),
                         ["Alien 2160p.txt", "Heat 1080p.txt", "Jaws 1080p.txt"])
        self.assertEqual(sum(m.startswith("Removed") for m in reply["messages"]), 1)
        self.assertEqual(sum(m.startswith("SKIPPED") for m in reply["messages"]), 2)


class KodiLibrary(unittest.TestCase):
    """Reading the movie library from Kodi's JSON-RPC interface."""
    ENTRIES = [
        {"title": "A Clockwork Orange", "originaltitle": "A Clockwork Orange", "year": 1972, "imdbnumber": "185",
         "file": "U:\\htpc\\movies\\A Clockwork Orange (1971)\\A Clockwork Orange (1971) {imdb-tt0066921} [Remux-2160p]-3L.mkv"},
        {"title": "A Good Person", "originaltitle": "A Good Person", "year": 2023, "imdbnumber": "800787",
         "file": "U:\\htpc\\movies\\A Good Person (2023)\\A.Good.Person.2023.1080p.BluRay.REMUX.AVC-TRiToN.mkv"},
        {"title": "Amélie", "originaltitle": "Le Fabuleux Destin d'Amélie Poulain", "year": 0, "imdbnumber": "tt0211915",
         "file": "smb://nas/movies/Amelie (2001)/Amelie (2001).mkv"},
        {"title": "Two Parter", "year": 1999, "file": "stack://a/cd1.avi , a/cd2.avi", "imdbnumber": ""},
        {"title": "From A Plugin", "year": 2000, "file": "plugin://plugin.video.x/?id=1", "imdbnumber": ""},
        {"title": "Disc Movie", "year": 2010, "file": "bluray://udf%253a%252f%252fnas%252fdisc%252fDisc%2520Movie%2520(2010).iso/", "imdbnumber": ""},
    ]

    def setUp(self):
        import json as _json
        outer = self
        outer.requests, outer.password_ok = [], True

        class Fake(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = _json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append((body, self.headers.get("Authorization")))
                if not outer.password_ok:
                    self.send_response(401); self.end_headers(); return
                if self.path != "/jsonrpc":
                    self.send_response(404); self.end_headers(); return
                if body["method"] == "JSONRPC.Ping":
                    result = "pong"
                    data = _json.dumps({"jsonrpc": "2.0", "id": 1, "result": result}).encode()
                    self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
                    return
                limits = body["params"]["limits"]
                result = {"movies": outer.ENTRIES[limits["start"]:limits["end"]],
                          "limits": {"start": limits["start"], "end": limits["end"], "total": len(outer.ENTRIES)}}
                data = _json.dumps({"jsonrpc": "2.0", "id": 1, "result": result}).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        self.real_page = kodi.PAGE
        kodi.PAGE = 2                                   # force several requests

    def tearDown(self):
        kodi.PAGE = self.real_page
        self.httpd.shutdown()
        self.httpd.server_close()          # release the socket too, or Python warns about it at the end of the run

    def test_file_names_are_the_ones_htfancontrol_looks_for(self):
        self.assertEqual(kodi.track_name("U:\\htpc\\Movie (2001)\\Movie (2001) [x].mkv"), "Movie (2001) [x]")
        self.assertEqual(kodi.track_name("smb://nas/m/Alien (1979).mkv"), "Alien (1979)")
        self.assertEqual(kodi.track_name("A.Good.Person.2023.1080p.mkv"), "A.Good.Person.2023.1080p")
        self.assertEqual(kodi.track_name("bluray://udf%253a%252f%252fnas%252fDisc%2520One%2520(2010).iso/"), "Disc One (2010)")
        for none in ("stack://a.avi , b.avi", "plugin://x/?id=1", "bluray://nas/folder/BDMV/", "", None):
            self.assertIsNone(kodi.track_name(none), none)

    def test_movies_come_back_in_the_shape_the_rest_of_the_program_uses(self):
        movies, notes = kodi.movies_with_files(self.url)
        self.assertEqual([m["title"] for m in movies], ["A Clockwork Orange", "A Good Person", "Amélie", "Disc Movie"])
        orange = movies[0]
        self.assertEqual((orange["year"], orange["tmdbId"], orange["id"]), (1971, 185, "kodi:185"))   # year from the file name
        self.assertEqual(matching.video_name(orange), "A Clockwork Orange (1971) {imdb-tt0066921} [Remux-2160p]-3L")
        self.assertEqual(movies[1]["year"], 2023)                                                       # Kodi's year when the name has none
        amelie = movies[2]
        self.assertEqual((amelie["year"], amelie["imdbId"], amelie["originalTitle"]), (2001, "tt0211915", "Le Fabuleux Destin d'Amélie Poulain"))
        self.assertIsNone(movies[3]["id"])                                                              # no stable id: never tied by id
        self.assertIn("2 Kodi movies left out", notes[0])
        self.assertEqual(len(self.requests), 3)                                                          # paged: 2 + 2 + 2

    def test_login_is_sent_only_when_given_and_errors_are_readable(self):
        kodi.movies_with_files(self.url)
        self.assertIsNone(self.requests[0][1])
        kodi.movies_with_files(self.url, "kodi", "secret")
        self.assertEqual(self.requests[-1][1], "Basic " + base64.b64encode(b"kodi:secret").decode())
        self.password_ok = False
        with self.assertRaisesRegex(ValueError, "rejected the username or password"):
            kodi.movies_with_files(self.url, "kodi", "wrong")
        with self.assertRaisesRegex(ValueError, "Could not reach Kodi"):
            kodi.movies_with_files("http://127.0.0.1:1")

    def test_saved_kodi_password_is_tied_to_its_address_and_user(self):
        os.environ["BREEZARR_DATA"] = tempfile.mkdtemp()
        config.save("http://radarr:7878", "C:\\HTFC", "radarr-key")
        config.save("http://kodi:8080", "C:\\HTFC", "kodi-pass", "kodi", "kodi")
        self.assertEqual(config.stored_kodi_key("http://kodi:8080", "kodi"), "kodi-pass")
        self.assertEqual(config.stored_kodi_key("http://elsewhere:8080", "kodi"), "")
        self.assertEqual(config.stored_kodi_key("http://kodi:8080", "someone"), "")
        self.assertEqual(config.stored_key("http://radarr:7878"), "radarr-key")      # saving Kodi kept Radarr's key
        shown = config.public_settings()
        self.assertEqual((shown["source"], shown["kodi_user"], shown["kodi_has_key"], shown["has_key"]), ("kodi", "kodi", True, True))
        self.assertNotIn("kodi-pass", json.dumps(shown))

    def test_search_runs_on_kodi_movies(self):
        track_list = [tracks.parse_track("A Clockwork Orange (1971)", "https://avs/1", "https://www.avsforum.com/attachments/1/", "a"),
                      tracks.parse_track("Amelie (2001)", "https://avs/2", "https://www.avsforum.com/attachments/2/", "b")]
        real = tracks.load_tracks
        tracks.load_tracks = lambda: (track_list, "test")
        try:
            reply = server.search({"source": "kodi", "url": self.url, "home": ""})
        finally:
            tracks.load_tracks = real
        rows = {r["title"]: r for r in reply["rows"]}
        self.assertEqual(rows["A Clockwork Orange (1971)"]["status"], "found")         # Kodi said 1972; the file name wins
        self.assertEqual(rows["Amélie (2001)"]["status"], "found")
        self.assertEqual(rows["A Good Person (2023)"]["status"], "none")
        self.assertEqual(rows["A Clockwork Orange (1971)"]["link"], "")
        self.assertIn("left out", reply["notice"])

    def test_entries_whose_file_is_gone_are_left_out_only_when_the_files_can_be_seen(self):
        folder = Path(tempfile.mkdtemp())
        for name in ("Fargo PTV.mkv", "Heat.mkv", "Alien.mkv", "Jaws.mkv"):
            (folder / name).write_bytes(b"x")
        entry = lambda name, title: {"title": title, "year": 1996, "file": str(folder / name), "imdbnumber": ""}
        entries = [entry("Fargo PTV.mkv", "Fargo"), entry("Fargo Remux.mkv", "Fargo"), entry("Fargo HMAX.mkv", "Fargo"),
                   entry("Heat.mkv", "Heat"), entry("Alien.mkv", "Alien"), entry("Jaws.mkv", "Jaws"), {"title": "Net", "year": 2000, "file": "smb://nas/Net (2000).mkv", "imdbnumber": ""}]
        kept, dropped = kodi.drop_missing_files(entries)
        self.assertEqual((dropped, [e["title"] for e in kept]), (2, ["Fargo", "Heat", "Alien", "Jaws", "Net"]))   # network paths are never judged
        # Nothing on disk is visible from here (Kodi on another device): keep everything.
        far = [dict(e, file="U:\\nowhere\\" + e["title"] + ".mkv") for e in entries[:6]]
        self.assertEqual(kodi.drop_missing_files(far), (far, 0))
        # Only half of them visible is not enough to trust the check either.
        half = entries[:2]
        self.assertEqual(kodi.drop_missing_files(half), (half, 0))

    def test_copies_of_one_movie_can_be_told_apart(self):
        server.movies.clear()
        server.movies.update({"0": {"title": "Fargo", "year": 1996, "video": "Fargo PTV"},
                              "1": {"title": "Fargo", "year": 1996, "video": "Fargo Remux"},
                              "2": {"title": "Heat", "year": 1995, "video": "Heat 1080p"}})
        labels = [m["title"] for m in server.pending({"home": str(self._home())})["movies"]]
        self.assertEqual(labels, ["Fargo (1996) - Fargo PTV", "Fargo (1996) - Fargo Remux", "Heat (1995)"])

    def _home(self):
        home = Path(tempfile.mkdtemp())
        (home / "HTFanControl.exe").write_bytes(b"")
        library.create_folders(home)
        return home

    def test_connection_test_says_why_it_failed(self):
        self.assertEqual(server.test_connection({"source": "kodi", "url": self.url}), {"ok": True})
        self.password_ok = False
        with self.assertRaisesRegex(ValueError, "rejected the username or password"):
            server.test_connection({"source": "kodi", "url": self.url, "user": "kodi", "key": "wrong"})
        with self.assertRaisesRegex(ValueError, "Enter your Radarr address and API key"):
            server.test_connection({"source": "radarr", "url": self.url})
        with self.assertRaisesRegex(ValueError, "Could not reach Radarr"):
            server.test_connection({"source": "radarr", "url": "http://127.0.0.1:1", "key": "k"})

    def test_upgrade_check_copes_with_movies_that_have_no_id(self):
        home = Path(tempfile.mkdtemp())
        library.create_folders(home)
        (home / "windtracks" / "Disc Movie (2010) 720p.txt").write_bytes(TRACK)
        library.sync_index(home)
        movie = {"title": "Disc Movie", "year": 2010, "id": None, "hasFile": True, "videoName": "Disc Movie (2010) 2160p"}
        found = upgrades.find(home, [movie])
        self.assertEqual([(f["new"], f["radarr_id"], f["guess"]) for f in found], [("Disc Movie (2010) 2160p.txt", "", True)])


class KodiTags(unittest.TestCase):
    """Tagging Kodi movies that have a wind track. The fake Kodi replaces the whole tag list, like the real one does."""

    def setUp(self):
        import json as _json
        outer = self
        outer.library = [
            {"movieid": 1, "title": "Alien", "year": 1979, "file": "smb://nas/m/Alien (1979) 2160p.mkv", "tag": []},
            {"movieid": 2, "title": "Heat", "year": 1995, "file": "smb://nas/m/Heat (1995) 1080p.mkv", "tag": ["Favourites", "Wind track"]},
            {"movieid": 3, "title": "Jaws", "year": 1975, "file": "smb://nas/m/Jaws (1975).mkv", "tag": ["Classic"]},
            {"movieid": 4, "title": "Fargo", "year": 1996, "file": "smb://nas/m/Fargo (1996).mkv", "tag": ["wind track"]},
            {"movieid": 5, "title": "Stacked", "year": 2000, "file": "stack://a.avi , b.avi", "tag": []}]
        outer.writes, outer.refuse = [], False

        class Fake(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = _json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if body["method"] == "VideoLibrary.SetMovieDetails":
                    if outer.refuse:
                        reply = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32100, "message": "Permission denied"}}
                    else:
                        outer.writes.append(body["params"])
                        next(m for m in outer.library if m["movieid"] == body["params"]["movieid"])["tag"] = body["params"]["tag"]
                        reply = {"jsonrpc": "2.0", "id": 1, "result": "OK"}
                else:
                    limits = body["params"]["limits"]
                    reply = {"jsonrpc": "2.0", "id": 1, "result": {"movies": [dict(m) for m in outer.library[limits["start"]:limits["end"]]],
                             "limits": {"total": len(outer.library)}}}
                data = _json.dumps(reply).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        self.home = Path(tempfile.mkdtemp())
        (self.home / "HTFanControl.exe").write_bytes(b"")
        library.create_folders(self.home)
        for name in ("Alien (1979) 2160p.txt", "Jaws (1975).zip", "Heat (1995) 720p.txt", "Stacked.txt"):   # Heat's track has the old name
            (self.home / "windtracks" / name).write_bytes(TRACK)
        self.params = {"source": "kodi", "url": self.url, "home": str(self.home), "tag": "Wind track"}

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def tags(self):
        return {m["title"]: m["tag"] for m in self.library}

    def test_preview_changes_nothing(self):
        plan = server.kodi_tags(self.params)
        self.assertEqual((plan["add"], plan["remove"], plan["unchanged"]), (2, 2, 0))
        self.assertEqual(self.writes, [])

    def test_apply_adds_and_removes_only_this_tag(self):
        result = server.kodi_tags(dict(self.params, apply=True))
        self.assertEqual((result["failed"], result["remaining"]), ([], 0))
        self.assertEqual(self.tags(), {"Alien": ["Wind track"], "Heat": ["Favourites"], "Jaws": ["Classic", "Wind track"],
                                       "Fargo": [], "Stacked": []})
        self.assertEqual(len(self.writes), 4)
        again = server.kodi_tags(self.params)                              # nothing left to do
        self.assertEqual((again["add"], again["remove"], again["unchanged"]), (0, 0, 2))
        self.assertEqual(len(self.writes), 4)

    def test_it_stops_when_kodi_refuses(self):
        self.refuse = True
        result = server.kodi_tags(dict(self.params, apply=True))
        self.assertEqual(len(result["failed"]), 3)
        self.assertIn("Permission denied", result["failed"][0])
        self.assertEqual(self.writes, [])

    def test_only_with_kodi_and_a_sensible_tag_name(self):
        with self.assertRaisesRegex(ValueError, "needs Kodi"):
            server.kodi_tags(dict(self.params, source="radarr", key="k"))
        for bad in ("", "  ", "x" * 65, "a\nb"):
            with self.assertRaisesRegex(ValueError, "tag name"):
                server.kodi_tags(dict(self.params, tag=bad))


class RemoveOrphans(unittest.TestCase):
    def test_only_listed_tracks_in_windtracks_are_deleted(self):
        home = Path(tempfile.mkdtemp())
        (home / "HTFanControl.exe").write_bytes(b"")
        library.create_folders(home)
        for name in ("Old (1990).txt", "Gone (1991).zip", "Keep (1992).txt"):
            (home / "windtracks" / name).write_bytes(TRACK)
        (home / "secret.txt").write_text("not a track")
        server.orphans.clear()
        server.orphans.update({"0": "Old (1990).txt", "1": "Gone (1991).zip", "2": "../secret.txt"})
        reply = server.orphans_remove({"home": str(home), "ids": ["0", "2", "9"]})     # 1 not ticked, 2 is a path, 9 unknown
        self.assertEqual(reply["messages"], ["Deleted: Old (1990).txt"])
        self.assertEqual(sorted(f.name for f in (home / "windtracks").iterdir() if f.suffix in (".txt", ".zip")),
                         ["Gone (1991).zip", "Keep (1992).txt"])
        self.assertTrue((home / "secret.txt").exists())
        with self.assertRaisesRegex(ValueError, "Nothing to delete"):
            server.orphans_remove({"home": str(home), "ids": ["0"]})


class Security(unittest.TestCase):
    def test_key_is_tied_to_its_address(self):
        config.save("http://radarr:7878", "", "secret")
        self.assertEqual(config.stored_key("http://radarr:7878"), "secret")
        self.assertEqual(config.stored_key("http://elsewhere:7878"), "")
        self.assertNotIn("secret", str(config.public_settings()))

    def test_only_avs_links(self):
        self.assertFalse(downloads.allowed("https://avsforum.com.evil.com/x"))
        self.assertFalse(downloads.allowed("http://www.avsforum.com/x"))


if __name__ == "__main__":
    unittest.main()
