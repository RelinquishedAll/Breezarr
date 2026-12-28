"""Read the movie library from Radarr. This program only ever reads from Radarr."""
import json
import re
import urllib.error
import urllib.request


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the API key to wherever it points, so refuse it."""

    def redirect_request(self, *args, **kwargs):
        return None


def clean_url(text):
    url = (text or "").strip().rstrip("/")
    if url and not re.match(r"https?://", url):
        url = "http://" + url
    return url


def movies_with_files(url, key):
    request = urllib.request.Request(url + "/api/v3/movie", headers={"X-Api-Key": key})
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=30) as response:
            movies = json.load(response)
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
    return [m for m in movies if m.get("hasFile")]
