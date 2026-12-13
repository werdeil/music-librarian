"""Align the genre of every music file with the validated genre list.

The list is a text file, one validated genre per line, optionally followed by
the names that stand for it:

    Rock
    Rap / Hip-hop / RnB: hip hop, hip-hop, rap, r&b, trap
    # a comment

Names are compared without case, accents, spaces or punctuation, so "Hip Hop",
"hip-hop" and "HIPHOP" are one name. A tag holding several genres ("Rock; Pop",
"Electronica/Dance") takes the first one the list knows. A genre the list does
not know is left as it is and reported, so it is picked up on a later pass once
the list maps it.

Each re-tagged file keeps its modification time, one second later. The tags are
read through the metadata cache (media/metadata_cache.py).
A stop request lets the current album finish, then stops (exit code 4);
a failed file or an unreadable list gives exit code 2.

Usage:
    python -m music_librarian.enrich.genres /path/to/music [--dry-run]

The list is genres.txt in the state folder, which a scan first fills with the
library's genres (seed). Without a list nothing is done. Targets are as for
enrich.covers.
"""
import argparse
import os
import re
import sys
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from music_librarian.core.files import AUDIO_EXT
from music_librarian.core.lock import STOP, handle_stop_signals
from music_librarian.core.log import Log, count
from music_librarian.core.state import state_path
from music_librarian.enrich.common import album_folders, finish, label
from music_librarian.media import metadata_cache, tags
from music_librarian.media.metadata_cache import MetadataCache

SEPARATORS = re.compile(r"[;,/|]")
SEED_HEADER = ("# Validated genres, one per line, optionally followed by a colon and the names that",
               "# stand for it, e.g. \"Rap / Hip-hop / RnB: rap, hip hop\". Case, accents and punctuation",
               "# are ignored.")


class GenreListError(Exception):
    """The genre list cannot be read or contradicts itself."""


def key(name):
    """The name as it is compared: no case, accents, spaces or punctuation."""
    decomposed = unicodedata.normalize("NFKD", name.casefold())
    return "".join(c for c in decomposed if c.isalnum())


def list_path(state_dir: Path):
    return Path(state_dir) / "genres.txt"


def _lines(path):
    try:
        return Path(path).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []


def _line_of(lines, genre):
    return next((i for i, line in enumerate(lines) if line.strip() and not line.lstrip().startswith("#")
                 and key(line.partition(":")[0]) == key(genre)), None)


def save_lines(path, lines):
    """Write the list's `lines` at `path` in one move."""
    _save(path, lines)


def _save(path, lines):
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _names(name):
    # the list's own separators; key() ignores punctuation, so a space stands for them
    return re.sub(r"[:,]", " ", name).strip()


def add_to_list(path, genre, alias=None):
    """Add `alias` to the line of `genre` in the list at `path`, or the line `genre` itself when
    the list has none."""
    _save(path, add_to_lines(_lines(path), genre, alias))


def add_to_lines(lines, genre, alias=None):
    """The list's `lines` with `alias` added to the line of `genre`, or the line `genre` itself
    when they have none."""
    lines = list(lines)
    i = _line_of(lines, genre)
    alias = _names(alias) if alias else None
    if i is None:
        lines.append(f"{_names(genre)}: {alias}" if alias else _names(genre))
    elif alias:
        name, _, aliases = lines[i].partition(":")
        names = [a.strip() for a in aliases.split(",") if a.strip()] + [alias]
        lines[i] = f"{name.strip()}: {', '.join(names)}"
    return lines


def remove_from_list(path, genre, alias=None):
    """Take back add_to_list(path, genre, alias)."""
    lines = _lines(path)
    i = _line_of(lines, genre)
    if i is None:
        return
    if alias is None:
        del lines[i]
    else:
        name, _, aliases = lines[i].partition(":")
        kept = [a.strip() for a in aliases.split(",") if a.strip() and key(a) != key(alias)]
        lines[i] = f"{name.strip()}: {', '.join(kept)}" if kept else name.strip()
    _save(path, lines)


def seed(path, names):
    """Write the list at `path` when there is none: each of `names` ({genre: tracks}) a validated genre,
    in its most common spelling. Return the number of genres written, 0 when the list was there."""
    if Path(path).exists():
        return 0
    spelled = {}
    for name, _tracks in names.most_common():
        if key(name):
            spelled.setdefault(key(name), _names(name))
    _save(path, [*SEED_HEADER, *sorted(spelled.values(), key=str.casefold)])
    return len(spelled)


def entries(path):
    """The list's (validated genre, [the names that stand for it]) lines as written, in order."""
    out = []
    for line in _lines(path):
        if line.strip() and not line.lstrip().startswith("#"):
            genre, _, aliases = line.partition(":")
            out.append((genre.strip(), [a.strip() for a in aliases.split(",") if a.strip()]))
    return out


