"""A sharper cover of an album looked up online, by hand only, from the dashboard's cover review:
MusicBrainz (the Cover Art Archive's front of the release group), iTunes, Deezer and, with its token,
Discogs asked at once, the largest image of a release whose artist and title match kept, once shrunk to
MAX_SIDE. Nothing is written."""
import difflib
import logging
import re
import tempfile
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

import requests

from music_librarian.deezer.client import Client, DeezerError
from music_librarian.editions import discogs, itunes, musicbrainz
from music_librarian.editions.common import TIMEOUT, VARIOUS_ARTISTS, ProviderUnavailable, is_various
from music_librarian.lyrics.common import USER_AGENT
from music_librarian.media import artwork, tool

log = logging.getLogger(__name__)

SOURCES = ("musicbrainz", "itunes", "deezer", "discogs")
NAMES = {"musicbrainz": "MusicBrainz", "itunes": "iTunes", "deezer": "Deezer", "discogs": "Discogs"}
LIKE = 0.88
MAX_SIDE = 2000
TRIED = 3   # matching releases of a source whose image is fetched, the likest first
MAX_IMAGE = 32 * 1024 ** 2
CAA = "https://coverartarchive.org/release-group/{}/"
# the 1200 px thumbnail before the original, a scan that can weigh tens of MB
CAA_SIZES = ("front-1200", "front")
LATE = frozenset({"musicbrainz", "discogs"})   # waited for only while the others give nothing to show
DEEZER_SEARCH = "https://api.deezer.com/search/album"
# artworkUrl100's size swapped for the original, then for the largest sizes the store renders
ITUNES_SIZES = ("100000x100000-999", "1200x1200bb", "600x600bb")
NOISE = frozenset("ep single album remaster remastered deluxe edition version bonus disc cd vol volume the"
                  .split())
_BRACKETS = re.compile(r"\([^)]*\)|\[[^\]]*\]")
_NOT_WORD = re.compile(r"[\W_]+")
_NUMBER = re.compile(r"\d+")
# Discogs numbers its homonyms, "Prince (2)", and stars a name credited otherwise, "Prince*"
_DISCOGS_MARK = re.compile(r"(\s\(\d+\)|\*)+$")


def sources():
    """The sources a lookup asks: Discogs only with its token."""
    return tuple(s for s in SOURCES if s != "discogs" or discogs.token())


def _bare(text):
    text = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(c for c in text if not unicodedata.combining(c)).casefold()


def normalized(name):
    """`name` as compared: without accents, lower case, bracketed parts and noise words, & as and,
    punctuation as spaces."""
    text = _NOT_WORD.sub(" ", _BRACKETS.sub(" ", _bare(name)).replace("&", " and "))
    return " ".join(w for w in text.split() if w not in NOISE)


def folded(name):
    """`name` without what an exact match may differ by: case, accents and spaces."""
    return "".join(_bare(name).split())


def likeness(wanted, found):
    """How alike two names are once normalized, 0 when their numbers differ."""
    a, b = normalized(wanted) or folded(wanted), normalized(found) or folded(found)
    if _NUMBER.findall(a) != _NUMBER.findall(b):
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def distinctive(title):
    """Whether a title alone may name an album: two words and ten characters at least, normalized."""
    words = normalized(title)
    return len(words.split()) >= 2 and len(words) >= 10


@dataclass
class Release:
    """A release a source lists: its artist and title as the source names them, the URLs of its
    cover, the preferred first."""
    artist: str
    title: str
    urls: tuple


@dataclass
class Candidate:  # pylint: disable=too-many-instance-attributes  # one per thing the review shows
    source: str
    artist: str
    title: str
    exact: bool   # the names differ from the album's by case, accents and spaces at most
    url: str
    data: bytes = field(repr=False, default=b"")
    width: int = 0
    height: int = 0
    key: str = ""   # the release's first cover URL, which a later lookup can be told to skip

    @property
    def side(self):
        return min(self.width, self.height)


@dataclass
class Found:
    """What a lookup found: the sharper `candidate` or None, the largest side found that was not
    sharper, the sources that did not answer, and whether only the title was searched."""
    candidate: Candidate | None = None
    largest: int | None = None
    unreachable: list = field(default_factory=list)
    title_only: bool = False


def matching(album, release, title_only):
    """(how alike, exact) of a release to `album`, None when it is not taken: artist and title alike
    enough, or by title alone, the same once normalized, and distinctive unless `album` has no artist."""
    names = lambda found: (folded(found["artist"]), folded(found["title"]))
    exact = names(vars(release)) == names(album)
    if title_only:
        compared = lambda title: normalized(title) or folded(title)
        same = (not album["artist"] or distinctive(album["title"])) \
            and compared(release.title) == compared(album["title"])
        return (1.0, exact) if same else None
    artist, title = likeness(album["artist"], release.artist), likeness(album["title"], release.title)
    return ((artist + title) / 2, exact) if artist >= LIKE and title >= LIKE else None


