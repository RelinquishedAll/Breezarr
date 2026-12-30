"""Helpers shared by the test files: a private data folder, a throwaway HTFanControl folder, a live server."""
import http.client
import json
import os
import sys
import tempfile
import threading
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("BREEZARR_DATA", tempfile.mkdtemp())  # never touch real settings

from breezarr import auth, server  # noqa: E402

TRACK = b"00:00:01.000,ECO\n"
USER, PASSWORD = "Admin", "correct horse battery"


def make_home(root=None):
    """A folder that looks like an HTFanControl install (the Linux program name, as on a Raspberry Pi)."""
    home = Path(root or tempfile.mkdtemp()) / "HTFanControl"
    (home / "Import").mkdir(parents=True)
    (home / "windtracks").mkdir()
    (home / "HTFanControl").write_bytes(b"")
    return home


class LiveServer:
    """Runs the real request handler on a free port, for tests that go through HTTP.

    network=True is a run on the network: it needs a password, so one is set, and sign_in() gets a cookie
    (kept and sent with every later request). login=True does the same for a run on this computer."""

    def __init__(self, network=False, login=False, sign_in=True):
        self.cookie = ""
        self.log = []                                       # what the server would have printed to the console
        self.quiet = mock.patch.object(server.Handler, "say", lambda handler, text: self.log.append(text))
        self.quiet.start()
        server.SESSIONS, server.LIMITER = auth.Sessions(), auth.Limiter()      # nobody signed in, nobody locked out
        server.RUN.update(network=network, desktop=not network, allow_hosts=[], own_names=[])
        if network or login:
            auth.set_credentials(USER, PASSWORD)
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        if (network or login) and sign_in:
            self.sign_in()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.quiet.stop()
        auth.clear_credentials()
        server.RUN.update(network=False, desktop=True, allow_hosts=[], own_names=[])

    def request(self, method, path, body=None, headers=None, host=None):
        """One HTTP request; returns (status, response, body bytes). The session cookie is sent if we have one."""
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        sent = dict(headers or {})
        sent["Host"] = host or f"127.0.0.1:{self.port}"
        if self.cookie:
            sent.setdefault("Cookie", self.cookie)
        connection.request(method, path, body=body, headers=sent)
        response = connection.getresponse()
        data = response.read()
        result = (response.status, response, data)
        connection.close()
        return result

    def sign_in(self, user=USER, password=PASSWORD, host=None):
        """Sign in through the login endpoint. Returns (status, parsed JSON); keeps the cookie on success."""
        status, response, data = self.request("POST", "/login", json.dumps({"user": user, "password": password}).encode(),
                                              {"X-Breezarr": "1", "Content-Type": "application/json", "Cookie": ""}, host)
        cookie = response.getheader("Set-Cookie")
        if status == 200 and cookie:
            self.cookie = cookie.split(";")[0]
        return status, json.loads(data or b"{}")

    def action(self, path, params=None, host=None):
        """POST a JSON action with the page's token. Returns (status, parsed JSON)."""
        status, _, data = self.request("POST", path, json.dumps(params or {}).encode(),
                                       {"X-Token": server.TOKEN, "Content-Type": "application/json"}, host)
        return status, json.loads(data or b"{}")
