"""Test Connection: it saves what it tested (when asked to), never holds up other actions, and fails fast."""
import http.server
import json
import threading
import time
import unittest

from support import LiveServer, make_home, server  # noqa: F401  (support sets up the data folder first)

from breezarr import config, kodi, radarr  # noqa: E402


class FakeRadarr:
    """A pretend Radarr that accepts one API key. delay makes it slow, for the cancel tests."""

    def __init__(self, key="secret", delay=0):
        outer = self
        self.key, self.delay, self.requests = key, delay, 0

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.requests += 1
                time.sleep(outer.delay)
                if self.headers.get("X-Api-Key") != outer.key:
                    self.send_response(401)
                    self.end_headers()
                    return
                try:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'{"version": "5"}')
                except OSError:      # the page gave up waiting (Cancel) before we answered
                    pass

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class SavingWhatWasTested(unittest.TestCase):
    def setUp(self):
        config.forget()
        self.addCleanup(config.forget)
        self.radarr = FakeRadarr()
        self.addCleanup(self.radarr.close)
        self.live = LiveServer()
        self.addCleanup(self.live.close)
        self.home = make_home()

    def run_test(self, **params):
        body = {"source": "radarr", "url": self.radarr.url, "key": "secret", "home": str(self.home)}
        body.update(params)
        return self.live.action("/test", body)

    def test_a_good_test_with_remember_saves_the_settings(self):
        status, reply = self.run_test(remember=True)
        self.assertEqual((status, reply["ok"]), (200, True))
        saved = config.public_settings()
        self.assertEqual((saved["url"], saved["has_key"], saved["home"]), (self.radarr.url, True, str(self.home)))
        self.assertEqual(config.stored_key(self.radarr.url), "secret")

    def test_without_remember_nothing_is_saved(self):
        self.assertEqual(self.run_test(remember=False)[0], 200)
        self.assertEqual(config.public_settings()["url"], "")
        self.assertFalse(config.public_settings()["has_key"])

    def test_a_failed_test_saves_nothing(self):
        status, reply = self.run_test(remember=True, key="wrong")
        self.assertEqual(status, 400)
        self.assertIn("rejected the API key", reply["error"])
        self.assertFalse(config.public_settings()["has_key"])

    def test_testing_again_with_the_key_left_empty_uses_the_saved_one(self):
        self.run_test(remember=True)
        status, _ = self.run_test(remember=True, key="")
        self.assertEqual(status, 200)
        self.assertEqual(config.stored_key(self.radarr.url), "secret")

    def test_kodi_settings_are_saved_apart_from_radarr(self):
        self.run_test(remember=True)
        fake = FakeKodi()
        self.addCleanup(fake.close)
        status, _ = self.live.action("/test", {"source": "kodi", "url": fake.url, "user": "kodi", "key": "pw",
                                               "remember": True, "home": str(self.home)})
        self.assertEqual(status, 200)
        saved = config.public_settings()
        self.assertEqual((saved["kodi_url"], saved["kodi_user"], saved["kodi_has_key"]), (fake.url, "kodi", True))
        self.assertEqual(saved["url"], self.radarr.url)        # Radarr's saved address is still there
        self.assertEqual(saved["source"], "kodi")


class CancelledTestsSaveNothing(unittest.TestCase):
    """If the page hung up (Cancel) and the slow test then succeeds, the settings must not be saved behind its back."""

    def setUp(self):
        config.forget()
        self.addCleanup(config.forget)

    def start_test_then_hang_up(self, live, fake, hang_up):
        import http.client
        body = json.dumps({"source": "radarr", "url": fake.url, "key": "secret", "remember": True})
        connection = http.client.HTTPConnection("127.0.0.1", live.port, timeout=10)
        connection.request("POST", "/test", body, {"X-Token": server.TOKEN, "Host": f"127.0.0.1:{live.port}",
                                                   "Content-Type": "application/json"})
        time.sleep(0.3)                                   # the server is now waiting for the slow Radarr
        if hang_up:
            connection.close()
        else:
            self.assertEqual(connection.getresponse().status, 200)
        time.sleep(1.5)                                   # long enough for the slow Radarr to answer

    def test_hanging_up_before_the_answer_saves_nothing(self):
        live = LiveServer()
        self.addCleanup(live.close)
        slow = FakeRadarr(delay=1.0)
        self.addCleanup(slow.close)
        self.start_test_then_hang_up(live, slow, hang_up=True)
        self.assertGreaterEqual(slow.requests, 1)         # the test really did run to the end
        self.assertEqual(config.public_settings()["url"], "")

    def test_staying_until_the_answer_saves(self):
        live = LiveServer()
        self.addCleanup(live.close)
        slow = FakeRadarr(delay=1.0)
        self.addCleanup(slow.close)
        self.start_test_then_hang_up(live, slow, hang_up=False)
        self.assertEqual(config.public_settings()["url"], slow.url)

    def test_a_page_cannot_fake_the_waiting_check(self):
        live = LiveServer()
        self.addCleanup(live.close)
        fake = FakeRadarr()
        self.addCleanup(fake.close)
        status, _ = live.action("/test", {"source": "radarr", "url": fake.url, "key": "secret", "remember": True,
                                          "_waiting": False})
        self.assertEqual(status, 200)
        self.assertEqual(config.public_settings()["url"], fake.url)


