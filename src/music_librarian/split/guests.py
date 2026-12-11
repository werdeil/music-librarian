"""The tracks whose title names a guest the artist lacks, kept as they are in feat-kept.txt in the
state folder.

A line names a track by its artist and title, ARTIST — TITLE, the artist's names joined with "; ".
Both are compared without case or accents, an em dash in one as a hyphen: the mark holds for every
track of that artist and title, wherever it is filed, and is lost when either changes.
"""
import os
import unicodedata
from pathlib import Path

from music_librarian.split.rules import LYRION_SEPARATOR, guests_missing, names_of

FILE = "feat-kept.txt"
SEPARATOR = "—"
HEADER = """\
# Tracks whose title names a guest the artist lacks, kept as they are, one per line:
# ARTIST — TITLE
"""


def _fold(text):
    text = unicodedata.normalize("NFKD", text.replace(SEPARATOR, "-").casefold())
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def artist_of(values):
    """The artist tag's values as a line names them."""
    return LYRION_SEPARATOR.join(n for v in values for n in names_of(v))


def _key(artist, title):
    return _fold(LYRION_SEPARATOR.join(names_of(artist))), _fold(title)


def line(artist, title):
    """The line naming the tracks of `artist` (as artist_of gives it) and `title`."""
    return f" {SEPARATOR} ".join(v.replace(SEPARATOR, "-").strip() for v in (artist, title))


def _fields(text):
    """[artist, title] of a line as written, None for a comment, a blank line or one that cannot be read."""
    if not text.strip() or text.lstrip().startswith("#"):
        return None
    parts = [p.strip() for p in text.split(SEPARATOR)]
    return parts if len(parts) == 2 and all(parts) else None


def check(text):
    """[(line number, "unreadable", {})] of the file's text, for each line that is not ARTIST — TITLE."""
    return [(n, "unreadable", {}) for n, written in enumerate(text.splitlines(), 1)
            if written.strip() and not written.lstrip().startswith("#") and _fields(written) is None]


def entries(state_dir: Path):
    """The file's tracks as written, (artist, title), in order; unreadable lines left out."""
    return [tuple(f) for f in map(_fields, _lines(Path(state_dir) / FILE)) if f]


class Kept:
    """The tracks of the file, read once."""

    def __init__(self, state_dir: Path):
        self.keys = {_key(*f) for f in map(_fields, _lines(Path(state_dir) / FILE)) if f}

    def holds(self, artist, title):
        return _key(artist, title) in self.keys

    def listed(self, tracks):
        """[(file name, artist as artist_of gives it, title, the guests its title names that its artist
        lacks, whether it is kept)] of `tracks`, [(file name, {"title": [..], "artist": [..]} or None
        when unreadable)], whose title names such a guest."""
        out = []
        for name, values in tracks:
            title = next(iter(values["title"]), "") if values else ""
            missing = guests_missing(title, values["artist"]) if values else []
            if missing:
                artist = artist_of(values["artist"])
                out.append((name, artist, title, missing, self.holds(artist, title)))
        return out


def keep(state_dir: Path, tracks):
    """Add to the file the tracks of `tracks`, [(artist, title)], it does not hold yet."""
    path, held, new = Path(state_dir) / FILE, Kept(state_dir), {}
    for artist, title in tracks:
        if not held.holds(artist, title):
            new.setdefault(_key(artist, title), line(artist, title))
    if new:
        _write(path, (_lines(path) or HEADER.splitlines()) + list(new.values()))


def release(state_dir: Path, artist, title):
    """Remove from the file every line naming the track."""
    path = Path(state_dir) / FILE
    lines = _lines(path)
    kept = [text for text in lines if not ((f := _fields(text)) and _key(*f) == _key(artist, title))]
    if len(kept) != len(lines):
        _write(path, kept)


def _lines(path: Path):
    try:
        return path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []


def _write(path: Path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, path)
