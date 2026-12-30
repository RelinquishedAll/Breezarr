"""The release downloads (tools/make_release.py): each holds what its device needs, and no personal details are in the repository.

These look at what is committed in git, so they are skipped when this is not a git checkout (for example in a download).
"""
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

HAVE_GIT_CHECKOUT = shutil.which("git") is not None and (ROOT / ".git").exists()
if HAVE_GIT_CHECKOUT:
    import make_release


def first_commit_exists():
    return subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=str(ROOT), capture_output=True).returncode == 0


@unittest.skipUnless(HAVE_GIT_CHECKOUT and first_commit_exists(), "needs the git checkout")
class Downloads(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = Path(tempfile.mkdtemp())
        cls.made = make_release.build(cls.out, allow_dirty=True)       # what is committed; loose changes are not in it
        cls.version = make_release.version_of()
        cls.folder = f"Breezarr-{cls.version}/"
        with zipfile.ZipFile(cls.made["windows"]) as z:
            cls.windows = {n[len(cls.folder):]: z.read(n) for n in z.namelist() if not n.endswith("/")}
        with tarfile.open(cls.made["pi"]) as t:
            cls.pi_members = {m.name[len(cls.folder):]: m for m in t.getmembers() if m.isfile()}
            cls.pi = {n: t.extractfile(m).read() for n, m in cls.pi_members.items()}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def test_the_file_names_carry_the_version_and_the_platform(self):
        self.assertEqual(self.made["windows"].name, f"Breezarr-{self.version}-Windows.zip")
        self.assertEqual(self.made["pi"].name, f"Breezarr-{self.version}-RaspberryPi.tar.gz")
        self.assertEqual(self.made["tunnel"].name, "Open_Breezarr_SSH_tunnel.bat")

    def test_the_windows_download_has_nothing_for_the_raspberry_pi(self):
        for name in self.windows:
            self.assertFalse(name.startswith(("install/", "docs/", "tests/", "tools/")), name)
            self.assertFalse(name.endswith((".sh", ".bat")), name)
        self.assertIn("breezarr.py", self.windows)
        self.assertIn("breezarr/server.py", self.windows)
        self.assertIn("breezarr/web/index.html", self.windows)
        self.assertIn("README.md", self.windows)
        self.assertIn("LICENSE", self.windows)

    def test_the_raspberry_pi_download_has_what_the_installer_needs_and_no_tests(self):
        for name in ("breezarr.py", "breezarr/server.py", "breezarr/auth.py", "breezarr/web/login.html",
                     "install/install.sh", "install/Open_Breezarr_SSH_tunnel.bat", "docs/Raspberry-Pi.md", "README.md", "LICENSE"):
            self.assertIn(name, self.pi)
        for name in self.pi:
            self.assertFalse(name.startswith(("tests/", "tools/", ".git")), name)

    def test_the_program_files_are_the_same_in_both(self):
        program = [n for n in self.windows if n.startswith("breezarr")]
        self.assertTrue(program)
        for name in program:
            self.assertEqual(self.windows[name], self.pi[name], name)

    def test_the_installer_may_be_run_and_nothing_else_is_executable(self):
        for name, member in self.pi_members.items():
            self.assertEqual(member.mode, 0o755 if name == "install/install.sh" else 0o644, name)

    def test_the_tunnel_helper_is_the_same_standalone_and_in_the_pi_download(self):
        alone = self.made["tunnel"].read_bytes()
        self.assertEqual(alone, self.pi["install/Open_Breezarr_SSH_tunnel.bat"])
        text = alone.decode("ascii")                                  # plain ASCII with Windows line endings
        self.assertNotIn("\n", text.replace("\r\n", ""))
        self.assertIn("ssh -N", text)
        self.assertIn("Ctrl+C", text)                                 # says how to close the tunnel

    def test_the_docs_name_the_real_download_files(self):
        for text in (self.pi["README.md"], self.pi["docs/Raspberry-Pi.md"], self.windows["README.md"]):
            self.assertNotIn(b"Breezarr-VERSION", text)
        self.assertIn(f"Breezarr-{self.version}-RaspberryPi.tar.gz".encode(), self.pi["docs/Raspberry-Pi.md"])
        self.assertIn(f"cd Breezarr-{self.version}".encode(), self.pi["docs/Raspberry-Pi.md"])

    def test_the_guide_has_the_htfancontrol_fix(self):
        guide = self.pi["docs/Raspberry-Pi.md"].decode()
        for needle in ("libssl1.1_1.1.1w-0+deb11u1_${ARCH}.deb", "libicu76", "sudo systemctl restart HTFanControl",
                       "OpenSSL 1.1", "dpkg --print-architecture"):
            self.assertIn(needle, guide)

    def test_building_twice_gives_identical_files(self):
        again = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, again, True)
        second = make_release.build(again, allow_dirty=True)
        for key in ("windows", "pi", "tunnel"):
            self.assertEqual(self.made[key].read_bytes(), second[key].read_bytes(), key)

    def test_a_committed_file_that_belongs_nowhere_stops_the_build(self):
        with self.assertRaises(SystemExit) as caught:
            make_release.check_every_file_is_placed(["breezarr.py", "notes-to-self.txt"])
        self.assertIn("notes-to-self.txt", str(caught.exception))

    def test_every_committed_file_is_placed(self):
        make_release.check_every_file_is_placed(make_release.tracked_files())      # does not raise

    def test_the_version_in_the_code_is_the_one_in_the_names(self):
        import breezarr
        self.assertEqual(make_release.version_of(), breezarr.__version__)


