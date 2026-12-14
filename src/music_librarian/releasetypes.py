"""
releasetypes — the release type of every track aligned with the validated list of types.

Lyrion groups an artist's releases by their type (RELEASETYPE), a free field. The list is
release-types.txt in the state folder, in the format of the genre list: one validated type per
line, optionally followed by a colon and the names that stand for it ("ep: extended play").
Without a file, the list is DEFAULT; the first answer of the dashboard's review writes it.

enrich runs it after dates and before foreign (--no-releasetypes to leave them), import on the folders
it files: a type the list names otherwise is rewritten in its validated spelling; a type the list does
not know is left as it is and reported, for the dashboard's review. A track without a type takes its
album's (its folder's): the one its other tracks agree on, else the one its MusicBrainz album type or
Apple's title suffix gives, else, for an album of no typed track, the one its editions agree on, looked
up online (counted only by a dry run). A track still without one is counted, the dashboard listing its
album.

Every tag change goes through the journal: `music-librarian undo` restores it.
"""
import contextlib
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

from music_librarian import editions, repeats
from music_librarian.core.files import relative
from music_librarian.core.journal import Journal, finish
from music_librarian.core.lock import EXIT_LOCKED, STOP, Locked, locked
from music_librarian.core.log import count, rough
from music_librarian.editions.common import release_type
from music_librarian.enrich import genres
from music_librarian.enrich.common import ESTIMATE, estimate
from music_librarian.media import credit_tags

FILE = "release-types.txt"
FIELD = "releasetype"
HEADER = ("# Validated release types, one per line, optionally followed by a colon and the names that",
          "# stand for it, e.g. \"ep: extended play\". Lyrion groups an artist's releases by them.")
DEFAULT = ("album", "ep", "single", "live", "soundtrack", "remix")
MUSICBRAINZ = ("musicbrainz_albumtype", "musicbrainz album type")   # their names in a snapshot
SUFFIX = re.compile(r"\s+-\s+(ep|single)$", re.IGNORECASE)
LOOKUP_SECONDS = 3.0   # iTunes' interval, the slowest of the providers asked at once
LOOKUP_BATCH = 20   # albums looked up before their types are written


class ReleaseTypeListError(Exception):
    """The list of release types cannot be read or contradicts itself."""


def list_path(state_dir: Path):
    return Path(state_dir) / FILE


def lines(path):
    """The list's lines, DEFAULT's when there is no file."""
    path = Path(path)
    if not path.exists():
        return [*HEADER, *DEFAULT]
    try:
        return path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise ReleaseTypeListError(f"{path}: {exc}") from exc


def text_of(path):
    return "\n".join(lines(path)) + "\n"


def load(path):
    """{key: validated type} of the list at `path`. Raises ReleaseTypeListError."""
    text = text_of(path)
    for number, _, values in (p for p in genres.check(text) if p[1] == "taken"):
        raise ReleaseTypeListError(f"{path}:{number}: \"{values['name']}\" already stands for "
                                   f"\"{values['genre']}\"")
    return genres.mapping_of(text)


def mapping_of(path):
    """load(path), None when it cannot be read."""
    try:
        return load(path)
    except ReleaseTypeListError:
        return None


def entries(path):
    """The list's (validated type, [the names that stand for it]) lines, in order."""
    out = []
    for line in lines(path):
        if line.strip() and not line.lstrip().startswith("#"):
            kind, _, names = line.partition(":")
            out.append((kind.strip(), [n.strip() for n in names.split(",") if n.strip()]))
    return out


def validated(path):
    """The validated types of the list, in its order; DEFAULT when it cannot be read."""
    try:
        return [kind for kind, _ in entries(path)]
    except ReleaseTypeListError:
        return list(DEFAULT)


