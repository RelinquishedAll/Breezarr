"""The login that protects Breezarr when it listens on the network."""
import contextlib
import hashlib
import io
import json
import os
import stat
import sys
import types
import unittest
from unittest import mock

from support import LiveServer, PASSWORD, USER, server  # noqa: F401  (support sets up the data folder first)

from breezarr import auth, config  # noqa: E402


class Clock:
    """A clock the test moves by hand."""
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


class Passwords(unittest.TestCase):
    def test_a_password_checks_out_but_is_not_stored(self):
        stored = auth.hash_password("correct horse")
        self.assertTrue(auth.verify_password("correct horse", stored))
        self.assertFalse(auth.verify_password("correct horsf", stored))
        self.assertFalse(auth.verify_password("", stored))
        self.assertNotIn("correct horse", stored)

    def test_every_hash_has_its_own_salt(self):
        self.assertNotEqual(auth.hash_password("same password"), auth.hash_password("same password"))

    def test_garbage_in_the_file_simply_fails(self):
        for stored in ("", "x", "scrypt$1$2$3", "scrypt$a$b$c$d$e", "md5$1$2$3", "pbkdf2$x$y$z", None):
            self.assertFalse(auth.verify_password("anything", stored), stored)

    def test_python_without_scrypt_falls_back_to_pbkdf2(self):
        without = types.SimpleNamespace(pbkdf2_hmac=hashlib.pbkdf2_hmac)       # no scrypt attribute
        with mock.patch.object(auth, "hashlib", without):
            stored = auth.hash_password("correct horse")
        self.assertTrue(stored.startswith("pbkdf2$"))
        self.assertTrue(auth.verify_password("correct horse", stored))         # and the normal path still reads it
        self.assertFalse(auth.verify_password("wrong", stored))


class StoredLogin(unittest.TestCase):
    def setUp(self):
        auth.clear_credentials()
        self.addCleanup(auth.clear_credentials)

    def test_nothing_is_set_at_first(self):
        self.assertIsNone(auth.credentials())
        self.assertIsNone(auth.check("admin", "anything at all"))

    def test_a_saved_login_is_read_back_without_the_password(self):
        auth.set_credentials("  Admin  ", "correct horse")
        saved = auth.credentials()
        self.assertEqual(saved["user"], "Admin")
        self.assertNotIn("correct horse", json.dumps(saved))
        self.assertNotIn("correct horse", (config.data_dir() / auth.FILE).read_text())

    @unittest.skipIf(sys.platform == "win32", "file permissions work differently on Windows")
    def test_only_this_user_can_read_the_file(self):
        auth.set_credentials("admin", "correct horse")
        mode = stat.S_IMODE(os.stat(config.data_dir() / auth.FILE).st_mode)
        self.assertEqual(mode, 0o600)

    def test_unusable_logins_are_refused_with_a_reason(self):
        cases = [("", "correct horse", "username"), ("a" * 65, "correct horse", "username"),
                 ("bad\nname", "correct horse", "username"), ("admin", "short", "at least 8"),
                 ("admin", "x" * 257, "too long"), ("administrator", "ADMINISTRATOR", "same as the username")]
        for user, password, reason in cases:
            with self.subTest(user=user[:8], password=password[:8]):
                with self.assertRaises(ValueError) as caught:
                    auth.set_credentials(user, password)
                self.assertIn(reason, str(caught.exception))
        self.assertIsNone(auth.credentials())

    def test_right_login_passes_and_the_user_name_ignores_capitals(self):
        auth.set_credentials("Admin", "correct horse")
        self.assertIsNotNone(auth.check("Admin", "correct horse"))
        self.assertIsNotNone(auth.check("admin", "correct horse"))     # phones capitalise the first letter
        self.assertIsNotNone(auth.check(" ADMIN ", "correct horse"))
        self.assertIsNone(auth.check("admin", "Correct horse"))        # but the password is exact
        self.assertIsNone(auth.check("someone", "correct horse"))
        self.assertIsNone(auth.check(None, None))

    def test_a_wrong_user_name_costs_as_much_as_a_wrong_password(self):
        auth.set_credentials("admin", "correct horse")
        with mock.patch.object(auth, "verify_password", wraps=auth.verify_password) as checked:
            auth.check("nobody", "whatever you like")
            auth.check("admin", "wrong password")
        self.assertEqual(checked.call_count, 2)       # a name that does not exist is not quicker to refuse

    def test_every_new_login_changes_the_epoch(self):
        auth.set_credentials("admin", "correct horse")
        first = auth.credentials()["epoch"]
        auth.set_credentials("admin", "correct horse")
        self.assertNotEqual(first, auth.credentials()["epoch"])

    def test_a_damaged_file_means_no_login_not_a_crash(self):
        (config.data_dir() / auth.FILE).write_text("{not json")
        self.assertIsNone(auth.credentials())
        (config.data_dir() / auth.FILE).write_text('{"user": "", "hash": ""}')
        self.assertIsNone(auth.credentials())


