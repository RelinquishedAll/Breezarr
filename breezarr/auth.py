"""Signing in, for when Breezarr listens on the network.

On your own computer there is no login: only you can reach the page. Once Breezarr listens on the network
(a Raspberry Pi, say), anyone on the network could press its buttons, so it asks for a username and password
that you set once on that device (python3 breezarr.py --set-password).

What is stored: the user name and a salted, deliberately slow hash of the password in a file only your user
can read. The password itself is never stored. Signed-in browsers hold a random session cookie; the server
remembers them in memory only, so restarting Breezarr signs everyone out.
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import sys
import threading
import time

from . import config

MIN_PASSWORD = 8
SESSION_SECONDS = 30 * 24 * 3600     # a browser stays signed in this long after its last visit
MAX_SESSIONS = 50                    # a bound on memory, however many times someone signs in
ATTEMPTS = 5                         # wrong guesses allowed per address ...
WINDOW = 15 * 60                     # ... within this many seconds, after which that address must wait
FILE = "credentials.json"


# ---- passwords ---------------------------------------------------------------

def _b64(raw):
    return base64.b64encode(raw).decode()


def hash_password(password):
    """A string that can check a password later but not reveal it. scrypt where Python has it, else PBKDF2."""
    salt = os.urandom(16)
    if hasattr(hashlib, "scrypt"):
        n, r, p = 2 ** 14, 8, 1          # about 16 MB and a fraction of a second, even on a Raspberry Pi
        digest = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32)
        return f"scrypt${n}${r}${p}${_b64(salt)}${_b64(digest)}"
    rounds = 600_000
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, rounds)
    return f"pbkdf2${rounds}${_b64(salt)}${_b64(digest)}"


def verify_password(password, stored):
    """True if the password matches a string made by hash_password. Anything malformed simply fails."""
    try:
        kind, *numbers, salt, digest = stored.split("$")
        salt, digest = base64.b64decode(salt), base64.b64decode(digest)
        if kind == "scrypt":
            n, r, p = (int(x) for x in numbers)
            attempt = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=len(digest))
        elif kind == "pbkdf2":
            attempt = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, int(numbers[0]), len(digest))
        else:
            return False
        return hmac.compare_digest(attempt, digest)
    except (ValueError, TypeError, AttributeError, MemoryError):
        return False


_DUMMY = []   # a hash to check against when the user name is wrong, so a wrong name takes as long as a wrong password


def _dummy():
    if not _DUMMY:
        _DUMMY.append(hash_password("not-a-real-password"))
    return _DUMMY[0]


# ---- the stored login --------------------------------------------------------

def credentials():
    """The saved login as {"user", "hash", "epoch"}, or None if no password has been set."""
    try:
        saved = json.loads((config.data_dir() / FILE).read_text(encoding="utf-8"))
        if saved["user"] and saved["hash"]:
            return {"user": saved["user"], "hash": saved["hash"], "epoch": saved.get("epoch", "")}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def problem_with(user, password):
    """Why this user name and password cannot be used, or "" if they are fine."""
    if not user or len(user) > 64 or any(ord(c) < 32 for c in user):
        return "The username must be 1 to 64 characters."
    if len(password) < MIN_PASSWORD:
        return f"Use a password of at least {MIN_PASSWORD} characters."
    if len(password) > 256:
        return "The password is too long (256 characters at most)."
    if password.casefold() == user.casefold():
        return "The password must not be the same as the username."
    return ""


def set_credentials(user, password):
    """Save a new login. The epoch changes every time, which signs out every browser that was signed in."""
    user = user.strip()
    problem = problem_with(user, password)
    if problem:
        raise ValueError(problem)
    saved = {"user": user, "hash": hash_password(password), "epoch": secrets.token_hex(8)}
    config.write_private(config.data_dir() / FILE, json.dumps(saved))


def clear_credentials():
    """Remove the login (back to open access, which a run on the network then refuses to allow)."""
    (config.data_dir() / FILE).unlink(missing_ok=True)


def check(user, password):
    """The saved login if this user name and password are right, else None. Takes the same time either way."""
    saved = credentials()
    if not saved:
        return None
    name_ok = hmac.compare_digest((user or "").strip().casefold().encode(), saved["user"].casefold().encode())
    password_ok = verify_password(password or "", saved["hash"] if name_ok else _dummy())
    return saved if name_ok and password_ok else None


# ---- who is signed in ----------------------------------------------------------

class Sessions:
    """Signed-in browsers, by the random value in their cookie. Kept in memory only."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.items = {}                 # cookie value -> (user, epoch, expires)
        self.lock = threading.Lock()

    def start(self, saved):
        """Sign a browser in; returns the value for its cookie."""
        with self.lock:
            now = self.clock()
            for cookie in [c for c, (_, _, expires) in self.items.items() if expires < now]:
                del self.items[cookie]
            while len(self.items) >= MAX_SESSIONS:       # forget the one that expires first
                del self.items[min(self.items, key=lambda c: self.items[c][2])]
            cookie = secrets.token_urlsafe(32)
            self.items[cookie] = (saved["user"], saved["epoch"], now + SESSION_SECONDS)
            return cookie

    def user(self, cookie, saved):
        """The user name if this cookie is a live session for the current login, else None. A visit renews it."""
        with self.lock:
            entry = self.items.get(cookie or "")
            if not entry or not saved:
                return None
            user, epoch, expires = entry
            now = self.clock()
            if expires < now or epoch != saved["epoch"] or user != saved["user"]:   # expired, or the login changed
                del self.items[cookie]
                return None
            self.items[cookie] = (user, epoch, now + SESSION_SECONDS)
            return user

    def end(self, cookie):
        """Sign a browser out."""
        with self.lock:
            self.items.pop(cookie or "", None)


