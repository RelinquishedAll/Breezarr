"""Running Breezarr on a Raspberry Pi: Linux folders, files added from the browser, who may connect."""
import io
import shutil
import unittest
import urllib.parse
import zipfile
from pathlib import Path
from unittest import mock

from support import LiveServer, TRACK, make_home, server  # noqa: F401  (support sets up the data folder first)

from breezarr import downloads, library  # noqa: E402


def zip_with(**files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for name, data in files.items():
            z.writestr(name.replace("_", "."), data)
    return buffer.getvalue()


class LinuxFolders(unittest.TestCase):
    def test_the_linux_program_marks_the_folder(self):
        home = make_home()
        self.assertEqual(library.find_home(str(home)), home)
        (home / "HTFanControl").unlink()
        with self.assertRaises(ValueError) as caught:
            library.find_home(str(home))
        self.assertNotIn(".exe", str(caught.exception))      # no Windows wording on a Pi

    def test_the_usual_linux_folder_is_filled_in_when_it_exists(self):
        home = make_home()
        with mock.patch.object(library, "LINUX_HOME", str(home)), mock.patch.object(library.sys, "platform", "linux"):
            self.assertEqual(library.default_home(), str(home))
        with mock.patch.object(library, "LINUX_HOME", str(home / "nowhere")), mock.patch.object(library.sys, "platform", "linux"):
            self.assertEqual(library.default_home(), "")
        with mock.patch.object(library, "LINUX_HOME", str(home)), mock.patch.object(library.sys, "platform", "win32"):
            self.assertEqual(library.default_home(), "")       # never guess a Linux path on Windows

    def test_a_folder_we_may_not_write_to_is_reported(self):
        home = make_home()
        self.assertEqual(library.unwritable(home), [])
        with mock.patch.object(library.os, "access", lambda path, mode: Path(path).name != "windtracks"):
            self.assertEqual(library.unwritable(home), ["windtracks"])

    def test_missing_folders_count_as_writable_when_their_parent_is(self):
        home = make_home()
        shutil.rmtree(home / "Import")
        self.assertEqual(library.unwritable(home), [])
        with mock.patch.object(library.os, "access", lambda path, mode: False):
            self.assertEqual(library.unwritable(home), ["Import", "windtracks"])

    def test_no_permission_to_create_folders_gives_advice_not_a_traceback(self):
        home = make_home()
        shutil.rmtree(home / "Import")
        with mock.patch.object(Path, "mkdir", side_effect=PermissionError):
            with self.assertRaises(ValueError) as caught:
                library.create_folders(home)
        self.assertIn("owns the HTFanControl folder", str(caught.exception))

    def test_check_folder_warns_about_permissions(self):
        home = make_home()
        with mock.patch.object(library.os, "access", lambda path, mode: False):
            reply = server.setup({"home": str(home)})
        self.assertIn("not allowed to write", reply["warning"])


class AddedFromTheBrowser(unittest.TestCase):
    def setUp(self):
        self.folder = make_home() / "Import"

    def add(self, name, data):
        return downloads.add_upload(self.folder, name, data)

    def test_text_and_zip_tracks_are_accepted(self):
        self.assertEqual(self.add("Alien (1979).txt", TRACK), "Alien (1979).txt")
        full = zip_with(commands_txt=TRACK, full_fingerprints=b"x")
        self.assertEqual(self.add("Heat (1995).zip", full), "Heat (1995).zip")
        self.assertEqual((self.folder / "Heat (1995).zip").read_bytes(), full)   # saved as it came

    def test_nothing_is_overwritten(self):
        self.add("Alien (1979).txt", TRACK)
        self.assertEqual(self.add("Alien (1979).txt", TRACK), "Alien (1979) (2).txt")

    def test_the_content_decides_the_extension(self):
        self.assertEqual(self.add("odd.txt", zip_with(commands_txt=TRACK)), "odd.zip")

    def test_wrong_files_are_turned_away_with_a_reason(self):
        cases = [("movie.mkv", TRACK, "not a .txt or .zip"),
                 ("empty.txt", b"", "empty"),
                 ("page.txt", b"<html>Log in</html>", "web page"),
                 ("bad.zip", b"PK\x03\x04 not really", "not a valid zip"),
                 ("notes.txt", b"just some words\n", "does not look like a wind track"),
                 ("two.zip", zip_with(a_txt=TRACK, b_txt=TRACK), "2 text files")]
        for name, data, reason in cases:
            with self.subTest(name):
                with self.assertRaises(ValueError) as caught:
                    self.add(name, data)
                self.assertIn(reason, str(caught.exception))
        self.assertEqual(list(self.folder.iterdir()), [])        # nothing left behind, not even a partial file

    def test_folder_tricks_in_the_name_stay_inside_import(self):
        for name in ("../../evil.txt", "..\\..\\evil.txt", "/etc/cron.d/evil.txt", "a/b/c.txt"):
            saved = self.add(name, TRACK)
            self.assertEqual((self.folder / saved).parent, self.folder)
        self.assertEqual(sorted(p.parent for p in self.folder.parent.rglob("*.txt")), [self.folder] * 4)

    def test_a_name_with_only_junk_still_gets_a_usable_name(self):
        self.assertEqual(self.add('<>:"|?*.txt', TRACK), "windtrack.txt")

    def test_very_long_names_are_shortened(self):
        saved = self.add("x" * 400 + ".txt", TRACK)
        self.assertLess(len(saved), 200)

    def test_too_large_is_refused(self):
        with mock.patch.object(downloads, "LIMIT", 10):
            with self.assertRaises(ValueError) as caught:
                self.add("big.txt", TRACK)
        self.assertIn("too large", str(caught.exception))

    def test_a_nearly_full_card_is_protected(self):
        full = shutil._ntuple_diskusage(100, 100, 1024)
        with mock.patch.object(downloads.shutil, "disk_usage", return_value=full):
            with self.assertRaises(ValueError) as caught:
                self.add("Alien.txt", TRACK)
        self.assertIn("free space", str(caught.exception))

    def test_an_uploaded_file_can_be_imported_like_any_other(self):
        home = self.folder.parent
        self.add("Alien (1979).txt", TRACK)
        saved, _ = library.import_file(home, "Alien (1979).txt", {"video": "Alien (1979) 1080p"}, True, False)
        self.assertEqual(saved, "Alien (1979) 1080p.txt")
        self.assertTrue((home / "windtracks" / saved).is_file())


class WhoMayConnect(unittest.TestCase):
    def test_local_runs_answer_to_this_computer_on_any_port(self):
        for host in ("127.0.0.1:8765", "localhost:8765", "[::1]:8765", "127.0.0.1:9000", "127.0.0.1"):
            self.assertTrue(server.host_allowed(host), host)      # 9000: a tunnel may use another local port

    def test_local_runs_refuse_everything_else(self):
        for host in ("evil.com:8765", "localhost.evil.com", "127.0.0.1.evil.com", "192.0.2.5:8765",
                     "127.0.0.1@evil.com", "", None, "a b", "127.0.0.1:port", "raspberrypi"):
            self.assertFalse(server.host_allowed(host), host)

    def test_network_runs_answer_to_addresses_and_home_names(self):
        for host in ("192.0.2.5:8765", "[fe80::1]:8765", "raspberrypi:8765", "raspberrypi.local:8765",
                     "pi.lan", "pi.home.arpa", "127.0.0.1:8765"):
            self.assertTrue(server.host_allowed(host, network=True), host)

    def test_network_runs_still_refuse_internet_names(self):
        for host in ("evil.com", "raspberrypi.evil.com:8765", "local", "pi.local.evil.com", "pi.fritz.box"):
            self.assertEqual(server.host_allowed(host, network=True), host == "local", host)

    def test_a_name_you_allow_is_accepted(self):
        self.assertTrue(server.host_allowed("pi.fritz.box:8765", True, ["pi.fritz.box"]))
        self.assertFalse(server.host_allowed("pi.fritz.box:8765", False, ["pi.fritz.box"]))


class OverHttp(unittest.TestCase):
    """The real handler, through real requests."""

    def setUp(self):
        self.home = make_home()
        self.live = LiveServer()
        self.addCleanup(self.live.close)

    def upload(self, name, data, token=None, home=None, host=None):
        headers = {"X-Token": token or server.TOKEN, "X-Filename": urllib.parse.quote(name),
                   "X-Home": urllib.parse.quote(str(home or self.home)), "Content-Length": str(len(data))}
        status, _, body = self.live.request("POST", "/upload", data, headers, host)
        return status, __import__("json").loads(body)

    def test_a_file_arrives_in_import(self):
        status, reply = self.upload("Alien (1979).txt", TRACK)
        self.assertEqual((status, reply), (200, {"saved": "Alien (1979).txt"}))
        self.assertEqual((self.home / "Import" / "Alien (1979).txt").read_bytes(), TRACK)

    def test_names_with_unusual_characters_survive_the_trip(self):
        status, reply = self.upload("Amélie (2001) – Director’s Cut.txt", TRACK)
        self.assertEqual(reply["saved"], "Amélie (2001) – Director’s Cut.txt")

    def test_the_page_token_is_needed(self):
        status, reply = self.upload("Alien.txt", TRACK, token="wrong")
        self.assertEqual(status, 403)
        self.assertEqual(list((self.home / "Import").iterdir()), [])

    def test_other_host_names_are_refused(self):
        status, _ = self.upload("Alien.txt", TRACK, host="evil.com:80")
        self.assertEqual(status, 403)

    def test_a_refused_file_says_why(self):
        status, reply = self.upload("movie.mkv", b"x")
        self.assertEqual(status, 400)
        self.assertIn("not a .txt or .zip", reply["error"])

    def test_an_oversized_announcement_is_refused_before_reading(self):
        with mock.patch.object(downloads, "LIMIT", 5):
            status, reply = self.upload("Alien.txt", TRACK)
        self.assertEqual(status, 400)
        self.assertIn("too large", reply["error"])

    def test_the_wrong_folder_is_a_readable_error(self):
        status, reply = self.upload("Alien.txt", TRACK, home=self.home / "nowhere")
        self.assertEqual(status, 400)
        self.assertIn("HTFanControl was not found", reply["error"])

    def test_a_page_for_an_unknown_host_explains_what_to_do(self):
        self.live.close()
        self.live = LiveServer(network=True)
        status, _, body = self.live.request("GET", "/", host="pi.fritz.box:8765")
        self.assertEqual(status, 403)
        self.assertIn(b"--allow-host pi.fritz.box", body)

    def test_dialogs_are_refused_without_a_desktop(self):
        self.live.close()
        self.live = LiveServer(network=True)          # a network run has no one at the screen
        for path in ("/browse", "/collect", "/openimport"):
            status, reply = self.live.action(path, {"home": str(self.home)})
            self.assertEqual(status, 400, path)
            self.assertIn("only possible on the computer Breezarr runs on", reply["error"])

    def test_settings_tell_the_page_what_kind_of_run_this_is(self):
        local = self.live.action("/settings")[1]
        self.assertTrue(local["desktop"])
        self.assertFalse(local["remote"])
        self.live.close()
        self.live = LiveServer(network=True)
        remote = self.live.action("/settings")[1]
        self.assertFalse(remote["desktop"])
        self.assertTrue(remote["remote"])
        self.assertTrue(remote["device"])


if __name__ == "__main__":
    unittest.main()
