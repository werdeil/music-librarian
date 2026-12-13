"""iTunes Search API: the albums Apple sells, each an edition with its release date, as Apple Music
files it."""
import os
import re

from music_librarian.editions.common import edition as an_edition, get_json, is_various
from music_librarian.lyrics.matching import fold_name

SEARCH = "https://itunes.apple.com/search"
LOOKUP = "https://itunes.apple.com/lookup"
INTERVAL = 3.0   # Apple allows about 20 searches a minute per address
_last = [0.0]
# Apple's own suffixes on single and EP releases
_RELEASE_SUFFIX = re.compile(r"\s+-\s+(single|ep)$", re.IGNORECASE)


def country():
    return os.environ.get("ITUNES_COUNTRY", "").strip().lower() or "us"


def same_album(result, artist, album):
    """True when an iTunes album result is `album` by `artist`, Apple's single and EP suffixes aside."""
    title = _RELEASE_SUFFIX.sub("", result.get("collectionName") or "")
    return (fold_name(result.get("artistName")), fold_name(title)) == (fold_name(artist), fold_name(album))


def edition(result, exact=False):
    """The edition an iTunes album result stands for, as editions.look_up() lists them."""
    return an_edition(result.get("collectionViewUrl") or "", exact, title=result.get("collectionName"),
                      artist=result.get("artistName"), date=(result.get("releaseDate") or "")[:10],
                      country=country().upper(), label=result.get("copyright"),
                      tracks=result.get("trackCount"), format="Digital",
                      genres=[result["primaryGenreName"]] if result.get("primaryGenreName") else [],
                      releasetype=kind_of(result))


def kind_of(result):
    """The release type of an iTunes album result: its single or EP suffix, else an album."""
    suffix = _RELEASE_SUFFIX.search(result.get("collectionName") or "")
    return suffix.group(1).lower() if suffix else "album"


def _albums(answer):
    results = (answer or {}).get("results") or []
    return [r for r in results if r.get("collectionType") in ("Album", "Compilation")]


def search(term):
    """The album results of the store of $ITUNES_COUNTRY the search for `term` gives, any album near
    its words. Raises ProviderUnavailable."""
    return _albums(get_json(SEARCH, {"term": term, "entity": "album", "country": country(), "limit": 25},
                            _last, INTERVAL))


def fetch(album):
    """The editions of `album` ({"artist", "title", "barcode", "various"}) in the store of $ITUNES_COUNTRY:
    the one its barcode names, else those of its very artist and title, of Various Artists in the
    store's language for "various", the search giving any album near its words. Raises
    ProviderUnavailable."""
    if album.get("barcode"):
        found = _albums(get_json(LOOKUP, {"upc": album["barcode"], "country": country(), "entity": "album"},
                                 _last, INTERVAL))
        if found:
            return [edition(r, exact=True) for r in found]
    if not album.get("title") or not album.get("artist"):
        return []
    various = album.get("various")
    term = album["title"] if various else f"{album['artist']} {album['title']}"
    return [edition(r) for r in search(term)
            if same_album(r, r.get("artistName") if various else album["artist"], album["title"])
            and (not various or is_various(r.get("artistName")))]
