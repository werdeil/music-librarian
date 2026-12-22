"""The library as the dashboard browses and edits it.

The album list comes from the metadata cache, never from a walk of the library, and is built
in the background (Refreshed); an album's page reads its tracks' fields from the files
themselves, the values an edit is then checked against by tag (seen).
"""
import json
import os
import threading
import time
import traceback
from bisect import bisect_right
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field as dataclass_field, replace
from pathlib import Path

from music_librarian import dates, releasetypes, repeats
from music_librarian.core.files import AUDIO_EXT, is_junk, relative
from music_librarian.dedupe import FIELDS as CREDIT_FIELDS
from music_librarian.lyrics import INSTRUMENTAL, awaited, is_instrumental
from music_librarian.media import artwork, fields, metadata_cache
from music_librarian.media.metadata_cache import MetadataCache
from music_librarian.physical import marks
from music_librarian.split import guests
from music_librarian.split.rules import names_of, title_guests
from music_librarian.web import query
from music_librarian.web.common import ByBuild
from music_librarian.web.query import fold

ALBUM_FIELDS = ("albumartist", "album", "year", "genre", "disctotal", "compilation", "releasetype")
REQUIRED = ("disctotal",)   # the album fields every track must hold, as must its disc number
TRACK_FIELDS = ("disc", "track", "title", "artist", "composer", "grouping")
PAGE = 60
TRACK_PAGE = 100
PATIENCE = 1.0
REBUILD_EVERY = 60
REPORT_EVERY = 200
WARM_KEPT = 8   # albums read ahead that are taken as still in the system's cache
DURATION_EDGES = (120, 180, 240, 300, 420, 600)   # seconds: <2, 2-3, 3-4, 4-5, 5-7, 7-10, >=10 minutes
TOP = 5

_building = threading.local()
_one_build = threading.Lock()


@dataclass
class Album:  # pylint: disable=too-many-instance-attributes  # one per column the lists show
    folder: str   # relative to the root
    artist: str
    title: str
    tracks: int
    without_lyrics: int = 0   # neither instrumental nor awaited
    compilation: bool = False
    repeated: int = 0   # tracks with a field holding a value twice or several values
    year: str = ""
    changed: float = 0  # the folder's mtime: when a track was last added, removed or renamed in it
    awaited: int = 0
    mixed: tuple = ()   # the album fields whose tracks differ
    dates: tuple = ()   # what is wrong with its tracks' years, as dates.problems() tells
    physical: bool = False   # every track holds the marker of physical
    feat: int = 0   # tracks whose title names a guest after a feat. that the artist does not
    discs: int = 1   # the disc numbers its tracks hold, one for a track without any
    cover_side: int | None = None   # px: the smaller side of its smallest cover, folder.jpg or embedded
    untyped: int = 0   # tracks without a release type
    types: tuple = ()   # the release types its tracks hold


SORTS = {
    "artist": None,   # the index's own order
    "title": lambda a: (fold(a.title or a.folder), fold(a.artist), a.folder),
    "year": lambda a: (not a.year[:4].isdigit(), -int(a.year[:4]) if a.year[:4].isdigit() else 0,
                       fold(a.artist), fold(a.title)),
    "recent": lambda a: (-a.changed, a.folder),
    "cover": lambda a: (a.cover_side is None, a.cover_side or 0, fold(a.artist), fold(a.title), a.folder),
}
VIEWS = ("albums", "tracks", "artists")


@dataclass
class Catalog:
    albums: list   # of Album, in the index's order
    tracks: list   # of query.Track, album by album in that order, then by disc and number
    bare: list = dataclass_field(default_factory=list)      # (Track, metadata) of those without lyrics
    awaited: dict = dataclass_field(default_factory=dict)   # {folder: names of its tracks awaited}
    started: float = 0.0   # time.monotonic() when its build started
    counted: dict = dataclass_field(default_factory=dict)   # {view: preset_counts() of every track}
    credited: dict | None = None   # artists_of() every track, once asked
    featured: list = dataclass_field(default_factory=list)   # (Track, artist, title) of those flagged feat

    def artists(self):
        if self.credited is None:
            self.credited = artists_of(self.tracks)
        return self.credited

    def album(self, folder):
        return next((a for a in self.albums if a.folder == folder), None)

    def unsorted(self, folder):
        """{file name: metadata} of the folder's tracks without lyrics not awaited."""
        held = self.awaited.get(folder, set())
        return {t.name: meta for t, meta in self.bare if t.folder == folder and t.name not in held}


def with_awaited(catalog, marked):
    """The catalog with its tracks without lyrics that `marked` (an awaited.Awaited) holds flagged
    awaited, and left out of their album's count of tracks without lyrics."""
    held = {id(t): t for t, meta in catalog.bare if marked.holds(meta)}
    names, flagged = defaultdict(set), {}
    for t in held.values():
        names[t.folder].add(t.name)
        flagged[id(t)] = replace(t, flags=t.flags | {"awaited"})
    albums = [replace(a, without_lyrics=a.without_lyrics - len(names[a.folder]), awaited=len(names[a.folder]))
              if a.folder in names else a for a in catalog.albums]
    tracks = [flagged.get(id(t), t) for t in catalog.tracks] if flagged else catalog.tracks
    return replace(catalog, albums=albums, tracks=tracks, awaited=dict(names), counted={})


