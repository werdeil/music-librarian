"""
releasetypes — the release type of every track aligned with the validated list of types.

Lyrion groups an artist's releases by their type (RELEASETYPE), a free field. The list is
release-types.txt in the state folder, in the format of the genre list: one validated type per
line, optionally followed by a colon and the names that stand for it ("ep: extended play").
Without a file, the list is DEFAULT; the first answer of the dashboard's review writes it.

enrich runs it after dates (--no-releasetypes to leave them): a type the list names otherwise is
rewritten in its validated spelling; a type the list does not know is left as it is and reported,
for the dashboard's review; a track without a type is counted, the dashboard listing its album.

Every tag change goes through the journal: `music-librarian undo` restores it.
"""
import contextlib
from collections import Counter, defaultdict
from pathlib import Path

from music_librarian import repeats
from music_librarian.core.files import relative
from music_librarian.core.lock import EXIT_LOCKED, Locked, locked
from music_librarian.core.log import count
from music_librarian.enrich import genres

FILE = "release-types.txt"
FIELD = "releasetype"
HEADER = ("# Validated release types, one per line, optionally followed by a colon and the names that",
          "# stand for it, e.g. \"ep: extended play\". Lyrion groups an artist's releases by them.")
DEFAULT = ("album", "ep", "single", "live", "soundtrack", "remix")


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


def plan(scan, root, state_dir, log, stats):
    """[(path, FIELD, None, [validated type])] of the tracks under `scan` whose type the list spells
    otherwise, through the metadata cache; the types it does not know logged per album folder."""
    path = list_path(state_dir)
    try:
        mapping = load(path)
    except ReleaseTypeListError as exc:
        log(f"ERROR    {exc}")
        stats["errors"] += 1
        return []
    writes, unknown = [], defaultdict(Counter)
    for p, snap in repeats.snapshots(scan, root, state_dir, log, stats):
        values = values_of(snap)
        kind = resolve(values, mapping)
        if not values:
            stats["without type"] += 1
        elif kind is None:
            unknown[p.parent]["; ".join(values)] += 1
            stats["unknown type"] += 1
        elif values != [kind]:
            writes.append((p, FIELD, None, [kind]))
            log(f"TYPE     \"{'; '.join(values)}\" → \"{kind}\"  {relative(p, root)}")
    for folder, found in sorted(unknown.items()):
        for value, n in found.items():
            log(f"UNKNOWN  \"{value}\" ({count(n, 'track')})  {relative(folder, root)}")
    return writes


def releasetypes_pass(opts, log):
    """A release types pass over `opts` (a split.library.CreditOptions), as repeats.tag_pass runs it."""
    return repeats.tag_pass(opts, log, "release types", plan,
                            ("Release types", ("scanned", "tags to rewrite", "rewritten", "unknown type",
                                               "without type", "skipped", "errors")))


def run(opts, log):
    """releasetypes_pass(opts), under the lock with `apply`: the dashboard's "apply the answers"."""
    try:
        with locked(opts.state_dir) if opts.apply else contextlib.nullcontext():
            return releasetypes_pass(opts, log)
    except Locked as e:
        log(f"LOCKED   another pass is running ({e}), giving up")
        return EXIT_LOCKED
