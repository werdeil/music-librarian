"""
cover files — each album's folder.jpg put in place from the best image at hand, before
enrich.covers embeds it into the tracks.

For each album folder, the cheapest action that leaves the best image as folder.jpg. Images are
compared on their smaller side; an embedded cover counts only as a JPEG, the largest of the
album's tracks, read from the metadata cache (a dry run opens no audio file):

  keep             folder.jpg (whatever its case) is a JPEG and the tags hold nothing better;
  upgrade          the tags hold a JPEG at least 10 px larger: it replaces folder.jpg;
  rename           the image ranked first by name (RANKS) is a JPEG no worse than the tags:
                   renamed folder.jpg;
  from-tags        the tags beat that JPEG, or the folder only holds images of other names:
                   folder.jpg written from the tags, the other images kept;
  png-from-tags    the image ranked first is a PNG and the tags are at least as large;
  png-convert      else that PNG converted to JPEG with ffmpeg, the PNG kept;
  empty-from-tags  no image in the folder, a cover in the tags;
  impossible       no cover anywhere, counted.

A name ranks by the first of RANKS it is (`cover.jpg`) or starts with (`cover-front.png`, not
`covers.jpg` nor `artist.jpg`), the exact name first; at equal rank the larger file. The format is
read from the bytes, never from the name. A folder.jpg replaced (upgraded, or no JPEG) goes to
state/covers/ as cover.py's does. Each image written is staged in state/covers/ and read back,
moved beside folder.jpg and read back again (a JPEG of the expected size), then swapped in: every
move is journaled, so `undo` puts the folder back as it was.

Exit codes: 0 = OK, 2 = an album failed, 4 = stopped before the end.
"""
import os
import secrets
import shlex
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from music_librarian.core.files import relative
from music_librarian.core.journal import Journal, move_file
from music_librarian.core.lock import EXIT_STOPPED, STOP
from music_librarian.enrich.common import album_folders
from music_librarian.media import artwork, tags
from music_librarian.media.artwork import COVER, KEPT
from music_librarian.media.metadata_cache import MetadataCache

RANKS = ("folder", "cover", "front", "albumart", "albumartsmall", "album", "artwork", "art", "sleeve",
         "case", "scan", "thumb")
IMAGE_EXT = {".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff"}
MARGIN = 10   # pixels on the smaller side
KEEP, UPGRADE, RENAME, FROM_TAGS = "keep", "upgrade", "rename", "from-tags"
PNG_FROM_TAGS, PNG_CONVERT, EMPTY_FROM_TAGS, IMPOSSIBLE = (
    "png-from-tags", "png-convert", "empty-from-tags", "impossible")
ACTIONS = (KEEP, UPGRADE, RENAME, FROM_TAGS, PNG_FROM_TAGS, PNG_CONVERT, EMPTY_FROM_TAGS, IMPOSSIBLE)


@dataclass(frozen=True)
class Image:
    """An image of the folder (`path`), or the tags' cover (`path` the track holding it)."""
    path: Path
    fmt: str
    width: int
    height: int
    size: int = 0

    @property
    def side(self):
        return min(self.width, self.height)

    def __str__(self):
        return f"{self.width}x{self.height}"


@dataclass
class Album:
    """What the folder holds: its folder.jpg if a JPEG (`current`), the file named so otherwise
    (`misnamed`), the JPEG and PNG images ranked by name (`candidates`), whether it holds any other
    image (`others`), and the tags' best cover (`tagged`)."""
    folder: Path
    current: Image | None = None
    misnamed: Path | None = None
    candidates: list = field(default_factory=list)
    others: bool = False
    tagged: Image | None = None


def rank(stem):
    """(the index in RANKS; 0 for an exact name, 1 for a prefix) of a file name's stem, or None."""
    low = stem.lower()
    if low in RANKS:
        return RANKS.index(low), 0
    for i, name in enumerate(RANKS):
        # a lowercase letter after the prefix makes another word: covers, artist
        if low.startswith(name) and not stem[len(name):][:1].islower():
            return i, 1
    return None