def with_kept_guests(catalog, kept):
    """The catalog with its tracks flagged feat that `kept` (a guests.Kept) holds no longer flagged,
    and left out of their album's count."""
    held = {(t.folder, t.name) for t, artist, title in catalog.featured if kept.holds(artist, title)}
    if not held:
        return catalog
    per_folder = Counter(folder for folder, _ in held)
    albums = [replace(a, feat=a.feat - per_folder[a.folder]) if a.folder in per_folder else a
              for a in catalog.albums]
    tracks = [replace(t, flags=t.flags - {"feat"}) if (t.folder, t.name) in held else t
              for t in catalog.tracks]
    return replace(catalog, albums=albums, tracks=tracks, counted={})


def with_reread(catalog, reread):
    """The catalog with the albums of `reread` ({folder: {Album field: value}}) holding those values."""
    if not reread:
        return catalog
    albums = [replace(a, **reread[a.folder]) if a.folder in reread else a for a in catalog.albums]
    return replace(catalog, albums=albums)


def with_settled(catalog, settled):
    """The catalog with the albums of `settled` counting no track without lyrics."""
    if not settled:
        return catalog
    albums = [replace(a, without_lyrics=0) if a.folder in settled else a for a in catalog.albums]
    return replace(catalog, albums=albums)


@dataclass
class Found:
    albums: list    # the albums holding a track kept, sorted
    tracks: list    # the tracks kept, in the albums' order
    matched: dict   # {folder: tracks kept in it}, empty for a library neither searched nor filtered
    counts: dict    # {preset or "all": the albums, or tracks in the track list, kept of those the words keep}


def find(catalog, words, search, sort, view):
    """What the library shows for the words of the search box, a query.Search, a key of SORTS and
    a view of VIEWS: a track is kept when its own text holds every word and the search keeps it,
    an album when it holds a track kept."""
    words = fold(words).split()
    searched = [t for t in catalog.tracks if all(w in t.text for w in words)] if words else catalog.tracks
    tracks = [t for t in searched if search.keeps(t)] if search.conditions else list(searched)
    filtered = bool(words or search.conditions)
    matched = Counter(t.folder for t in tracks) if filtered else {}
    albums = [a for a in catalog.albums if a.folder in matched] if filtered else list(catalog.albums)
    if SORTS.get(sort):
        albums = sorted(albums, key=SORTS[sort])
        order = {a.folder: i for i, a in enumerate(albums)}
        tracks = sorted(tracks, key=lambda t: order[t.folder])
    if words:
        counts = preset_counts(searched, view)
    else:
        counts = catalog.counted.get(view) or catalog.counted.setdefault(view, preset_counts(searched, view))
    return Found(albums, tracks, matched, counts)


def preset_counts(tracks, view):
    """{preset or "all": the albums, or tracks in the track list, of `tracks` it keeps}."""
    kept_tracks, kept_albums = Counter(), defaultdict(set)
    for t in tracks:
        for name in t.presets:
            kept_tracks[name] += 1
            kept_albums[name].add(t.folder)
    counts = {name: kept_tracks[name] if view == "tracks" else len(kept_albums[name])
              for name in query.PRESETS}
    counts["all"] = len(tracks) if view == "tracks" else len({t.folder for t in tracks})
    return counts


@dataclass
class Artist:
    name: str          # as the tags spell it
    roles: Counter     # {credit field: tracks crediting the name in it}
    albums: set        # the folders of those tracks


def artists_of(tracks):
    """{name: Artist} of the names the credit fields of `tracks` hold, cut on ";" as Lyrion does."""
    found = {}
    for t in tracks:
        for f in CREDIT_FIELDS:
            for name in {n for v in t.values.get(f, []) for n in names_of(v)}:
                artist = found.get(name) or found.setdefault(name, Artist(name, Counter(), set()))
                artist.roles[f] += 1
                artist.albums.add(t.folder)
    return found


def find_artists(catalog, words, search):
    """The Artists of the tracks the search keeps whose name holds every word, by name."""
    words = fold(words).split()
    found = catalog.artists() if not search.conditions else artists_of(t for t in catalog.tracks
                                                                          if search.keeps(t))
    return sorted((a for a in found.values() if all(w in fold(a.name) for w in words)),
                  key=lambda a: (fold(a.name), a.name))


def artist_of(catalog, name):
    """The Artist of the name as spelled, None if no track credits it."""
    return catalog.artists().get(name)


@dataclass(frozen=True)
class LibraryStats:  # pylint: disable=too-many-instance-attributes  # one per figure the home page shows
    albums: int
    physical: int
    compilations: int
    decades: tuple        # ((first year of the decade, albums), ...), contiguous, empty decades 0
    without_cover: int    # albums with a track without an embedded cover
    tracks: int
    seconds: float        # over the tracks of known duration
    average: float | None
    durations: tuple      # tracks per bucket of DURATION_EDGES, those of unknown duration left out
    without_replaygain: int
    genres: int
    top_genres: tuple     # ((most written spelling, tracks), ...)
    top_share: int        # percent of the tracks holding a genre of top_genres
    without_genre: int
    artists: int          # names of the album artist, artist and composer tags cut as dedupe does
    album_artists: int
    track_artists: int
    composers: int
    top_artists: tuple    # ((track artist, tracks), ...)