def load(path):
    """{key: validated genre} from the list at `path`. Raises GenreListError."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise GenreListError(f"{path}: {exc}") from exc
    for number, _, values in (problem for problem in check(text) if problem[1] == "taken"):
        raise GenreListError(f"{path}:{number}: \"{values['name']}\" already stands for "
                             f"\"{values['genre']}\"")
    return mapping_of(text)


def _lines_of(text):
    """(line number, validated genre, [its names]) of the list's entries."""
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if line and not line.startswith("#"):
            genre, _, aliases = line.partition(":")
            yield number, genre.strip(), [genre, *aliases.split(",")]


def mapping_of(text):
    """{key: validated genre} of the list's text, a name the list gives twice taken as its first."""
    mapping = {}
    for _, genre, names in _lines_of(text):
        for name in names:
            if key(name) and key(genre):
                mapping.setdefault(key(name), genre)
    return mapping


def check(text):
    """[(line number, problem, {values})] of the list's text: "unreadable" for a line without a
    genre before its colon, "taken" for a name an earlier line gives another genre."""
    out, held = [], {}
    for number, genre, names in _lines_of(text):
        if not key(genre):
            out.append((number, "unreadable", {}))
            continue
        for name in names:
            k = key(name)
            if k and held.get(k, (genre,))[0] != genre:
                out.append((number, "taken", dict(name=name.strip(), genre=held[k][0], line=held[k][1])))
            elif k:
                held.setdefault(k, (genre, number))
    return out


def resolve(values, mapping):
    """The validated genre for a tag's values, or None when the list knows none of them."""
    for value in values:
        for candidate in (value, *SEPARATORS.split(value)):
            genre = mapping.get(key(candidate))
            if genre:
                return genre
    return None


def retag(path, genre):
    mtime = os.stat(path).st_mtime
    tags.write_genre(path, genre)
    os.utime(path, (os.stat(path).st_atime, mtime + 1))


def process(folder, files, ctx):
    """Align the tracks of one album, logging one line per distinct change or unknown genre."""
    rel, changes, unknown, missing = label(folder), Counter(), Counter(), 0
    for path in files:
        values = metadata_cache.genres(ctx.cache.snapshot(path))
        genre = resolve(values, ctx.mapping)
        if genre is None and values:
            unknown["; ".join(values)] += 1
        elif genre is None:
            missing += 1
        elif values != [genre]:
            changes[(ctx.write(path, genre), "; ".join(values), genre)] += 1

    for (ok, old, new), n in changes.items():
        if ok:
            tag = "WOULD" if ctx.dry_run else "GENRE"
            ctx.log(f"{tag:<8} {rel}  \"{old}\" → \"{new}\" ({count(n, 'track')})")
            ctx.counts["re-tagged"] += n
    for old, n in unknown.items():
        ctx.log(f"UNKNOWN  {rel}  \"{old}\" ({count(n, 'track')})")
    if missing:
        ctx.log(f"NOGENRE  {rel}  ({count(missing, 'track')})")
    ctx.counts["unknown genre"] += sum(unknown.values())
    ctx.counts["without genre"] += missing


@dataclass
class Context:
    mapping: dict
    dry_run: bool
    log: Callable[[str], None]
    cache: MetadataCache | None = None
    counts: Counter = field(default_factory=lambda: Counter(
        {"re-tagged": 0, "unknown genre": 0, "without genre": 0, "failed": 0}))

    def write(self, path, genre):
        """True once `path` carries `genre` (or would, in a dry run)."""
        if self.dry_run:
            return True
        try:
            retag(path, genre)
        except (tags.GenreTagError, OSError) as exc:
            self.counts["failed"] += 1
            self.log(f"ERROR    {path}: {exc}")
            return False
        self.cache.snapshot(path)
        return True


def main(argv=None):
    parser = argparse.ArgumentParser(description="Align the genres with the validated genre list.")
    parser.add_argument("targets", nargs="+", help="Directories to process (wildcards accepted).")
    parser.add_argument("--dry-run", action="store_true", help="Report the changes, write nothing.")
    args = parser.parse_args(argv)
    log = Log()

    path = list_path(state_path())
    if not path.exists():
        log(f"SKIPPED  no genre list at {path}")
        return 0
    try:
        ctx = Context(load(path), args.dry_run, log)
    except GenreListError as exc:
        log(f"ERROR    {exc}")
        return 2

    stopped = False
    with MetadataCache(state_path()) as ctx.cache:
        for folder, files in album_folders(args.targets, log):
            stopped = STOP.is_set()
            if stopped:
                log("STOP     requested: the albums left are aligned on the next pass")
                break
            process(folder, [p for p in files if os.path.splitext(p)[1].lower() in AUDIO_EXT], ctx)
    return finish("Genres", dict(ctx.counts), stopped, log)


if __name__ == "__main__":
    handle_stop_signals()
    sys.exit(main())
