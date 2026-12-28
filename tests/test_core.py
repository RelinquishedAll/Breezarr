import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["BREEZARR_DATA"] = tempfile.mkdtemp()  # never touch real settings

from breezarr import config, downloads, library, matching, tracks  # noqa: E402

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
