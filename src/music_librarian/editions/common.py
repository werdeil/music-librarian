"""What the edition providers share: how they fail, how they are asked, what they answer."""
import threading
import time

import requests

from music_librarian.lyrics.common import USER_AGENT
from music_librarian.lyrics.matching import fold_name

TIMEOUT = 15
BUSY = (429, 503)   # the provider's rate limit: asked once more after the wait it names
BUSY_WAIT = (2.0, 10.0)   # the wait without a Retry-After, and the longest one taken
VARIOUS_ARTISTS = "Various Artists"
# The artist of a compilation on MusicBrainz, on Discogs, and in Apple's stores, in their languages
VARIOUS = frozenset(fold_name(name) for name in (
    "Various Artists", "Various", "VA", "Multi-interprètes", "Verschiedene Interpreten", "Varios Artistas",
    "Varios Intérpretes", "Artisti Vari", "Vários Artistas", "Diverse Artiesten"))


_TURNS = threading.Lock()
_LOCKS = {}


def is_various(name):
    return fold_name(name) in VARIOUS


class ProviderUnavailable(Exception):
    """A provider could not be reached, as opposed to having no edition to give."""


def _wait_asked(response):
    try:
        wait = float(response.headers.get("Retry-After", BUSY_WAIT[0]))
    except ValueError:
        wait = BUSY_WAIT[0]
    return min(max(wait, 0.0), BUSY_WAIT[1])


def _turn(last):
    """The lock of the provider `last` stands for: its interval holds across the dashboard's threads."""
    with _TURNS:
        return _LOCKS.setdefault(id(last), threading.Lock())


def _get(url, params, last, interval, headers):
    with _turn(last):
        delay = last[0] + interval - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        last[0] = time.monotonic()
    try:
        return requests.get(url, params=params, headers={"User-Agent": USER_AGENT, **(headers or {})},
                            timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise ProviderUnavailable(str(exc)) from exc


def get_json(url, params, last, interval, headers=None):
    """The JSON `url` answers with, None for what it does not know (400, 404), asked at most once
    every `interval` seconds, `last` holding when it last was ([monotonic time]), and once more
    when the provider says it is busy. Raises ProviderUnavailable."""
    r = _get(url, params, last, interval, headers)
    if r.status_code in BUSY:
        time.sleep(_wait_asked(r))
        r = _get(url, params, last, interval, headers)
    if r.status_code in (400, 404):
        return None
    if r.status_code != 200:
        raise ProviderUnavailable(f"HTTP {r.status_code}")
    try:
        return r.json()
    except ValueError as exc:
        raise ProviderUnavailable("not JSON") from exc


def release_type(primary, others=()):
    """The release type a provider's words give, as the album page offers it: a live, soundtrack or remix
    release as such, else album, ep or single; "" for none of them (a compilation is flagged instead)."""
    words = [w.strip().lower() for w in others if w]
    kind = next((w for w in words if w in ("live", "soundtrack", "remix")), (primary or "").strip().lower())
    return kind if kind in ("album", "ep", "single", "live", "soundtrack", "remix") else ""


def edition(url, exact=False, **found):
    """An edition as editions.look_up() lists them, its fields not `found` left blank."""
    blank = dict(title="", artist="", date="", country="", label="", catalog="", barcode="", tracks=None,
                 format="", genres=[], releasetype="")
    return {**blank, **{k: v for k, v in found.items() if v}, "url": url, "exact": exact}