@unittest.skipUnless(HAVE_GIT_CHECKOUT and first_commit_exists(), "needs the git checkout")
class NoPersonalDetails(unittest.TestCase):
    """What is committed must not hold anyone's addresses, folders or e-mail. A guard for release time."""

    PRIVATE_ADDRESS = re.compile(r"(?<![\d.])(10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[01])\.\d+\.\d+)(?![\d])")
    ALLOWED_ADDRESSES = {"10.255.255.255"}       # a route probe that sends nothing (server.lan_address), not anyone's address
    HOME_FOLDER = re.compile(r"[A-Za-z]:\\Users\\|/Users/[A-Za-z]|/home/[a-z][a-z0-9_-]*|/root/")
    EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z.]{2,}")
    ALLOWED_EMAIL_PARTS = ("evil.com",)          # a made-up attacker in the Host header tests

    def committed_text(self):
        for name in make_release.tracked_files():
            data = subprocess.run(["git", "show", f"HEAD:{name}"], cwd=str(ROOT), capture_output=True).stdout
            if b"\0" in data:
                continue                          # a picture
            yield name, data.decode("utf-8", "replace")

    def test_no_private_network_addresses(self):
        for name, text in self.committed_text():
            for found in self.PRIVATE_ADDRESS.finditer(text):
                self.assertIn(found.group(0), self.ALLOWED_ADDRESSES, f"{name}: {found.group(0)}")

    def test_no_home_folders(self):
        for name, text in self.committed_text():
            if name == "tests/test_release.py":
                continue                          # this file spells the patterns out
            self.assertIsNone(self.HOME_FOLDER.search(text), name)

    def test_no_email_addresses(self):
        for name, text in self.committed_text():
            for found in self.EMAIL.finditer(text):
                self.assertTrue(any(part in found.group(0) for part in self.ALLOWED_EMAIL_PARTS), f"{name}: {found.group(0)}")

    def test_the_picture_carries_no_metadata(self):
        data = subprocess.run(["git", "show", "HEAD:breezarr/web/wind.png"], cwd=str(ROOT), capture_output=True).stdout
        chunks, i = [], 8
        while i < len(data):
            length = int.from_bytes(data[i:i + 4], "big")
            chunks.append(data[i + 4:i + 8])
            i += 12 + length
        for text_chunk in (b"tEXt", b"zTXt", b"iTXt", b"eXIf"):
            self.assertNotIn(text_chunk, chunks)


if __name__ == "__main__":
    unittest.main()
