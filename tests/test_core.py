import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["BREEZARR_DATA"] = tempfile.mkdtemp()  # never touch real settings

from breezarr import config, downloads, library, matching, tracks, upgrades  # noqa: E402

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
                self.assertEqual(library.import_file(self.home, "a.txt", {"video": "Film"}, True, False), "Film.txt")
        self.assertTrue((self.home / "Import" / "a.txt").exists())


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