def _musicbrainz(album, title_only):
    found = []
    if album.get("mbid") and not title_only:
        release = musicbrainz.get(f"release/{album['mbid']}", {"inc": "release-groups artist-credits"})
        group = (release or {}).get("release-group") or {}
        if group.get("id"):
            found.append(group | {"artist-credit": release.get("artist-credit")})
    query = f"releasegroup:{musicbrainz.phrase(album['title'])}"
    if not title_only:
        query += f" AND artist:{musicbrainz.phrase(album['artist'])}"
    searched = musicbrainz.get("release-group", {"query": query, "limit": 25}) or {}
    found += searched.get("release-groups") or []
    credited = lambda g: "".join(c.get("name", "") + c.get("joinphrase", "")
                                 for c in g.get("artist-credit") or [])
    groups = {}
    for group in found:
        if group.get("id"):
            groups.setdefault(group["id"], group)
    return [Release(credited(g), g.get("title") or "", tuple(CAA.format(i) + size for size in CAA_SIZES))
            for i, g in groups.items()]


def itunes_urls(artwork_url):
    """The URLs of an iTunes cover, its original first, from its artworkUrl100."""
    if "100x100bb" not in artwork_url:
        return (artwork_url,) if artwork_url else ()
    return tuple(artwork_url.replace("100x100bb", size) for size in ITUNES_SIZES)


def _itunes(album, title_only):
    term = album["title"] if title_only else f"{album['artist']} {album['title']}"
    return [Release(r.get("artistName") or "", r.get("collectionName") or "",
                    itunes_urls(r.get("artworkUrl100") or "")) for r in itunes.search(term)]


def _quoted(text):
    return '"' + text.replace('"', " ") + '"'


def _deezer(album, title_only):
    query = f"album:{_quoted(album['title'])}"
    if not title_only:
        query = f"artist:{_quoted(album['artist'])} {query}"
    try:
        r = Client("").get(DEEZER_SEARCH, cookie=False, params={"q": query, "limit": 25})
        answer = r.json() if r.status_code == 200 else None
    except (DeezerError, ValueError) as exc:
        raise ProviderUnavailable(str(exc)) from exc
    if not isinstance(answer, dict) or "error" in answer:
        raise ProviderUnavailable("no answer" if answer is None else str(answer.get("error")))
    return [Release((a.get("artist") or {}).get("name") or "", a.get("title") or "",
                    tuple(u for u in (a.get("cover_xl"), a.get("cover_big")) if u))
            for a in answer.get("data") or []]


def _discogs_release(artist, title, url):
    artist = _DISCOGS_MARK.sub("", artist.strip())
    # a release without an image names a spacer.gif
    urls = (url,) if url and not url.endswith(".gif") else ()
    return Release(VARIOUS_ARTISTS if is_various(artist) else artist, title, urls)


def _discogs(album, title_only):
    found, held = [], "" if title_only else str(album.get("discogs") or "")
    release = discogs.read_release(held) if held else None
    if release:
        images = sorted(release.get("images") or [], key=lambda i: i.get("type") != "primary")
        credited = " & ".join(_DISCOGS_MARK.sub("", a.get("name") or "")
                              for a in release.get("artists") or [])
        found.append(_discogs_release(credited, release.get("title") or "",
                                      images[0].get("uri") if images else ""))
    params = {"release_title": album["title"]}
    if not title_only and not is_various(album["artist"]):
        params["artist"] = album["artist"]
    for result in discogs.search(params):
        if not release or str(result.get("id")) != held:
            artist, _, title = (result.get("title") or "").partition(" - ")
            found.append(_discogs_release(artist, title, result.get("cover_image")))
    return found


SEARCHES = {"musicbrainz": _musicbrainz, "itunes": _itunes, "deezer": _deezer, "discogs": _discogs}


class NoCover(Exception):
    """The Cover Art Archive holds no cover of a release group, of any size."""


def download(source, url):
    """The image `url` holds, None when it holds none or cannot be fetched. Raises NoCover."""
    try:
        if source == "deezer":
            r = Client("").get(url, cookie=False, stream=True)
        else:
            r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, stream=True)
        # an image missing at archive.org, where it redirects, is another matter: its other size may exist
        if source == "musicbrainz" and r.status_code == 404 and r.url == url:
            raise NoCover(url)
        if r.status_code != 200:
            return None
        data = b""
        for chunk in r.iter_content(1024 * 1024):
            data += chunk
            if len(data) > MAX_IMAGE:
                return None
    except (requests.RequestException, DeezerError) as exc:
        log.warning("covers: %s unreachable (%s)", url, exc)
        return None
    return data if artwork.image_size(data) else None