def add(path, kind, alias=None):
    """Add `alias` to the line of `kind`, or the line `kind` itself, writing the list."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    genres.save_lines(path, genres.add_to_lines(lines(path), kind.lower(), alias))


def remove(path, kind, alias=None):
    """Take back add(path, kind, alias)."""
    held = lines(path)
    i = next((i for i, line in enumerate(held) if line.strip() and not line.lstrip().startswith("#")
              and genres.key(line.partition(":")[0]) == genres.key(kind)), None)
    if i is None:
        return
    if alias is None:
        del held[i]
    else:
        name, _, names = held[i].partition(":")
        kept = [n.strip() for n in names.split(",") if n.strip() and genres.key(n) != genres.key(alias)]
        held[i] = f"{name.strip()}: {', '.join(kept)}" if kept else name.strip()
    genres.save_lines(path, held)


def values_of(snap):
    """The release type values a metadata cache snapshot holds."""
    return [v.strip() for k, vs in (snap or {}).get("tags", {}).items() if k.lower() == FIELD
            for v in vs if v.strip()]


def resolve(values, mapping):
    """The validated type of a track's values, None when the list knows none of them."""
    return genres.resolve(values, mapping)


def _held(snaps, names):
    return [v for snap in snaps for k, vs in (snap or {}).get("tags", {}).items() if k.lower() in names
            for v in vs if v.strip()]


def from_musicbrainz(snaps):
    """The release type the MusicBrainz album type of an album's tracks gives, "" for none."""
    words = [w for v in _held(snaps, MUSICBRAINZ) for w in re.split(r"[;/,]", v) if w.strip()]
    return release_type(words[0], words[1:]) if words else ""


def from_title(snaps):
    """The release type Apple's suffix on an album's title gives ("Song - Single"), "" for none."""
    suffix = SUFFIX.search(next(iter(_held(snaps, ("album",))), "").strip())
    return suffix.group(1).lower() if suffix else ""


def plan(scan, root, mapping, log, stats, state_dir):
    """([(path, FIELD, None, [validated type])] of the tracks under `scan` whose type the list spells
    otherwise, or that take their album's type, [(folder, [its paths], [their snapshots])] of the albums
    of no typed track the tracks themselves say nothing of), through the metadata cache; the types the
    list does not know logged per album folder."""
    writes, untyped, unknown, albums = [], [], defaultdict(Counter), defaultdict(list)
    for p, snap in repeats.snapshots(scan, root, state_dir, log, stats):
        albums[p.parent].append((p, snap))
    for folder, tracks in albums.items():
        kinds = set()
        for p, snap in tracks:
            values = values_of(snap)
            kind = resolve(values, mapping)
            if values and kind is None:
                unknown[folder]["; ".join(values)] += 1
                stats["unknown type"] += 1
            elif values:
                kinds.add(kind)
                if values != [kind]:
                    writes.append((p, FIELD, None, [kind]))
                    log(f"TYPE     \"{'; '.join(values)}\" → \"{kind}\"  {relative(p, root)}")
        empty = [p for p, snap in tracks if not values_of(snap)]
        if not empty:
            continue
        snaps = [snap for _, snap in tracks]
        if len(empty) < len(tracks):
            found = (next(iter(kinds)), "its other tracks") if len(kinds) == 1 and folder not in unknown \
                else None
        else:
            found = next(((kind, said) for kind, said in ((from_musicbrainz(snaps), "MusicBrainz album type"),
                                                          (from_title(snaps), "its title")) if kind), None)
        if found:
            writes += filled(folder, empty, found, (root, mapping, log, stats))
        elif len(empty) == len(tracks):
            untyped.append((folder, empty, snaps))
        else:
            stats["without type"] += len(empty)
    for folder, found in sorted(unknown.items()):
        for value, n in found.items():
            log(f"UNKNOWN  \"{value}\" ({count(n, 'track')})  {relative(folder, root)}")
    return writes, untyped


def filled(folder, empty, found, shared):
    """The writes giving the tracks `empty` of `folder` the type of `found` (the type, where it comes
    from) in the list's spelling, none when the list does not know it; `shared` is (root, mapping, log,
    stats)."""
    (kind, said), (root, mapping, log, stats) = found, shared
    validated_kind = resolve([kind], mapping)
    if validated_kind is None:
        log(f"UNLISTED \"{kind}\" ({said}, not in the list)  {relative(folder, root)}")
        stats["without type"] += len(empty)
        return []
    log(f"FILL     \"{validated_kind}\" ({count(len(empty), 'track')}, {said})  "
        f"{relative(folder, root)}")
    stats["filled"] += len(empty)
    return [(p, FIELD, None, [validated_kind]) for p in empty]