def read_image(path: Path):
    """The Image of the file, from its bytes, or None when they are not one."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    dims = artwork.image_size(data)
    return Image(path, *dims, size=len(data)) if dims else None


def best_tagged(files, cache):
    """The largest JPEG cover embedded in the tracks, as an Image of the track holding it."""
    found = []
    for path in files:
        measured = (cache.snapshot(path) or {}).get("artwork")
        if artwork.side(measured) and measured["format"] == "jpeg":
            found.append(Image(Path(path), "jpeg", measured["width"], measured["height"]))
    return max(found, key=lambda i: (i.side, i.width * i.height), default=None)


def survey(folder: Path, files, cache):
    album = Album(folder, tagged=best_tagged(files, cache))
    ranked = []
    for entry in sorted(os.scandir(folder), key=lambda e: e.name):
        name = Path(entry.name)
        if name.name.startswith(".") or name.suffix.lower() not in IMAGE_EXT or not entry.is_file():
            continue
        path, place = folder / entry.name, rank(name.stem)
        image = read_image(path) if place else None
        if name.name.lower() == COVER:
            if image and image.fmt == "jpeg":
                album.current = image
                continue
            album.misnamed = path
        if image and image.fmt in ("jpeg", "png"):
            ranked.append((place, -image.size, image))
        elif name.name.lower() != COVER:
            album.others = True
    album.candidates = [image for *_key, image in sorted(ranked, key=lambda r: r[:2])]
    return album


def better(tagged, image):
    return tagged is not None and tagged.side >= image.side + MARGIN


def decide(album: Album):
    """(action, the Image that becomes folder.jpg, or None)."""
    tagged = album.tagged
    if album.current:
        return (UPGRADE, tagged) if better(tagged, album.current) else (KEEP, album.current)
    if album.candidates:
        top = album.candidates[0]
        if top.fmt == "jpeg":
            return (FROM_TAGS, tagged) if better(tagged, top) else (RENAME, top)
        return (PNG_FROM_TAGS, tagged) if tagged and tagged.side >= top.side else (PNG_CONVERT, top)
    if tagged:
        return (FROM_TAGS if album.others else EMPTY_FROM_TAGS), tagged
    return IMPOSSIBLE, None


def described(action, album, source):
    """What the action does, as its log line shows it."""
    top = album.candidates[0] if album.candidates else None
    if action == UPGRADE:
        return f"{album.current.path.name} {album.current} → {source} from the tags"
    if action == RENAME:
        return f"{source.path.name} → {COVER}  {source}"
    if action == PNG_CONVERT and source.path == album.misnamed:
        return f"{source.path.name} is a PNG, converted to JPEG  {source}"
    if action == PNG_CONVERT:
        return f"{source.path.name} converted → {COVER}  {source}"
    line = f"{COVER} from the tags  {source}"
    return f"{line}, {top.path.name} {top} kept" if top else line


class NotWritten(Exception):
    """An image that did not read back as the JPEG expected."""


def checked(path: Path, expected: Image):
    dims = artwork.image_size(path.read_bytes())
    if dims != ("jpeg", expected.width, expected.height):
        raise NotWritten(f"{path.name} reads back as {dims or 'no image'}, not a {expected} JPEG")


def stamp():
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(4)}"


def set_aside(previous: Path, state_dir, mark, journal):
    kept = state_dir / KEPT
    move_file(previous, kept / f"{mark}-previous{previous.suffix.lower()}", journal)


def write(folder: Path, data, expected: Image, previous, state_dir, journal):
    """`data` put as folder.jpg: staged in the state folder, moved beside folder.jpg and read back
    each time, then swapped in, `previous` set aside first. Raises NotWritten."""
    kept = state_dir / KEPT
    kept.mkdir(parents=True, exist_ok=True)
    mark = stamp()
    staged = kept / f"{mark}.jpg"
    staged.write_bytes(data)
    try:
        checked(staged, expected)
    except NotWritten:
        staged.unlink()
        raise
    beside = folder / f".{mark}.jpg"   # hidden: no tool takes it for an image of the album
    move_file(staged, beside, journal)
    try:
        checked(beside, expected)
    except NotWritten:
        move_file(beside, kept / f"{mark}-refused.jpg", journal)
        raise
    if previous is not None:
        set_aside(previous, state_dir, mark, journal)
    move_file(beside, folder / COVER, journal)


def tag_bytes(tagged: Image):
    data = tags.read_cover(str(tagged.path))
    if not data:
        raise NotWritten(f"{tagged.path.name} holds no cover any more")
    return data


def carry_out(action, album: Album, source: Image, state_dir, journal):
    previous = album.current.path if action == UPGRADE else album.misnamed
    if action == RENAME:
        if previous is not None:
            set_aside(previous, state_dir, stamp(), journal)
        move_file(source.path, album.folder / COVER, journal)
        return
    if action == PNG_CONVERT:
        try:
            data, _dims = artwork.as_jpeg(source.path.read_bytes())
        except artwork.NotAnImage as e:
            raise NotWritten(f"{source.path.name} cannot be converted: {e}") from e
    else:
        data = tag_bytes(source)
    write(album.folder, data, source, previous, state_dir, journal)


def albums(scan, state_dir):
    """The Album of each folder holding music under the paths of `scan`."""
    with MetadataCache(state_dir) as cache:
        for folder, files in album_folders(list(map(str, scan))):
            yield survey(Path(folder), files, cache)


def cover_files_pass(opts, log):
    """A cover files pass over `opts` (a split.library.CreditOptions), without taking the lock: the
    caller holds it when `opts.apply`."""
    started = time.time()
    log(f"[{'APPLY' if opts.apply else 'DRY-RUN'}] cover files: {', '.join(map(str, opts.scan))}")
    stats = Counter()
    journal = Journal(opts.state_dir, dict(root=str(opts.root), started=started, argv=sys.argv[1:]))
    stopped = False
    for album in albums(opts.scan, opts.state_dir):
        if opts.apply and STOP.is_set():
            log("STOP     requested: the next albums are left for the next pass")
            stopped = True
            break
        stats["albums"] += 1
        action, source = decide(album)
        stats[action] += 1
        rel = relative(album.folder, opts.root)
        if action == KEEP:
            continue
        if action == IMPOSSIBLE:
            log(f"MISSING  (no cover in the folder nor in the tags)  {rel}")
            continue
        log(f"COVER    ({action})  {described(action, album, source)}  {rel}")
        if not opts.apply:
            continue
        try:
            carry_out(action, album, source, opts.state_dir, journal)
        except (NotWritten, OSError) as e:
            log(f"ERROR    ({e})  {rel}")
            stats["failed"] += 1
    journal.close()
    log("\n--- Cover files summary ---")
    for key in ("albums", *ACTIONS, "failed"):
        if stats[key]:
            log(f"{key:>20}: {stats[key]}")
    if journal.path:
        log(f"{'journal':>20}: {journal.path}")
        log(f"{'undo':>20}: music-librarian undo {shlex.quote(str(journal.path))} "
            f"--root {shlex.quote(str(opts.root))} --apply")
    return EXIT_STOPPED if stopped else 2 if stats["failed"] else 0
