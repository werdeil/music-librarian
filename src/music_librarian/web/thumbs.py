"""The covers the pages show: an album's own, and its card's, scaled down from its folder.jpg and
kept in state/thumbs/ until it changes, so a page of the library sends them without decoding one."""
import hashlib
import os
import threading
import time
from pathlib import Path

from music_librarian.core.files import AUDIO_EXT, is_junk
from music_librarian.media import artwork, tags
from music_librarian.web import library

FOLDER = "thumbs"
SIDE = 400   # px: an album card's 160 to 300 CSS px, on a screen of two pixels a px
CHECK_EVERY = 60   # s between two looks for a new build of the album list


def cover_version(root: Path, rel):
    """What changes when the album's cover does, for its URL: the time of its folder.jpg, else
    of its folder; "" for a folder not in the library. Links are not resolved, as album_folder()
    does: only a time is given away."""
    parts = Path(rel).parts
    if ".." in parts or Path(rel).is_absolute():
        return ""
    folder = root / rel
    try:
        return str(os.stat(folder / artwork.COVER).st_mtime_ns)
    except OSError:
        pass
    try:
        return str((library.cover_file(folder) or folder).stat().st_mtime_ns)
    except OSError:
        return ""


def cover(folder: Path):
    """(bytes, mime type) of the album's folder.jpg, else of the first embedded cover of its
    tracks; None without either."""
    jpg = library.cover_file(folder)
    if jpg is not None:
        return jpg.read_bytes(), "image/jpeg"
    for p in sorted(folder.iterdir()):
        if p.is_file() and p.suffix.lower() in AUDIO_EXT and not is_junk(p):
            data = tags.read_cover(p)
            if data:
                return data, "image/png" if data.startswith(b"\x89PNG") else "image/jpeg"
    return None


def path_of(state_dir: Path, rel):
    return state_dir / FOLDER / f"{hashlib.sha1(rel.encode('utf-8', 'surrogateescape')).hexdigest()}.jpg"


def thumb(state_dir: Path, rel, jpg: Path):
    """The JPEG bytes of the album `rel`'s card cover from its folder.jpg `jpg`: the one kept while
    it has the folder.jpg's time, else made and kept; the folder.jpg itself when already small."""
    version = jpg.stat().st_mtime_ns
    kept = path_of(state_dir, rel)
    try:
        if kept.stat().st_mtime_ns == version:
            return kept.read_bytes()
    except OSError:
        pass
    data = jpg.read_bytes()
    small = artwork.thumbnail(data, SIDE)
    body = small[0] if small else data
    kept.parent.mkdir(parents=True, exist_ok=True)
    staged = kept.with_name(f".{kept.name}.{threading.get_ident()}")
    staged.write_bytes(body)
    os.utime(staged, ns=(version, version))
    os.replace(staged, kept)
    return body


def warm(root: Path, state_dir: Path, rels):
    """Make the card cover of every album folder of `rels` that has a folder.jpg and none kept for
    it, and drop those kept for a folder not among them."""
    wanted = set()
    for rel in rels:
        wanted.add(path_of(state_dir, rel).name)
        try:
            jpg = library.cover_file(root / rel)
            if jpg is not None:
                thumb(state_dir, rel, jpg)
        except OSError:
            continue
        time.sleep(0)
    try:
        with os.scandir(state_dir / FOLDER) as entries:
            gone = [e.path for e in entries if e.name not in wanted and not e.name.startswith(".")]
    except OSError:
        return
    for path in gone:
        Path(path).unlink(missing_ok=True)


def keep_warm(root: Path, state_dir: Path, index, stopped: threading.Event):
    """Run warm() over the albums of `index` (a library.Index) after each of its builds, until
    `stopped` is set, never starting one."""
    warmed = None
    while not stopped.is_set():
        built = index.albums.value
        if built is not None and built is not warmed:
            warm(root, state_dir, [album.folder for album in built.albums])
            warmed = built
        stopped.wait(CHECK_EVERY)