class Limiter:
    """Slows down guessing: an address that gets the password wrong too often must wait."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.failures = {}              # address -> times of recent wrong guesses
        self.lock = threading.Lock()

    def _recent(self, address):
        cutoff = self.clock() - WINDOW
        kept = [t for t in self.failures.get(address, []) if t > cutoff]
        if kept:
            self.failures[address] = kept
        else:
            self.failures.pop(address, None)
        return kept

    def wait(self, address):
        """Seconds this address must still wait before it may try again (0 if it may try now)."""
        with self.lock:
            recent = self._recent(address)
            if len(recent) < ATTEMPTS:
                return 0
            return max(1, int(recent[0] + WINDOW - self.clock()) + 1)

    def failed(self, address):
        """Note a wrong guess."""
        with self.lock:
            if len(self.failures) > 1000:       # a bound on memory: drop the addresses with nothing recent
                for other in list(self.failures):
                    self._recent(other)
            self.failures.setdefault(address, []).append(self.clock())

    def succeeded(self, address):
        """A right guess clears the record."""
        with self.lock:
            self.failures.pop(address, None)


# ---- the command line: python3 breezarr.py --set-password ----------------------------

def ask(argv):
    """Ask for a user name and password on the terminal (or read the password from standard input with
    --password-stdin, for scripts) and save them. Returns the exit code."""
    import getpass
    flag = lambda name: argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else None
    saved = credentials()
    default = flag("--user") or (saved["user"] if saved else "admin")
    try:
        if "--password-stdin" in argv:
            user, password = default, sys.stdin.readline().rstrip("\r\n")
        else:
            user = input(f"Username [{default}]: ").strip() or default
            password = getpass.getpass("Password: ")
            if password != getpass.getpass("Repeat password: "):
                print("Breezarr: the two passwords are not the same. Nothing was changed.", file=sys.stderr)
                return 1
        set_credentials(user, password)
    except ValueError as e:
        print(f"Breezarr: {e} Nothing was changed.", file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\nBreezarr: cancelled. Nothing was changed.", file=sys.stderr)
        return 1
    print(f"Breezarr: saved. Sign in as '{user}'. Anyone already signed in has been signed out.")
    return 0