def shrunk(data):
    """(JPEG bytes, artwork.image_size() of them) of an image, its larger side brought down to
    MAX_SIDE with ffmpeg. Raises artwork.NotAnImage."""
    jpeg, dims = artwork.as_jpeg(data)
    _, width, height = dims
    if max(width, height) <= MAX_SIDE:
        return jpeg, dims
    ratio = MAX_SIDE / max(width, height)
    size = f"{max(1, round(width * ratio))}:{max(1, round(height * ratio))}"
    with tempfile.TemporaryDirectory() as work:
        source, target = Path(work) / "image.jpg", Path(work) / "cover.jpg"
        source.write_bytes(jpeg)
        done = tool.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(source), "-vf",
                         f"scale={size}:flags=lanczos", "-frames:v", "1", "-pix_fmt", "yuvj420p", "-q:v", "2",
                         str(target)], tool.PROBE_SECONDS)
        out = target.read_bytes() if done.returncode == 0 and target.exists() else b""
    dims = artwork.image_size(out)
    if not dims:
        raise artwork.NotAnImage(done.stderr.strip() or "not shrunk")
    return out, dims


def _candidate(source, album, title_only, skip):
    """The Candidate of the likest releases of `source` whose cover could be fetched, those whose key
    is in `skip` left out, None for none; raises ProviderUnavailable."""
    scored = [(score, release) for release in SEARCHES[source](album, title_only)
              if release.urls and release.urls[0] not in skip
              and (score := matching(album, release, title_only))]
    scored.sort(key=lambda pair: (not pair[0][1], -pair[0][0]))
    for (_, exact), release in scored[:TRIED]:
        for url in release.urls:
            try:
                data = download(source, url)
            except NoCover:
                break
            if data is None:
                continue
            try:
                jpeg, (_, width, height) = shrunk(data)
            except (artwork.NotAnImage, OSError):
                continue
            return Candidate(source, release.artist, release.title, exact, url, jpeg, width, height,
                             release.urls[0])
    return None


def _round(album, side, title_only, skip, told):
    """(the Candidates, the sources that did not answer) of one search of every source, ended once
    those of LATE alone are to answer and a cover is above `side`, and not a small one."""
    asked, found, unreachable = sources(), {}, []
    waiting = list(asked)
    told(title_only, len(asked), asked)
    pool = ThreadPoolExecutor(len(asked))
    try:
        answers = {pool.submit(_candidate, source, album, title_only, skip): source for source in asked}
        for answer in as_completed(answers):
            source = answers[answer]
            waiting.remove(source)
            told(title_only, len(asked), tuple(waiting))
            try:
                candidate = answer.result()
            except ProviderUnavailable as exc:
                log.warning("covers: %s unreachable (%s)", source, exc)
                unreachable.append(source)
            else:
                if candidate:
                    found[source] = candidate
            largest = max((c.side for c in found.values()), default=0)
            if LATE.issuperset(waiting) and largest > side and largest >= artwork.SMALL:
                break
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return [found[s] for s in asked if s in found], [s for s in asked if s in unreachable]


def look_up(album, side, skip=frozenset(), told=lambda title_only, asked, waiting: None):
    """What the sources find of a cover of `album` ({"artist", "title", "mbid", "discogs"}, as
    editions.album_of() gives it) sharper than its own, whose smaller side is `side` px: the largest
    image of its artist and title, the sources of LATE left out when the others have one, else, by its
    title alone when that title is distinctive, kept when its smaller side, once shrunk, is above `side`;
    the releases of the candidate keys in `skip` left out. Without an artist, any title is searched
    alone. `told` is called as the sources answer: whether the title is searched alone, the number of
    sources asked, those still to answer."""
    if not album.get("title"):
        return Found()
    if not album.get("artist"):
        found, unreachable, title_only = [], [], True
    else:
        found, unreachable = _round(album, side, False, skip, told)
        title_only = not found and distinctive(album["title"])
    if title_only:
        found, missed = _round(album, side, True, skip, told)
        unreachable += [s for s in missed if s not in unreachable]
    best = max(found, key=lambda c: (c.side, c.exact), default=None)
    if best is not None and best.side > side:
        return Found(best, None, unreachable, title_only)
    return Found(None, best.side if best else None, unreachable, title_only)