class SessionsAndLimits(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.sessions = auth.Sessions(self.clock)
        self.saved = {"user": "admin", "epoch": "e1", "hash": "x"}

    def test_a_cookie_is_good_until_it_expires(self):
        cookie = self.sessions.start(self.saved)
        self.assertEqual(self.sessions.user(cookie, self.saved), "admin")
        self.clock.now += auth.SESSION_SECONDS - 10
        self.assertEqual(self.sessions.user(cookie, self.saved), "admin")      # each visit renews it
        self.clock.now += auth.SESSION_SECONDS - 10
        self.assertEqual(self.sessions.user(cookie, self.saved), "admin")
        self.clock.now += auth.SESSION_SECONDS + 10                            # a month of silence
        self.assertIsNone(self.sessions.user(cookie, self.saved))

    def test_unknown_or_empty_cookies_are_nobody(self):
        self.assertIsNone(self.sessions.user("", self.saved))
        self.assertIsNone(self.sessions.user(None, self.saved))
        self.assertIsNone(self.sessions.user("made-up", self.saved))

    def test_changing_the_password_signs_everyone_out(self):
        cookie = self.sessions.start(self.saved)
        self.assertIsNone(self.sessions.user(cookie, dict(self.saved, epoch="e2")))
        self.assertIsNone(self.sessions.user(cookie, self.saved))              # and it stays gone

    def test_removing_the_login_signs_everyone_out(self):
        cookie = self.sessions.start(self.saved)
        self.assertIsNone(self.sessions.user(cookie, None))

    def test_signing_out_ends_the_session(self):
        cookie = self.sessions.start(self.saved)
        self.sessions.end(cookie)
        self.assertIsNone(self.sessions.user(cookie, self.saved))
        self.sessions.end("never existed")                                     # harmless

    def test_cookies_are_random_and_long(self):
        cookies = {self.sessions.start(self.saved) for _ in range(20)}
        self.assertEqual(len(cookies), 20)
        self.assertTrue(all(len(c) >= 40 for c in cookies))

    def test_the_table_cannot_grow_without_end(self):
        for _ in range(auth.MAX_SESSIONS * 3):
            self.sessions.start(self.saved)
            self.clock.now += 1
        self.assertLessEqual(len(self.sessions.items), auth.MAX_SESSIONS)

    def test_guessing_is_slowed_down_per_address(self):
        limiter = auth.Limiter(self.clock)
        for _ in range(auth.ATTEMPTS):
            self.assertEqual(limiter.wait("192.0.2.7"), 0)
            limiter.failed("192.0.2.7")
        self.assertGreater(limiter.wait("192.0.2.7"), 0)
        self.assertEqual(limiter.wait("192.0.2.8"), 0)                          # someone else is not punished
        self.clock.now += auth.WINDOW + 1
        self.assertEqual(limiter.wait("192.0.2.7"), 0)                          # the wait ends by itself

    def test_a_right_password_clears_the_count(self):
        limiter = auth.Limiter(self.clock)
        for _ in range(auth.ATTEMPTS - 1):
            limiter.failed("192.0.2.7")
        limiter.succeeded("192.0.2.7")
        for _ in range(auth.ATTEMPTS - 1):
            limiter.failed("192.0.2.7")
        self.assertEqual(limiter.wait("192.0.2.7"), 0)

    def test_the_limiter_does_not_remember_forever(self):
        limiter = auth.Limiter(self.clock)
        for number in range(1500):
            limiter.failed(f"10.0.{number // 250}.{number % 250}")
            self.clock.now += 1
        self.assertLess(len(limiter.failures), 1100)


class Terminal(unittest.TestCase):
    def setUp(self):
        auth.clear_credentials()
        self.addCleanup(auth.clear_credentials)
        quiet = mock.patch.object(sys, "stdout", io.StringIO())       # keep the "saved" messages out of the test output
        quiet.start()
        self.addCleanup(quiet.stop)

    def test_the_password_is_asked_twice(self):
        with mock.patch("builtins.input", return_value="pi"), \
                mock.patch("getpass.getpass", side_effect=["correct horse", "correct horse"]):
            self.assertEqual(auth.ask(["--set-password"]), 0)
        self.assertEqual(auth.credentials()["user"], "pi")

    def test_an_empty_answer_takes_the_default_user_name(self):
        with mock.patch("builtins.input", return_value=""), \
                mock.patch("getpass.getpass", side_effect=["correct horse", "correct horse"]):
            auth.ask(["--set-password"])
        self.assertEqual(auth.credentials()["user"], "admin")

    def test_two_different_passwords_change_nothing(self):
        with mock.patch("builtins.input", return_value="pi"), \
                mock.patch("getpass.getpass", side_effect=["correct horse", "correct horsf"]), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(auth.ask(["--set-password"]), 1)
        self.assertIsNone(auth.credentials())

    def test_a_weak_password_is_explained(self):
        errors = io.StringIO()
        with mock.patch("builtins.input", return_value="pi"), \
                mock.patch("getpass.getpass", side_effect=["short", "short"]), contextlib.redirect_stderr(errors):
            self.assertEqual(auth.ask(["--set-password"]), 1)
        self.assertIn("at least 8", errors.getvalue())

    def test_scripts_can_pass_the_password_on_standard_input(self):
        with mock.patch.object(sys, "stdin", io.StringIO("correct horse\n")):
            self.assertEqual(auth.ask(["--set-password", "--password-stdin", "--user", "pi"]), 0)
        self.assertIsNotNone(auth.check("pi", "correct horse"))

    def test_changing_keeps_the_current_user_name_as_the_default(self):
        auth.set_credentials("pi", "correct horse")
        with mock.patch("builtins.input", return_value=""), \
                mock.patch("getpass.getpass", side_effect=["another password", "another password"]):
            auth.ask(["--set-password"])
        self.assertEqual(auth.credentials()["user"], "pi")


class Starting(unittest.TestCase):
    def test_defaults_stay_on_this_computer(self):
        args = server.parse_args([])
        self.assertEqual((args.host, args.port), ("127.0.0.1", 8765))
        self.assertFalse(server.startup_problem(not server.is_loopback(args.host), None))

    def test_listen_means_every_network_address(self):
        self.assertEqual(server.parse_args(["--listen"]).host, "0.0.0.0")
        self.assertEqual(server.parse_args(["--listen", "--host", "192.0.2.5"]).host, "192.0.2.5")

    def test_options_are_read(self):
        args = server.parse_args(["--port", "9000", "--allow-host", "pi.fritz.box", "--allow-host", "pi2", "--no-browser"])
        self.assertEqual((args.port, args.allow_host, args.no_browser), (9000, ["pi.fritz.box", "pi2"], True))

    def test_extra_host_names_can_come_from_the_environment(self):
        with mock.patch.dict(os.environ, {"BREEZARR_ALLOW_HOST": "pi.fritz.box, other.lan ,"}):
            self.assertEqual(server.parse_args([]).allow_host, ["pi.fritz.box", "other.lan"])
            self.assertEqual(server.parse_args(["--allow-host", "x"]).allow_host, ["x", "pi.fritz.box", "other.lan"])
        self.assertEqual(server.parse_args([]).allow_host, [])

    def test_a_bad_port_is_refused(self):
        for port in ("0", "70000", "abc"):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                server.parse_args(["--port", port])

    def test_the_network_needs_a_password(self):
        self.assertIn("--set-password", server.startup_problem(True, None))
        self.assertEqual(server.startup_problem(True, {"user": "a"}), "")
        self.assertEqual(server.startup_problem(False, None), "")

    def test_main_refuses_to_listen_without_a_password(self):
        auth.clear_credentials()
        with self.assertRaises(SystemExit) as caught:
            server.main(["--listen", "--no-browser"])
        self.assertIn("--set-password", str(caught.exception))


class SigningInOverHttp(unittest.TestCase):
    def start(self, **options):
        live = LiveServer(**options)
        self.addCleanup(live.close)
        return live

    def test_a_run_on_this_computer_needs_no_login(self):
        live = self.start()
        status, _, body = live.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(server.TOKEN.encode(), body)
        self.assertEqual(live.action("/settings")[0], 200)
        self.assertEqual(live.action("/settings")[1]["user"], "")          # no "signed in as" line

    def test_the_page_is_a_login_page_until_you_sign_in(self):
        live = self.start(login=True, sign_in=False)
        status, response, body = live.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b'id="signin"', body)
        self.assertNotIn(server.TOKEN.encode(), body)                      # the token is only for signed-in browsers
        self.assertNotIn(b"Search", body)
        self.assertEqual(response.getheader("Cache-Control"), "no-store")

    def test_actions_are_refused_without_a_session(self):
        live = self.start(login=True, sign_in=False)
        for path in ("/settings", "/search", "/upload", "/logout"):
            status, reply = live.action(path)
            self.assertEqual(status, 401, path)
            self.assertTrue(reply["signin"], path)

    def test_a_forged_token_does_not_help_without_a_session(self):
        live = self.start(login=True, sign_in=False)
        status, _, _ = live.request("POST", "/settings", b"{}", {"X-Token": "guess"})
        self.assertEqual(status, 401)

    def test_a_wrong_password_gets_no_cookie_and_no_hint_which_part_was_wrong(self):
        live = self.start(login=True, sign_in=False)
        wrong_password = live.sign_in(USER, "wrong password")
        wrong_user = live.sign_in("nobody", PASSWORD)
        self.assertEqual(wrong_password, wrong_user)
        self.assertEqual(wrong_password[0], 401)
        self.assertEqual(live.cookie, "")

    def test_signing_in_opens_the_page(self):
        live = self.start(login=True, sign_in=False)
        status, response, _ = live.request(
            "POST", "/login", json.dumps({"user": "admin", "password": PASSWORD}).encode(),     # capitals do not matter
            {"X-Breezarr": "1", "Content-Type": "application/json"})
        self.assertEqual(status, 200)
        cookie = response.getheader("Set-Cookie")
        for part in ("HttpOnly", "SameSite=Lax", "Path=/", "Max-Age="):
            self.assertIn(part, cookie)
        self.assertNotIn("Secure", cookie)                                  # plain http on a home network
        live.cookie = cookie.split(";")[0]
        self.assertIn(server.TOKEN.encode(), live.request("GET", "/")[2])
        status, reply = live.action("/settings")
        self.assertEqual((status, reply["user"]), (200, USER))

    def test_the_page_cannot_claim_to_be_someone_else(self):
        live = self.start(login=True)
        self.assertEqual(live.action("/settings", {"_user": "evil"})[1]["user"], USER)

    def test_the_token_is_still_needed_after_signing_in(self):
        live = self.start(login=True)
        status, _, _ = live.request("POST", "/settings", b"{}", {"X-Token": "guess"})
        self.assertEqual(status, 403)
        self.assertEqual(live.request("POST", "/settings", b"{}")[0], 403)

    def test_signing_out_ends_the_session(self):
        live = self.start(login=True)
        status, response, _ = live.request("POST", "/logout", b"{}", {"X-Token": server.TOKEN})
        self.assertEqual(status, 200)
        self.assertIn("Max-Age=0", response.getheader("Set-Cookie"))
        self.assertEqual(live.action("/settings")[0], 401)                  # even with the old cookie

    def test_a_new_password_signs_out_open_browsers(self):
        live = self.start(login=True)
        self.assertEqual(live.action("/settings")[0], 200)
        auth.set_credentials(USER, "a different password")                  # as --set-password on the device would
        self.assertEqual(live.action("/settings")[0], 401)
        self.assertEqual(live.sign_in(USER, PASSWORD)[0], 401)
        self.assertEqual(live.sign_in(USER, "a different password")[0], 200)

    def test_signing_in_needs_the_extra_header(self):
        live = self.start(login=True, sign_in=False)
        body = json.dumps({"user": USER, "password": PASSWORD}).encode()
        status, response, _ = live.request("POST", "/login", body, {"Content-Type": "application/json"})
        self.assertEqual(status, 403)
        self.assertIsNone(response.getheader("Set-Cookie"))

    def test_junk_in_the_sign_in_request_is_a_clean_error(self):
        live = self.start(login=True, sign_in=False)
        for body in (b"", b"not json", b"[]", b'"text"', b"null", b"x" * 20_000):
            status, _, _ = live.request("POST", "/login", body, {"X-Breezarr": "1", "Content-Length": str(len(body))})
            self.assertIn(status, (400, 401), body[:10])
        self.assertEqual(live.cookie, "")

    def test_too_many_wrong_guesses_lock_the_address_out(self):
        live = self.start(login=True, sign_in=False)
        for _ in range(auth.ATTEMPTS):
            self.assertEqual(live.sign_in(USER, "wrong password")[0], 401)
        status, reply = live.sign_in(USER, PASSWORD)                        # even the right one has to wait now
        self.assertEqual(status, 429)
        self.assertIn("Try again in", reply["error"])
        _, response, _ = live.request("POST", "/login", b"{}", {"X-Breezarr": "1"})
        self.assertTrue(int(response.getheader("Retry-After")) > 0)
        self.assertEqual(live.cookie, "")

    def test_a_right_password_before_the_limit_is_fine(self):
        live = self.start(login=True, sign_in=False)
        for _ in range(auth.ATTEMPTS - 1):
            live.sign_in(USER, "wrong password")
        self.assertEqual(live.sign_in(USER, PASSWORD)[0], 200)

    def test_the_console_notes_who_tried_but_never_the_password(self):
        live = self.start(login=True, sign_in=False)
        live.sign_in("mallory\nBreezarr: signed in from 1.2.3.4", "hunter2 hunter2")
        live.sign_in(USER, PASSWORD)
        text = "\n".join("Breezarr: " + line for line in live.log)
        self.assertIn("wrong sign-in", text)
        self.assertIn("signed in from", text)
        self.assertNotIn("hunter2", text)
        self.assertNotIn(PASSWORD, text)
        self.assertEqual(len(text.strip().splitlines()), 2)                 # a newline in a name cannot fake a log line

    def test_a_flood_of_simultaneous_guesses_is_still_limited(self):
        """Without one-at-a-time checking, all of these would pass the limit before the first failure counted."""
        import threading
        live = self.start(login=True, sign_in=False)
        results = []
        def guess():
            results.append(live.sign_in(USER, "wrong password")[0])
        threads = [threading.Thread(target=guess) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results.count(401), auth.ATTEMPTS)          # only the allowed number were really checked
        self.assertEqual(results.count(429), 20 - auth.ATTEMPTS)

    def test_each_port_has_its_own_cookie(self):
        """A tunnel to the Pi and a Breezarr on this computer are both 127.0.0.1 to the browser."""
        live = self.start(login=True, sign_in=False)
        body = json.dumps({"user": USER, "password": PASSWORD}).encode()
        _, response, _ = live.request("POST", "/login", body, {"X-Breezarr": "1"}, host="127.0.0.1:9000")
        cookie = response.getheader("Set-Cookie")
        self.assertTrue(cookie.startswith("breezarr_9000="))
        live.cookie = cookie.split(";")[0]
        self.assertEqual(live.request("POST", "/settings", b"{}", {"X-Token": server.TOKEN}, host="127.0.0.1:9000")[0], 200)
        # the same cookie sent for another port is not accepted there
        self.assertEqual(live.request("POST", "/settings", b"{}", {"X-Token": server.TOKEN}, host="127.0.0.1:8765")[0], 401)