def top(counts, shown=lambda name: name):
    ranked = sorted(counts.items(), key=lambda kept: (-kept[1], fold(shown(kept[0])), shown(kept[0])))
    return tuple((shown(name), n) for name, n in ranked[:TOP])


def decades_of(albums):
    held = Counter(int(a.year[:4]) // 10 * 10 for a in albums if a.year[:4].isdigit() and int(a.year[:4]))
    if not held:
        return ()
    return tuple((d, held[d]) for d in range(min(held), max(held) + 1, 10))


def stats_of(catalog):
    """The LibraryStats of a Catalog."""
    timed = [t.duration for t in catalog.tracks if t.duration is not None]
    durations = [0] * (len(DURATION_EDGES) + 1)
    for seconds in timed:
        durations[bisect_right(DURATION_EDGES, seconds)] += 1
    uncovered, genre_tracks, spellings = set(), Counter(), defaultdict(Counter)
    held_genres, without_genre = [], 0
    names = {field: set() for field in CREDIT_FIELDS}
    credited = Counter()   # {track artist: tracks}
    for t in catalog.tracks:
        if "cover" not in t.flags:
            uncovered.add(t.folder)
        genres = {}
        for value in t.values.get("genre", []):
            genres.setdefault(fold(value.strip()), value.strip())
        for folded, spelling in genres.items():
            genre_tracks[folded] += 1
            spellings[folded][spelling] += 1
        held_genres.append(genres)
        without_genre += not genres
        for field in CREDIT_FIELDS:
            names[field].update(n for value in t.values.get(field, []) for n in names_of(value))
        credited.update({n for value in t.values.get("artist", []) for n in names_of(value)})
    shown = {g: min(held.items(), key=lambda kept: (-kept[1], kept[0]))[0] for g, held in spellings.items()}
    top_genres = top(genre_tracks)
    kept = {g for g, _ in top_genres}
    in_top = sum(1 for genres in held_genres if kept & genres.keys())
    tracks = len(catalog.tracks)
    return LibraryStats(
        albums=len(catalog.albums), physical=sum(a.physical for a in catalog.albums),
        compilations=sum(a.compilation for a in catalog.albums), decades=decades_of(catalog.albums),
        without_cover=sum(a.folder in uncovered for a in catalog.albums),
        tracks=tracks, seconds=float(sum(timed)), average=sum(timed) / len(timed) if timed else None,
        durations=tuple(durations),
        without_replaygain=sum("replaygain" not in t.flags for t in catalog.tracks),
        genres=len(genre_tracks), top_genres=tuple((shown[g], n) for g, n in top_genres),
        top_share=round(100 * in_top / tracks) if tracks else 0, without_genre=without_genre,
        artists=len(set().union(*names.values())), album_artists=len(names["albumartist"]),
        track_artists=len(names["artist"]), composers=len(names["composer"]),
        top_artists=top(credited))


def folder_changed(folder: Path):
    try:
        return folder.stat().st_mtime
    except OSError:
        return 0


def lowered(held):
    return {k.lower(): v for k, v in held.items()}


def first(track, *keys):
    """The first value of the first of `keys` that `track`, {lower-case tag: [values]}, holds."""
    return next((track[k][0] for k in keys if track.get(k)), "")


def album_values(track):
    """{album field: its value} of a track's cached tags, as the album's page compares them."""
    total = first(track, "disctotal", "totaldiscs") or first(track, "discnumber").partition("/")[2]
    return {"albumartist": first(track, "albumartist", "album artist"), "album": first(track, "album"),
            "year": first(track, "date", "year"), "genre": first(track, "genre"),
            "disctotal": total, "compilation": "1" if first(track, "compilation") == "1" else "",
            "releasetype": first(track, "releasetype")}


def as_tags(values):
    """A track's fields.read_all() values as the cached tags that album_values() reads."""
    return {"albumartist": values["albumartist"], "album": values["album"], "date": values["year"],
            "genre": values["genre"], "discnumber": values["disc"], "disctotal": values["disctotal"],
            "compilation": values["compilation"], "releasetype": values["releasetype"]}


def reread_album(tracks):
    """{Album field: value} of the album fields that tracks_of() `tracks`, read from the files, give
    as the album list builds them from the cache: mixed, dates, untyped."""
    held = [as_tags(values) for _, values in tracks if values]
    return {"mixed": mixed_fields(held), "dates": dates.problems([first(t, "date", "year") for t in held]),
            "untyped": sum(not first(t, "releasetype") for t in held), "types": releasetypes.held_by(held)}


def mixed_fields(held):
    """The album fields whose values differ between the tracks' cached tags `held`, in
    ALBUM_FIELDS' order, those of REQUIRED once a track holds none, the album artist too unless every
    track is flagged compilation, and "disc" before the number of discs once a track holds no disc number."""
    values = [album_values(t) for t in held]
    needed = REQUIRED if all(v["compilation"] for v in values) else (*REQUIRED, "albumartist")
    differ = lambda name: len({v[name] for v in values}) > 1
    missing = lambda name: name in needed and any(not v[name] for v in values)
    found = [name for name in ALBUM_FIELDS if differ(name) or missing(name)]
    if any(not first(t, "discnumber").partition("/")[0].strip() for t in held):
        found.insert(next((i for i, name in enumerate(found) if name == "disctotal"), len(found)), "disc")
    return tuple(found)


def cache_stamp(state_dir: Path):
    """What changes when the metadata cache does: the times of metadata.db and of its WAL, the
    first None while there is no cache. A reader creates an empty WAL or deletes it on closing,
    so an empty one counts as none."""
    out = []
    for name in (metadata_cache.FILE, metadata_cache.FILE + "-wal"):
        try:
            st = os.stat(state_dir / name)
        except OSError:
            out.append(None)
            continue
        out.append(st.st_mtime_ns if st.st_size or name == metadata_cache.FILE else None)
    return tuple(out)


class Snapshots:
    """The snapshots of a cache, kept between reads: a row is parsed again only once written again.
    Those returned are shared by every read, never to be changed."""

    def __init__(self):
        self.held = {}   # {path: (row, Path, snapshot)}
        self.lock = threading.Lock()

    def files(self, root: Path, state_dir: Path):
        with self.lock, MetadataCache(state_dir) as cache:
            rows = list(cache.cached_since(root, {path: kept[0] for path, kept in self.held.items()}))
            held, out = {}, []
            for done, (path, row, snap) in enumerate(rows, 1):
                kept = held[path] = self.held[path] if snap is None else (row, Path(path), snap)
                if kept[2] is not None and os.path.exists(path):
                    out.append(kept[1:])
                if done % REPORT_EVERY == 0 or done == len(rows):
                    report(done, len(rows))
            self.held = held
        return out


_snapshots = defaultdict(Snapshots)


def cached_files(root: Path, state_dir: Path):
    """(path, snapshot) of the readable files under `root` in the cache that are still there,
    none without a cache: the dashboard never creates one."""
    if not (state_dir / metadata_cache.FILE).exists():
        return []
    return _snapshots[root, state_dir].files(root, state_dir)


def report(done, total):
    """Tell the Refreshed building in this thread, if any, that it is `done` steps of `total` into
    the part of its build under way (see part), the whole build outside any."""
    value = getattr(_building, "value", None)
    if value is not None and total:
        start, end = getattr(_building, "span", (0.0, 1.0))
        value.done = start + (end - start) * min(done / total, 1.0)


@contextmanager
def part(start, end):
    """The share of the build, from `start` to `end` of it (0 to 1), that the reports within count
    for; at its end, the build is at `end`."""
    outer = getattr(_building, "span", (0.0, 1.0))
    _building.span = (outer[0] + (outer[1] - outer[0]) * start, outer[0] + (outer[1] - outer[0]) * end)
    try:
        yield
    finally:
        _building.span = outer
    report(end, 1)


def changed(stamp, built):
    """Whether a value built at `built`, (its stamp, time.monotonic()) or None, is out of date at
    `stamp` (a cache_stamp, then what else the value depends on): the cache changed, but while a
    pass writes it (its WAL holds data) at most every REBUILD_EVERY seconds."""
    if built is None:
        return True
    if stamp == built[0]:
        return False
    writing = stamp[1:] == built[0][1:] and stamp[0][1] is not None
    return not writing or time.monotonic() - built[1] >= REBUILD_EVERY


class Refreshed:
    """The value `build()` returns for the current `stamp()` (a cache_stamp, then what else the
    value depends on), built again in a thread of its own when the stamp changes (see changed).
    get() returns None until a first build ends, then the last value built, stale or not; only
    the first build keeps a request waiting, at most PATIENCE seconds from its start. A build
    tells how far it is through report(), from its own thread; one build runs at a time. `prepare`,
    given, is called with each value built, in the build's thread, before get() returns it."""

    def __init__(self, stamp, build, prepare=None):
        self.stamp_of, self.build, self.prepare = stamp, build, prepare
        self.built, self.value, self.building = None, None, None
        self.done = 0.0
        self.deadline = 0
        self.lock = threading.Lock()

    def start(self):
        """Start a build when the stamp changed and none runs, without waiting on it."""
        stamp = self.stamp_of()
        with self.lock:
            if self.building is None and changed(stamp, self.built):
                self.deadline = time.monotonic() + PATIENCE
                self.done = 0.0
                self.building = threading.Thread(target=self._run, args=(stamp,), name="web-build",
                                                 daemon=True)
                self.building.start()
            return self.building, self.deadline

    def get(self):
        building, deadline = self.start()
        if building is not None and self.value is None:
            building.join(max(deadline - time.monotonic(), 0))
        return self.value

    def awaited(self):
        """get(), once the build that runs was waited for, at most PATIENCE seconds from its
        start: the last value built is only returned stale past that."""
        building, deadline = self.start()
        if building is not None:
            building.join(max(deadline - time.monotonic(), 0))
        return self.value

    def ready(self):
        """Whether a build has ended and none runs, without starting one."""
        with self.lock:
            return self.value is not None and self.building is None

    def progress(self):
        """How far the running build is, from 0 to 1; 1 when none runs."""
        with self.lock:
            return 1.0 if self.building is None else self.done

    def _run(self, stamp):
        _building.value, _building.span = self, (0.0, 1.0)
        try:
            with _one_build:   # builds run side by side contend for the GIL, each far slower
                value = self.build()
                if self.prepare:
                    try:
                        self.prepare(value)
                    except Exception:   # the pages work it out again, and fail there
                        traceback.print_exc()
        except Exception:
            with self.lock:
                self.built, self.building = (stamp, time.monotonic()), None
            raise
        with self.lock:
            self.built, self.value, self.building = (stamp, time.monotonic()), value, None


@dataclass
class Kept:
    """What a build of the Index keeps for the next one."""
    measured: dict = dataclass_field(default_factory=dict)   # {folder.jpg: ((mtime_ns, size), measure)}
    reads: dict = dataclass_field(default_factory=dict)   # {path: (snapshot, folder's cover, TrackRead)}
    albums: dict = dataclass_field(default_factory=dict)   # {folder: ([TrackRead], its cover, Album)}


class Index:
    """The albums of the metadata cache, one per folder holding tracks, and their tracks, rebuilt
    when the cache changes. A file gone from the library since it was cached is left out. The awaited
    tracks and the guests kept are laid over the last build whenever their file changes, without a
    rebuild, and so are the albums whose page found no track left to sort out (see settle), and the
    album fields their page found differing and the problems it found with their years (see reread)."""

    def __init__(self, root: Path, state_dir: Path):
        self.root, self.state_dir = root, state_dir
        self.albums = Refreshed(lambda: (cache_stamp(state_dir),), self._build, self._prepare)
        self.marked, self.lock = ByBuild(), threading.Lock()   # {build: (what is laid over, the Catalog)}
        self.settled = {}   # {folder: time.monotonic() its page found nothing to sort out}
        self.reread = {}   # {folder: (time.monotonic() its page read its files, {Album field: value})}
        self.counted = ByBuild()   # {build: its LibraryStats}
        self.kept = Kept()
        self.followers = []   # what derives from a Catalog, called with each new one built

    def settle(self, rel, settled):
        """Note whether the page of the album `rel`, read from its files, found no track left to sort
        out: until a build started after the note, the album then counts none without lyrics."""
        with self.lock:
            if settled:
                self.settled[rel] = time.monotonic()
            else:
                self.settled.pop(rel, None)

    def note(self, rel, found):
        """Note what the page of the album `rel` found reading its files, {Album field: value} (mixed,
        dates, untyped): until a build started after the note, the album holds those values."""
        with self.lock:
            self.reread[rel] = time.monotonic(), found

    def get(self):
        """The albums, [] without a cache, None until they are first built."""
        catalog = self.catalog()
        return None if catalog is None else catalog.albums

    def catalog(self):
        """The Catalog with the awaited tracks, None until it is first built."""
        built = self.albums.get()
        return None if built is None else self._laid(built)

    def _laid(self, built):
        stamp = file_stamp(self.state_dir / awaited.FILE), file_stamp(self.state_dir / guests.FILE)
        with self.lock:
            self.settled = {rel: at for rel, at in self.settled.items() if at > built.started}
            self.reread = {rel: seen for rel, seen in self.reread.items() if seen[0] > built.started}
            reread = {rel: found for rel, (_, found) in self.reread.items()}
            over = stamp, frozenset(self.settled), tuple(sorted((rel, tuple(sorted(found.items())))
                                                                for rel, found in reread.items()))
            held = self.marked.get(built)
            if held is None or held[0] != over:
                laid = with_kept_guests(with_awaited(built, awaited.Awaited(self.state_dir)),
                                        guests.Kept(self.state_dir))
                held = self.marked.put(built, (over, with_reread(with_settled(laid, over[1]), reread)))
            return held[1]

    def stats(self):
        """The LibraryStats of the last build, None until a first one ends; worked out once a build."""
        built = self.albums.get()
        if built is None:
            return None
        return self.counted.get(built) or self.counted.put(built, stats_of(built))

    def _prepare(self, built):
        """Work out what the pages derive from a new build before they see it."""
        catalog = self._laid(built)
        self.counted.put(built, stats_of(built))
        for view in VIEWS:
            catalog.counted.setdefault(view, preset_counts(catalog.tracks, view))
        catalog.artists()
        for follow in self.followers:
            follow(catalog)

    def _build(self):
        started = time.monotonic()
        if cache_stamp(self.state_dir)[0] is None:
            return Catalog([], [], started=started)
        folders, tracks, rels, without, covers, measured, reads = defaultdict(list), [], {}, [], {}, {}, {}
        dirs = {}
        with part(0, 0.5):
            files = cached_files(self.root, self.state_dir)
        for file, snap in files:
            path = str(file)
            folder = os.path.dirname(path)
            if folder not in rels:
                rels[folder], dirs[folder] = os.path.relpath(folder, self.root), Path(folder)
                covers[folder] = folder_measure(dirs[folder], self.kept.measured, measured)
            held = self.kept.reads.get(path)
            read = held[2] if held and held[0] is snap and held[1] == covers[folder] else \
                track_read(rels[folder], os.path.basename(path), snap, covers[folder])
            reads[path] = snap, covers[folder], read
            folders[folder].append(read)
            tracks.append(read.track)
            if read.bare:
                without.append((read.track, read.metadata))
        albums, made = [], {}
        for done, (folder, kept) in enumerate(folders.items(), 1):
            if done % REPORT_EVERY == 0:
                report(0.5 + 0.5 * done / len(folders), 1)
            held = self.kept.albums.get(folder)
            if held and held[1] == covers[folder] and len(held[0]) == len(kept) \
                    and all(a is b for a, b in zip(held[0], kept)):
                album = replace(held[2], changed=folder_changed(dirs[folder]))
            else:
                album = album_of(rels[folder], dirs[folder], kept, covers[folder])
            made[folder] = kept, covers[folder], album
            albums.append(album)
        self.kept = Kept(measured, reads, made)
        albums.sort(key=lambda a: (fold(a.artist), fold(a.title), a.folder))
        order = {a.folder: i for i, a in enumerate(albums)}
        place = {id(read.track): (order[rels[folder]], *read.order) for folder, kept in folders.items()
                 for read in kept}
        tracks.sort(key=lambda t: place[id(t)])
        featured = [(read.track, guests.artist_of(read.easy.get("artist", [])), first(read.easy, "title"))
                    for kept in folders.values() for read in kept if read.feat]
        return Catalog(albums, tracks, without, started=started, featured=featured)


@dataclass(frozen=True)
class TrackRead:  # pylint: disable=too-many-instance-attributes  # one per figure an album counts
    """What the album list takes from one track's snapshot."""
    easy: dict   # its tags, {lower-case tag: [values]}
    track: query.Track
    bare: bool   # without lyrics
    metadata: dict | None   # metadata_cache.metadata() of one without lyrics
    repeated: bool
    physical: bool
    feat: bool
    side: int | None   # px: the smaller side of its embedded cover
    order: tuple   # where it goes in its album: disc, number, file name


def track_read(rel, name, snap, folder_cover):
    """The TrackRead of the snapshot of the track `name` of the album folder `rel`, whose folder.jpg
    artwork.measure() gives `folder_cover`."""
    easy = lowered(snap["tags"])
    twice = bool(repeats.findings(repeats.from_snapshot(snap)))
    owned = marks.marked(snap["tags"].get("comment", []))
    flags = [flag for flag, held in (("lyrics", snap.get("lyrics")), ("cover", snap.get("cover")),
                                     ("replaygain", snap.get("replaygain")), ("repeated", twice),
                                     ("compilation", first(easy, "compilation") == "1"),
                                     ("physical", owned),
                                     ("feat", title_guests(first(easy, "title"))))
             if held]
    bare = not snap.get("lyrics")
    track = query.track_of(rel, name, snap, flags, folder_cover)
    return TrackRead(easy, track, bare, metadata_cache.metadata(snap) if bare else None, twice, owned,
                     "feat" in flags, artwork.side(snap.get("artwork")),
                     (query.number_of(track, "disc") or 0, query.number_of(track, "track") or 0, name))


def album_of(rel, folder: Path, reads, folder_cover):
    """The Album of the folder `rel` of the library, from the TrackRead of each of its tracks."""
    held = [read.easy for read in reads]
    return Album(rel, next((a for t in held if (a := first(t, "albumartist", "album artist", "artist"))), ""),
                 next((a for t in held if (a := first(t, "album"))), ""), len(held),
                 sum(read.bare for read in reads), all(first(t, "compilation") == "1" for t in held),
                 sum(read.repeated for read in reads),
                 next((y[:4] for t in held if (y := first(t, "date", "year"))), ""), folder_changed(folder),
                 mixed=mixed_fields(held), dates=dates.problems([first(t, "date", "year") for t in held]),
                 physical=all(read.physical for read in reads), feat=sum(read.feat for read in reads),
                 discs=len({first(t, "discnumber").partition("/")[0].strip() or "1" for t in held}),
                 cover_side=min((n for n in (*(read.side for read in reads), artwork.side(folder_cover))
                                   if n is not None), default=None),
                 untyped=sum(not first(t, "releasetype") for t in held), types=releasetypes.held_by(held))


def folder_measure(folder: Path, known, measured):
    """artwork.measure() of the folder's folder.jpg, None without one; taken from `known` while the
    file's time and size are unchanged, and noted in `measured`."""
    try:
        jpg = cover_file(folder)
        st = jpg.stat() if jpg else None
    except OSError:
        return None
    if jpg is None:
        return None
    stamp = st.st_mtime_ns, st.st_size
    held = known.get(jpg)
    found = held[1] if held and held[0] == stamp else artwork.measure_file(jpg)
    measured[jpg] = stamp, found
    return found


def album_folder(root: Path, rel):
    """The album folder `rel` of the library, or None when it is not one."""
    folder = (root / rel).resolve()
    return folder if folder.is_relative_to(root) and folder.is_dir() else None


def track_file(root: Path, rel, name):
    """The track `name` of the album folder `rel`, or None when it is not one."""
    folder = album_folder(root, rel)
    if folder is None or not name or "/" in name or name in (".", ".."):
        return None
    path = folder / name
    return path if path.is_file() and path.suffix.lower() in AUDIO_EXT and not is_junk(path) else None


class Warmer:
    """Reads the tracks of the albums a page is likely to open next, in order, in a thread of its
    own, so those pages read them from the system's cache instead of the disk; albums asked for
    while another is read replace those still waiting, and one read lately is not read again."""

    def __init__(self):
        self.wanted, self.reading, self.read = [], False, []
        self.lock = threading.Lock()

    def ask(self, *folders: Path):
        with self.lock:
            self.wanted = [f for f in folders if f not in self.read]
            if self.reading or not self.wanted:
                return
            self.reading = True
        threading.Thread(target=self._run, name="web-warm", daemon=True).start()

    def _run(self):
        while True:
            with self.lock:
                if not self.wanted:
                    self.reading = False
                    return
                folder = self.wanted.pop(0)
                self.read = [folder, *self.read][:WARM_KEPT]
            try:
                tracks_of(folder)
            except OSError:
                pass


WARMER = Warmer()


def tracks_of(folder: Path):
    """[(file name, fields.read_all() values or None when unreadable)] of the folder's tracks."""
    out = []
    for p in sorted(folder.iterdir()):
        if p.is_file() and p.suffix.lower() in AUDIO_EXT and not is_junk(p):
            try:
                out.append((p.name, fields.read_all(p)))
            except Exception:
                out.append((p.name, None))
    return out


def total_length(tracks):
    """The summed length in seconds of the tracks of tracks_of(), None when one is unknown."""
    lengths = [values[fields.LENGTH] if values else None for _, values in tracks]
    return None if not lengths or None in lengths else sum(lengths)


def joined(values):
    return "; ".join(values)


def common(tracks):
    """{album field: the value every readable track holds, or None when they differ}."""
    out = {}
    for name in ALBUM_FIELDS:
        seen = {joined(values[name]) for _, values in tracks if values}
        out[name] = seen.pop() if len(seen) == 1 else None
    return out


def spread(tracks):
    """{album field: [(value, [(position among the readable tracks, title)])], the most held
    value first} of the album fields whose tracks differ."""
    readable = [(name, values) for name, values in tracks if values]
    out = {}
    for field in ALBUM_FIELDS:
        held = defaultdict(list)
        for i, (name, values) in enumerate(readable):
            held[joined(values[field])].append((i, joined(values["title"]) or name))
        if len(held) > 1:
            out[field] = sorted(held.items(), key=lambda kept: (-len(kept[1]), not kept[0], kept[0]))
    return out


def repeated_fields(tracks):
    """{file name: {field: whether its values differ, else they only repeat}} of the tracks'
    fields holding a value twice or several values (see repeats)."""
    return {name: {field: differ for field, _, _, differ in repeats.findings(values)}
            for name, values in tracks if values and repeats.findings(values)}


def album_repeats(repeated):
    """{field: whether its values differ on a track} of the fields repeated_fields() found on any
    track, a difference winning."""
    out = {}
    for flags in repeated.values():
        for field, differ in flags.items():
            out[field] = out.get(field, False) or differ
    return out


def with_mixed(albums, later=None):
    """The albums whose tracks differ on an album field, those differing on the most fields first,
    those of `later` last as without_lyrics orders them."""
    later = later or {}
    return sorted((a for a in albums if a.mixed),
                  key=lambda a: (later.get(a.folder, 0.0), -len(a.mixed), a.folder))


def with_dates(albums, later=None):
    """The albums whose tracks' years break the rule of dates, those with the most problems first,
    those of `later` last as without_lyrics orders them."""
    later = later or {}
    return sorted((a for a in albums if a.dates),
                  key=lambda a: (later.get(a.folder, 0.0), -len(a.dates), a.folder))


def with_feat(albums, later=None):
    """The albums with titles naming a guest the artist lacks, the most such tracks first, those of
    `later` last as without_lyrics orders them."""
    later = later or {}
    return sorted((a for a in albums if a.feat), key=lambda a: (later.get(a.folder, 0.0), -a.feat, a.folder))


def with_repeats(albums, later=None):
    """The albums with tracks whose fields hold a value twice or several values, the most such
    tracks first, those of `later` last as without_lyrics orders them."""
    later = later or {}
    return sorted((a for a in albums if a.repeated),
                  key=lambda a: (later.get(a.folder, 0.0), -a.repeated, a.folder))


def disc_of(values):
    """The disc a track's fields put it on, "1" without a disc number."""
    return (values["disc"] or ["1"])[0]


def disc_names(tracks):
    """{disc: the name every readable track of it holds, or None when they differ}, in track order."""
    seen = {}
    for _, values in tracks:
        if values:
            seen.setdefault(disc_of(values), set()).add(joined(values["discsubtitle"]))
    return {disc: names.pop() if len(names) == 1 else None for disc, names in seen.items()}


def discs_shown(tracks):
    """Whether the album page opens with the discs shown: not for one disc numbered 1 on every
    track, without a name."""
    return (any(values and (values["disc"] != ["1"] or values["discsubtitle"]) for _, values in tracks)
            or common(tracks)["disctotal"] not in ("", "1"))


def filled(tracks, field):
    """Whether the album page opens with a column shown: when a track has a value in it."""
    return any(values and values[field] for _, values in tracks)


def seen_state(tracks):
    """What the album page shows, carried by its form and compared on submit."""
    return json.dumps({"album": common(tracks), "discs": disc_names(tracks),
                       "tracks": [[name, values] for name, values in tracks if values]})


def same(name, value, shown):
    """True when `value` writes what `shown` holds: "0" is no compilation flag, "07" track 7."""
    try:
        return fields.check(name, [value]) == fields.check(name, [shown])
    except fields.FieldError:
        return value == shown


def edits(folder_rel, form, seen):
    """The edits an album form asks for, as tag's dashboard options: [[path, field, value,
    values seen]] for each field whose value differs from the one shown. An album field
    applies to every track, a disc's name to every track of the disc; one left empty while its
    tracks differed (shown None) is left alone. A track's own album fields (t3.album.year) take
    over the album's for that track."""
    out = []
    tracks = seen["tracks"]
    own = [{name for name in ALBUM_FIELDS if form.get(f"t{i}.album.{name}") is not None}
           for i in range(len(tracks))]
    for name in ALBUM_FIELDS:
        value, shown = form.get(f"album.{name}", "").strip(), seen["album"][name]
        if (not value and shown is None) or (shown is not None and same(name, value, shown)):
            continue
        out += [[str(Path(folder_rel) / file), name, value, values[name]]
                for i, (file, values) in enumerate(tracks) if name not in own[i]]
    for disc, shown in seen["discs"].items():
        value = form.get(f"d{disc}.discsubtitle")
        if value is None or (not value.strip() and shown is None) or value.strip() == shown:
            continue
        out += [[str(Path(folder_rel) / file), "discsubtitle", value.strip(), values["discsubtitle"]]
                for file, values in tracks if disc_of(values) == disc]
    for i, (file, values) in enumerate(tracks):
        for name in own[i]:
            value = form.get(f"t{i}.album.{name}").strip()
            if not same(name, value, joined(values[name])):
                out.append([str(Path(folder_rel) / file), name, value, values[name]])
        for name in TRACK_FIELDS:
            value = form.get(f"t{i}.{name}")
            if value is not None and not same(name, value.strip(), joined(values[name])):
                out.append([str(Path(folder_rel) / file), name, value.strip(), values[name]])
        text = form.get(f"t{i}.lyrics")
        if text is not None and fields.LYRICS in values:
            value = INSTRUMENTAL if form.get(f"t{i}.instrumental") else text
            if fields.check(fields.LYRICS, [value]) != values[fields.LYRICS]:
                out.append([str(Path(folder_rel) / file), fields.LYRICS, value, values[fields.LYRICS]])
        if form.get(f"t{i}.replaygain_delete") and values.get(fields.REPLAYGAIN):
            out.append([str(Path(folder_rel) / file), fields.REPLAYGAIN, "", values[fields.REPLAYGAIN]])
    return out


def preview_changes(preview, root: Path, shown=fields.brief):
    """What an album's page shows of a tag.Preview: the changes, [(field, before, after, [file
    names])] one per distinct change, the values as shown(field, values) gives them, the folders
    the tracks move between, [(from, to)], relative to `root`, the number of files renamed in their
    folder, and the problem lines."""
    groups = defaultdict(list)
    for path, name, old, new in preview.writes:
        groups[(name, shown(name, old), shown(name, new))].append(path.name)
    moved = sorted({(relative(src.parent, root), relative(dst.parent, root))
                    for src, dst in preview.moves if src.parent != dst.parent})
    return dict(fields=[(*key, files) for key, files in groups.items()], folders=moved,
                renamed=sum(1 for src, dst in preview.moves if src.parent == dst.parent),
                problems=preview.problems)


def cover_file(folder: Path):
    """The album's folder.jpg, whatever the case of its name, or None."""
    with os.scandir(folder) as entries:
        name = next((e.name for e in entries if e.name.lower() == "folder.jpg" and e.is_file()), None)
    return None if name is None else folder / name


@dataclass(frozen=True)
class AlbumCovers:
    folder: dict | None   # artwork.measure() of its folder.jpg, None without one
    embedded: tuple       # ((artwork.measure(), "none" or "unknown", tracks), ...), the most held first

    @property
    def same(self):
        """Whether every track embeds a cover of the folder.jpg's measure."""
        return self.folder is not None and len(self.embedded) == 1 and self.embedded[0][0] == self.folder


def album_covers(state_dir: Path, folder: Path):
    """The AlbumCovers of the album folder: its folder.jpg measured now, its embedded covers as the
    metadata cache holds them, none without a cache: the dashboard never creates one."""
    try:
        jpg = cover_file(folder)
    except OSError:
        jpg = None
    held = Counter()
    if (state_dir / metadata_cache.FILE).exists():
        with MetadataCache(state_dir) as cache:
            for _path, snap in cache.in_folder(folder):
                if snap is not None:
                    unknown = "unknown" if snap.get("cover") else "none"
                    held[json.dumps(snap["artwork"], sort_keys=True) if snap.get("artwork") else unknown] += 1
    embedded = tuple((json.loads(key) if key not in ("none", "unknown") else key, n)
                     for key, n in held.most_common())
    return AlbumCovers(artwork.measure_file(jpg) if jpg else None, embedded)


def with_lyrics(tracks):
    """{file name: "instrumental" when its lyrics are the INSTRUMENTAL mark, else whether it has
    some} of the tracks of tracks_of()."""
    out = {}
    for name, values in tracks:
        text = values[fields.LYRICS] if values else []
        out[name] = "instrumental" if text and is_instrumental(text[0]) else bool(text)
    return out


def without_lyrics(albums, later=None):
    """The albums with tracks without lyrics, neither instrumental nor awaited, the most such
    tracks first, those of `later` ({folder: when it was put off}) after the others, the one put
    off longest first."""
    later = later or {}
    return sorted((a for a in albums if a.without_lyrics),
                  key=lambda a: (later.get(a.folder, 0.0), -a.without_lyrics, a.folder))


def file_stamp(path: Path):
    """What changes when the file does: its time and size, None without it."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size