class FakeKodi:
    def __init__(self):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"jsonrpc": "2.0", "id": 1, "result": "pong"}')

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class NotHoldingUpOthers(unittest.TestCase):
    """A slow test must not freeze the page: Cancel only helps if the server is free again straight away."""

    def test_a_test_runs_while_another_action_holds_the_lock(self):
        live = LiveServer()
        self.addCleanup(live.close)
        fake = FakeRadarr()
        self.addCleanup(fake.close)
        with server.lock:                                    # something else (a download, say) is busy
            started = time.time()
            status, _ = live.action("/test", {"source": "radarr", "url": fake.url, "key": "secret"})
        self.assertEqual(status, 200)
        self.assertLess(time.time() - started, 5)

    def test_other_actions_still_wait_for_each_other(self):
        self.assertNotIn("/search", server.UNLOCKED)
        self.assertNotIn("/import", server.UNLOCKED)
        self.assertEqual(server.UNLOCKED, {"/test"})

    def test_a_cancelled_test_leaves_the_server_free(self):
        live = LiveServer()
        self.addCleanup(live.close)
        slow = FakeRadarr(delay=1.5)
        self.addCleanup(slow.close)
        fast = FakeRadarr()
        self.addCleanup(fast.close)
        import http.client
        connection = http.client.HTTPConnection("127.0.0.1", live.port, timeout=10)      # the page starts a test ...
        connection.request("POST", "/test", json.dumps({"source": "radarr", "url": slow.url, "key": "secret"}),
                           {"X-Token": server.TOKEN, "Host": f"127.0.0.1:{live.port}"})
        connection.close()                                                               # ... and Cancel drops the request
        started = time.time()
        self.assertEqual(live.action("/test", {"source": "radarr", "url": fast.url, "key": "secret"})[0], 200)
        self.assertLess(time.time() - started, 1.2)           # no waiting for the slow one to finish


class FailingFast(unittest.TestCase):
    def test_nothing_listening_is_a_readable_message_at_once(self):
        started = time.time()
        with self.assertRaises(ValueError) as caught:
            radarr.test_connection("http://127.0.0.1:1", "key")
        self.assertIn("Could not reach Radarr", str(caught.exception))
        self.assertLess(time.time() - started, 5)

    def test_a_server_that_goes_quiet_gives_up_and_says_so(self):
        quiet = FakeRadarr(delay=3)
        self.addCleanup(quiet.close)
        original = radarr.TEST_TIMEOUT
        radarr.TEST_TIMEOUT = 0.5
        self.addCleanup(setattr, radarr, "TEST_TIMEOUT", original)
        started = time.time()
        with self.assertRaises(ValueError) as caught:
            radarr.test_connection(quiet.url, "secret")
        self.assertIn("Could not reach Radarr", str(caught.exception))      # not a bare "timed out"
        self.assertLess(time.time() - started, 2.5)

    def test_the_tests_have_a_short_timeout_but_real_work_keeps_the_long_one(self):
        self.assertLessEqual(radarr.TEST_TIMEOUT, 10)
        import inspect
        self.assertEqual(inspect.signature(radarr.get_json).parameters["timeout"].default, 30)
        self.assertEqual(inspect.signature(kodi.call).parameters["timeout"].default, 30)


if __name__ == "__main__":
    unittest.main()