class OnTheNetwork(unittest.TestCase):
    def start(self, **options):
        live = LiveServer(**options)
        self.addCleanup(live.close)
        return live

    def test_nothing_is_served_if_the_password_disappears(self):
        live = self.start(network=True)
        auth.clear_credentials()                          # say someone runs --clear-password on a running service
        status, _, body = live.request("GET", "/")
        self.assertEqual(status, 503)
        self.assertIn(b"--set-password", body)
        status, reply = live.action("/settings")
        self.assertEqual(status, 503)
        self.assertIn("--set-password", reply["error"])
        self.assertEqual(live.sign_in()[0], 400)

    def test_visitors_get_the_login_page(self):
        live = self.start(network=True, sign_in=False)
        host = "192.0.2.50:8765"
        status, _, body = live.request("GET", "/", host=host)
        self.assertEqual(status, 200)
        self.assertIn(b'id="signin"', body)
        self.assertNotIn(server.TOKEN.encode(), body)

    def test_sign_in_works_through_a_network_address(self):
        live = self.start(network=True, sign_in=False)
        body = json.dumps({"user": USER, "password": PASSWORD}).encode()
        status, response, _ = live.request("POST", "/login", body, {"X-Breezarr": "1"}, host="raspberrypi.local:8765")
        self.assertEqual(status, 200)
        self.assertTrue(response.getheader("Set-Cookie").startswith("breezarr_8765="))

    def test_other_names_are_refused_even_with_the_right_password(self):
        live = self.start(network=True, sign_in=False)
        body = json.dumps({"user": USER, "password": PASSWORD}).encode()
        status, response, _ = live.request("POST", "/login", body, {"X-Breezarr": "1"}, host="evil.example.com")
        self.assertEqual(status, 403)
        self.assertIsNone(response.getheader("Set-Cookie"))

    def test_signed_in_users_can_use_actions_from_a_network_address(self):
        live = self.start(network=True, sign_in=False)
        host = f"192.0.2.50:{live.port}"                  # the cookie belongs to the port the browser used
        self.assertEqual(live.sign_in(host=host)[0], 200)
        self.assertEqual(live.action("/settings", host=host)[0], 200)

    def test_every_page_carries_the_security_headers(self):
        live = self.start(network=True, sign_in=False)
        for path in ("/", "/login.js", "/style.css"):
            _, response, _ = live.request("GET", path)
            self.assertIn("default-src 'self'", response.getheader("Content-Security-Policy"), path)
            self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff", path)
            self.assertEqual(response.getheader("Referrer-Policy"), "no-referrer", path)


