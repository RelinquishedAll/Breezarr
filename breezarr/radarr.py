"""Read the movie library from Radarr. This program only ever reads from Radarr."""
import json
import re
import urllib.error
import urllib.request


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the API key to wherever it points, so refuse it."""

    def redirect_request(self, *args, **kwargs):
        """Never follow the redirect."""
        return None


def clean_url(text):
    """Tidy the typed Radarr address: trim spaces and slashes, add http:// if no scheme is given."""
    url = (text or "").strip().rstrip("/")
    if url and not re.match(r"https?://", url):
        url = "http://" + url
    return url


def get_json(url, key, path, timeout=30):
    """GET one Radarr API path and return the decoded JSON. Raises ValueError with a readable message on failure."""
    request = urllib.request.Request(url + path, headers={"X-Api-Key": key})
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise ValueError("Radarr rejected the API key.")
        if 300 <= e.code < 400:
            raise ValueError("Radarr redirected the request. Use the final address, including any /radarr suffix.")
        raise ValueError(f"Radarr returned HTTP {e.code}.")
    except urllib.error.URLError as e:
        raise ValueError(f"Could not reach Radarr: {e.reason}")
    except json.JSONDecodeError:
        raise ValueError("That address did not return Radarr data. Check the port and URL base.")
    except OSError as e:     # for example a reply that stops halfway: "timed out"
        raise ValueError(f"Could not reach Radarr: {e}")


TEST_TIMEOUT = 10    # seconds. A test that takes longer than this is not going to work, and the person is waiting


def test_connection(url, key):
    """Check that Radarr answers and accepts the key, without reading the library."""
    get_json(url, key, "/api/v3/system/status", TEST_TIMEOUT)


def movies_with_files(url, key):
    """All movies in Radarr that have a file on disk. Raises ValueError with a readable message on failure."""
    return [m for m in get_json(url, key, "/api/v3/movie") if m.get("hasFile")]