def lookup(snaps):
    """editions.release_type_of() the album of the metadata cache snapshots `snaps`."""
    return editions.release_type_of(editions.album_of(snaps))


def looked_up(albums, mapping, opts, journal, log, stats):
    """Look the type of each of `albums` (as plan() gives them) up online and write it, LOOKUP_BATCH
    albums at a time; True if a stop request cut it short."""
    started, done = time.time(), 0
    for i in range(0, len(albums), LOOKUP_BATCH):
        writes = []
        for folder, empty, snaps in albums[i:i + LOOKUP_BATCH]:
            if STOP.is_set():
                break
            done += 1
            kind, why = lookup(snaps)
            if kind:
                stats["found online"] += 1
                writes += filled(folder, empty, (kind, "found online"), (opts.root, mapping, log, stats))
                continue
            stats["without type"] += len(empty)
            stats["not found" if why == "none" else "unreachable"] += 1
            line = "NOTFOUND no release type found online" if why == "none" else \
                "OFFLINE  edition providers unreachable"
            log(f"{line}  {relative(folder, opts.root)}")
        if credit_tags.rewrite_tags(writes, journal, log, stats) or STOP.is_set():
            log(f"STOP     requested: {count(len(albums) - i, 'album')} left to look up on the next pass")
            return True
        if done < len(albums):
            spent = time.time() - started
            log(f"PROGRESS release types  {done}/{count(len(albums), 'album')} looked up, "
                f"{rough(spent)} spent, {rough(spent * (len(albums) - done) / done)} left")
    return False


SHOWN = ("scanned", "tags to rewrite", "rewritten", "filled", "albums to look up", "found online",
         "not found", "unreachable", "unknown type", "without type", "skipped", "errors", ESTIMATE)


def releasetypes_pass(opts, log, look_up=True):
    """A release types pass over `opts` (a split.library.CreditOptions), without taking the lock: the
    caller holds it when `opts.apply`. With `look_up`, the albums of no typed track the tracks say nothing
    of are looked up online, counted only by a dry run."""
    started = time.time()
    log(f"[{'APPLY' if opts.apply else 'DRY-RUN'}] release types: {', '.join(map(str, opts.scan))}")
    stats = defaultdict(int)
    journal = Journal(opts.state_dir, dict(root=str(opts.root), started=started, argv=sys.argv[1:]))
    stopped = False
    try:
        mapping = load(list_path(opts.state_dir))
    except ReleaseTypeListError as exc:
        log(f"ERROR    {exc}")
        stats["errors"] += 1
    else:
        writes, untyped = plan(opts.scan, opts.root, mapping, log, stats, opts.state_dir)
        stats["tags to rewrite"] = len(writes)
        if not look_up:
            stats["without type"] += sum(len(empty) for _, empty, _ in untyped)
        elif not opts.apply and untyped:
            stats["albums to look up"] = len(untyped)
            stats[ESTIMATE] = estimate(len(untyped) * LOOKUP_SECONDS)
        stopped = opts.apply and credit_tags.rewrite_tags(writes, journal, log, stats)
        if opts.apply and look_up and not stopped:
            stopped = looked_up(untyped, mapping, opts, journal, log, stats)
    journal.close()
    log("\n--- Release types summary ---")
    for k in SHOWN:
        if stats[k]:
            log(f"{k:>20}: {stats[k]}")
    return finish(journal, opts.root, log, stats, stopped)


def run(opts, log):
    """releasetypes_pass(opts) without the lookups, under the lock with `apply`: the dashboard's "apply
    the answers"."""
    try:
        with locked(opts.state_dir) if opts.apply else contextlib.nullcontext():
            return releasetypes_pass(opts, log, look_up=False)
    except Locked as e:
        log(f"LOCKED   another pass is running ({e}), giving up")
        return EXIT_LOCKED
