"""The Raspberry Pi installer script (install/install.sh), run against a throwaway folder."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "install" / "install.sh"
HAVE_BASH = shutil.which("bash") is not None
IS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0


def run(*args, env=None):
    # stdin is closed on purpose: run from a terminal, the script would otherwise wait for someone to type
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, env=dict(os.environ, **(env or {})))


@unittest.skipUnless(HAVE_BASH, "needs bash")
class Script(unittest.TestCase):
    def test_the_script_has_valid_syntax(self):
        done = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_help_explains_the_options_and_nothing_else(self):
        done = run("--help")
        self.assertEqual(done.returncode, 0)
        for option in ("--htfc", "--user", "--port", "--network", "--local-only", "--yes", "--uninstall"):
            self.assertIn(option, done.stdout)
        self.assertNotIn("set -eu", done.stdout)

    def test_unknown_options_are_refused(self):
        done = run("--frobnicate")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("unknown option", done.stderr)

    @unittest.skipUnless(IS_ROOT, "the script insists on root, which is tested by the next test")
    def test_bad_ports_are_refused(self):
        for port in ("abc", "0", "70000"):
            self.assertIn("port", run("--port", port).stderr, port)

    @unittest.skipIf(IS_ROOT, "only meaningful as a normal user")
    def test_a_normal_user_is_told_to_use_sudo(self):
        self.assertIn("sudo", run("--yes").stderr)


@unittest.skipUnless(HAVE_BASH and IS_ROOT, "needs bash and root, like the real thing")
class InstallingIntoAFolder(unittest.TestCase):
    """A full run with every system path redirected into a temporary folder, as the nobody user."""

    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.base.chmod(0o755)
        self.htfc = self.base / "HTFanControl"
        (self.htfc / "windtracks").mkdir(parents=True)
        (self.htfc / "HTFanControl").write_bytes(b"")
        (self.htfc / "windtracks" / "Alien (1979).txt").write_text("00:00:01.000,ECO\n")
        self.env = {"INSTALL_DIR": str(self.base / "opt"), "DATA_DIR": str(self.base / "data"),
                    "CONFIG_FILE": str(self.base / "breezarr.env"), "UNIT_FILE": str(self.base / "breezarr.service"),
                    "COMMAND_FILE": str(self.base / "breezarr"), "NO_SYSTEMD": "1"}

    def install(self, *extra):
        return run("--htfc", str(self.htfc), "--user", "nobody", "--yes", *extra, env=self.env)

    def test_a_local_only_install_writes_what_it_promises(self):
        done = self.install("--local-only", "--port", "8800")
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        opt = self.base / "opt"
        self.assertTrue((opt / "breezarr.py").is_file())
        self.assertTrue((opt / "breezarr" / "server.py").is_file())
        unit = (self.base / "breezarr.service").read_text()
        for line in ("User=nobody", f"ExecStart={shutil.which('python3')} {opt}/breezarr.py --no-browser",
                     f"Environment=BREEZARR_DATA={self.base / 'data'}", "Restart=on-failure", "NoNewPrivileges=true"):
            self.assertIn(line, unit)
        config = (self.base / "breezarr.env").read_text()
        self.assertIn("BREEZARR_PORT=8800", config)
        self.assertNotIn("\nBREEZARR_HOST=", config)              # local only: the host line is only a comment
        self.assertIn("ssh -N -L 8800:127.0.0.1:8800", done.stdout)
        self.assertEqual(oct((self.base / "data").stat().st_mode & 0o777), "0o700")
        command = (self.base / "breezarr").read_text()
        self.assertIn(f"BREEZARR_DATA=\"{self.base / 'data'}\"", command)

    def test_a_local_only_install_explains_the_tunnel_and_how_to_open_the_network_later(self):
        out = self.install("--local-only").stdout
        self.assertIn("the window shows nothing", out)            # the silent terminal after the password is expected
        self.assertIn("http://127.0.0.1:8765", out)
        self.assertIn("sudo bash install/install.sh --network", out)
        self.assertIn("Open_Breezarr_SSH_tunnel.bat", out)

    def test_the_question_says_what_network_access_means(self):
        """The first run asked a question whose wording led someone to answer no by mistake."""
        out = self.install().stdout                              # no --network or --local-only: the question is shown
        self.assertIn("Make Breezarr accessible to the rest of your network?", out)
        self.assertIn("Allows connections over HTTP on your local network. Requires setting a password.", out)
        self.assertIn("SSH tunnel", out)

    def test_the_tunnel_command_uses_an_address_not_just_a_name(self):
        """A bare host name often does not resolve from Windows, so the command should carry the IP address when known."""
        out = self.install("--local-only").stdout
        command = [line for line in out.splitlines() if line.strip().startswith("ssh -N")]
        self.assertEqual(len(command), 1)
        self.assertRegex(command[0], r"@\S+$")

    # ---- updating: running the installer again keeps what is already set -------------------------------------

    def env_text(self):
        return (self.base / "breezarr.env").read_text()

    def test_an_update_keeps_the_port_without_being_told(self):
        self.install("--local-only", "--port", "8800")
        done = self.install()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("BREEZARR_PORT=8800", self.env_text())
        self.assertIn("Keeping the settings from the earlier install (port 8800", done.stdout)
        self.assertNotIn("Make Breezarr accessible", done.stdout)          # not asked a second time

    def test_an_update_keeps_network_access_on(self):
        data = self.base / "data"
        data.mkdir()
        (data / "credentials.json").write_text('{"user": "pi", "hash": "x", "epoch": "e"}')
        self.install("--network", "--port", "8801")
        done = self.install()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("\nBREEZARR_HOST=0.0.0.0", self.env_text())
        self.assertIn("BREEZARR_PORT=8801", self.env_text())
        self.assertIn("open to your network", done.stdout)

    def test_an_update_keeps_a_local_only_install_local_only(self):
        """The question's default is yes, so without this an update with --yes would quietly open the network."""
        self.install("--local-only")
        self.install()
        self.assertNotIn("\nBREEZARR_HOST=", self.env_text())

    def test_an_update_keeps_extra_allowed_names(self):
        self.install("--local-only")
        edited = self.env_text().replace("#BREEZARR_ALLOW_HOST=raspberrypi.fritz.box", "BREEZARR_ALLOW_HOST=pi.fritz.box,pi2.fritz.box")
        (self.base / "breezarr.env").write_text(edited)
        self.install()
        self.assertIn("\nBREEZARR_ALLOW_HOST=pi.fritz.box,pi2.fritz.box", self.env_text())

    def test_options_on_the_command_line_beat_the_old_settings(self):
        data = self.base / "data"
        data.mkdir()
        (data / "credentials.json").write_text('{"user": "pi", "hash": "x", "epoch": "e"}')
        self.install("--network", "--port", "8802")
        self.install("--local-only", "--port", "8803")
        self.assertIn("BREEZARR_PORT=8803", self.env_text())
        self.assertNotIn("\nBREEZARR_HOST=", self.env_text())
        self.install("--network")                                          # port not named: the last one stays
        self.assertIn("BREEZARR_PORT=8803", self.env_text())
        self.assertIn("\nBREEZARR_HOST=0.0.0.0", self.env_text())

    def test_a_damaged_settings_file_does_not_stop_an_update(self):
        self.install("--local-only")
        for bad in ("abc", "0", "99999", ""):
            (self.base / "breezarr.env").write_text(f"BREEZARR_PORT={bad}\n")
            done = self.install()
            self.assertEqual(done.returncode, 0, (bad, done.stderr))
            self.assertIn("BREEZARR_PORT=8765", self.env_text(), bad)       # falls back to the usual port

    def test_the_installed_copy_has_no_stale_files_after_an_update(self):
        self.install("--local-only")
        stale = self.base / "opt" / "breezarr" / "old_module.py"
        stale.write_text("# from an older version")
        self.install("--local-only")
        self.assertFalse(stale.exists())

    def test_the_network_choice_needs_a_password_that_cannot_be_asked_here(self):
        """No terminal means no password prompt, so it must fall back to this device only, never to open access."""
        done = self.install("--network")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("only listen on this device", done.stdout)
        self.assertNotIn("\nBREEZARR_HOST=", (self.base / "breezarr.env").read_text())

    def test_an_existing_login_is_kept_and_network_access_switched_on(self):
        data = self.base / "data"
        data.mkdir()
        (data / "credentials.json").write_text('{"user": "pi", "hash": "x", "epoch": "e"}')
        done = self.install("--network")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("\nBREEZARR_HOST=0.0.0.0", (self.base / "breezarr.env").read_text())
        self.assertIn("Sign in with the username and password", done.stdout)
        self.assertTrue((data / "credentials.json").is_file())

    def test_other_users_may_not_read_the_settings_folder(self):
        self.install("--local-only")
        self.assertEqual((self.base / "data").stat().st_mode & 0o077, 0)

    def test_the_service_user_can_write_to_the_track_folders(self):
        self.install("--local-only")
        for folder in ("Import", "windtracks"):
            done = subprocess.run(["runuser", "-u", "nobody", "--", "sh", "-c",
                                   f'touch "{self.htfc / folder}/probe.txt" && echo ok'],
                                  capture_output=True, text=True)
            self.assertIn("ok", done.stdout, f"{folder}: {done.stderr}")
        # including a track that was there before, owned by someone else
        done = subprocess.run(["runuser", "-u", "nobody", "--", "sh", "-c",
                               f'echo more >> "{self.htfc / "windtracks" / "Alien (1979).txt"}" && echo ok'],
                              capture_output=True, text=True)
        self.assertIn("ok", done.stdout, done.stderr)

    def test_missing_htfanfcontrol_is_explained(self):
        (self.htfc / "HTFanControl").unlink()
        done = self.install("--local-only")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("HTFanControl was not found", done.stderr)
        self.assertFalse((self.base / "opt").exists())            # nothing was installed

    def test_uninstall_removes_the_program_but_keeps_tracks_and_settings(self):
        self.install("--local-only")
        done = run("--uninstall", env=self.env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse((self.base / "opt").exists())
        self.assertFalse((self.base / "breezarr.service").exists())
        self.assertTrue((self.htfc / "windtracks" / "Alien (1979).txt").is_file())
        self.assertTrue((self.base / "data").is_dir())


if __name__ == "__main__":
    unittest.main()