if __name__ == "__main__":
    unittest.main()


class RealProcess(unittest.TestCase):
    """The real command line, as the service on the Pi will run it."""

    def setUp(self):
        import subprocess
        import tempfile
        from pathlib import Path
        self.subprocess = subprocess
        self.data = tempfile.mkdtemp()
        self.env = dict(os.environ, BREEZARR_DATA=self.data)
        self.env.pop("PYTHONUNBUFFERED", None)       # as under systemd: output goes to a pipe and is held back unless Breezarr flushes it
        self.script = str(Path(__file__).resolve().parent.parent / "breezarr.py")

    def run_cli(self, *args, **options):
        return self.subprocess.run([sys.executable, self.script, *args], env=self.env, capture_output=True,
                                   text=True, timeout=30, **options)

    def test_listening_without_a_password_is_refused(self):
        done = self.run_cli("--listen", "--no-browser")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("--set-password", done.stderr)

    def test_set_password_then_serve_then_sign_in(self):
        import http.client
        import socket
        import time
        done = self.run_cli("--set-password", "--password-stdin", "--user", "pi", input="correct horse\n")
        self.assertEqual(done.returncode, 0, done.stderr)
        with socket.socket() as probe:                       # a free port
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        process = self.subprocess.Popen([sys.executable, self.script, "--listen", "--no-browser", "--port", str(port)],
                                        env=self.env, stdout=self.subprocess.PIPE, stderr=self.subprocess.PIPE, text=True)
        try:
            for _ in range(50):                              # wait for it to start
                try:
                    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                    connection.request("GET", "/")
                    break
                except OSError:
                    time.sleep(0.1)
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertIn(b'id="signin"', response.read())
            connection.close()
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            connection.request("POST", "/login", json.dumps({"user": "pi", "password": "correct horse"}),
                               {"X-Breezarr": "1"})
            self.assertEqual(connection.getresponse().status, 200)
        finally:
            process.terminate()
            out, err = process.communicate(timeout=10)
        self.assertIn("On your network", out)
        self.assertIn("signed in from", err)
        self.assertNotIn("correct horse", out + err)

    def test_clearing_the_password_is_reported(self):
        self.run_cli("--set-password", "--password-stdin", input="correct horse\n")
        done = self.run_cli("--clear-password")
        self.assertEqual(done.returncode, 0)
        self.assertIn("removed", done.stdout)
        self.assertFalse(list(__import__("pathlib").Path(self.data).glob("credentials.json")))

    def test_help_lists_the_network_options(self):
        done = self.run_cli("--help")
        for option in ("--listen", "--port", "--host", "--allow-host", "--set-password"):
            self.assertIn(option, done.stdout)
