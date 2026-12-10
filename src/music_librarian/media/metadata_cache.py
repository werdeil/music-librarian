"""Each music file's metadata (tags.read_snapshot) kept in metadata.db in the state folder,
so a pass only reads the files whose size, mtime or ctime changed.

The cache is state, not the library: dry runs write it too.
"""
import json
import os
import sqlite3
from pathlib import Path

from music_librarian.core.files import AUDIO_EXT
from music_librarian.media import tags

FILE = "metadata.db"
VERSION = 8  # bumped when read_snapshot returns other fields
NAMES_VERSION = 2  # bumped when tags.tag_names returns other names
COMMIT_EVERY = 200


class MetadataCache:
    """Use as a context manager: what was read is committed on exit, even on an error.

    With `force`, every file is read again once, whatever the cache holds.
    """

    def __init__(self, state_dir: Path, force=False):
        self.force = force
        Path(state_dir).mkdir(parents=True, exist_ok=True)
        # paths are stored as bytes: a non-UTF-8 file name is a valid key too
        self.db = sqlite3.connect(Path(state_dir) / FILE, timeout=60)
        self.db.execute("PRAGMA journal_mode=WAL")
        # ctime too: a tagger can restore the mtime of a file whose size did not change
        self.db.execute("CREATE TABLE IF NOT EXISTS files (path BLOB PRIMARY KEY, mtime_ns INTEGER, "
                        "ctime_ns INTEGER, size INTEGER, version INTEGER, snapshot TEXT)")
        # kept apart from files: the dashboard loads every snapshot but never these names, and an older
        # version, which knows no such table, inserts six columns into files
        self.db.execute("CREATE TABLE IF NOT EXISTS tag_names (path BLOB PRIMARY KEY, mtime_ns INTEGER, "
                        "ctime_ns INTEGER, size INTEGER, version INTEGER, names TEXT)")
        self.read_from_disk = self.from_cache = self.pending = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def snapshot(self, path):
        """tags.read_snapshot(path), from the cache when the file is unchanged and its tag names were read
        with it; None if unreadable."""
        key = os.fsencode(os.path.abspath(path))
        try:
            st = os.stat(key)
        except OSError:
            return None
        stamp = (st.st_mtime_ns, st.st_ctime_ns, st.st_size)
        row = self.db.execute("SELECT f.mtime_ns, f.ctime_ns, f.size, f.version, n.mtime_ns, n.ctime_ns, "
                              "n.size, n.version, f.snapshot FROM files f LEFT JOIN tag_names n "
                              "ON n.path = f.path WHERE f.path = ?", (key,)).fetchone()
        if row and row[:8] == (*stamp, VERSION, *stamp, NAMES_VERSION) and not self.force:
            self.from_cache += 1
            return json.loads(row[8])
        snap, names = tags.read(path)
        self._keep(key, stamp, snap, names)
        self.read_from_disk += 1
        self.pending += 1
        if self.pending >= COMMIT_EVERY:
            self.commit()
        return snap

    def _keep(self, key, stamp, snap, names, encoded=False):
        snap, names = (snap, names) if encoded else (json.dumps(snap), json.dumps(names))
        self.db.execute("INSERT OR REPLACE INTO files (path, mtime_ns, ctime_ns, size, version, snapshot) "
                        "VALUES (?, ?, ?, ?, ?, ?)", (key, *stamp, VERSION, snap))
        self.db.execute("INSERT OR REPLACE INTO tag_names VALUES (?, ?, ?, ?, ?, ?)",
                        (key, *stamp, NAMES_VERSION, names))

    def tag_names(self, path):
        """The names of the tags `path` held when its snapshot was last read (tags.tag_names); None
        when they were not read with it, or the file is unreadable."""
        row = self.db.execute("SELECT n.names FROM files f JOIN tag_names n ON n.path = f.path "
                              "AND (n.mtime_ns, n.ctime_ns, n.size) = (f.mtime_ns, f.ctime_ns, f.size) "
                              "WHERE f.path = ? AND n.version = ?",
                              (os.fsencode(os.path.abspath(path)), NAMES_VERSION)).fetchone()
        return json.loads(row[0]) if row else None

    def moved(self, src, dst):
        """The snapshot of `src` given to `dst`, where it was moved, if the file's mtime and size
        are still the ones read, else `dst` read."""
        row = self.db.execute("SELECT f.mtime_ns, f.size, f.version, n.mtime_ns, n.size, n.version, "
                              "f.snapshot, n.names FROM files f LEFT JOIN tag_names n ON n.path = f.path "
                              "WHERE f.path = ?", (os.fsencode(os.path.abspath(src)),)).fetchone()
        self.forget(src)
        key = os.fsencode(os.path.abspath(dst))
        try:
            st = os.stat(key)
        except OSError:
            return
        # a move changes the ctime: the mtime and size alone tell the file is the one read
        read = (st.st_mtime_ns, st.st_size)
        if row and row[:6] == (*read, VERSION, *read, NAMES_VERSION) and not self.force:
            self._keep(key, (st.st_mtime_ns, st.st_ctime_ns, st.st_size), row[6], row[7], encoded=True)
        else:
            self.snapshot(dst)

    def forget(self, path):
        key = os.fsencode(os.path.abspath(path))
        self.db.execute("DELETE FROM files WHERE path = ?", (key,))
        self.db.execute("DELETE FROM tag_names WHERE path = ?", (key,))

    def cached(self, root):
        """(path, snapshot) of every file under `root` in the cache, as last read; None if unreadable."""
        prefix = os.fsencode(os.path.join(os.path.abspath(root), ""))
        for key, snap in self.db.execute("SELECT path, snapshot FROM files"):
            if key.startswith(prefix):
                yield os.fsdecode(key), json.loads(snap)

    def cached_since(self, root, known):
        """(path, row, snapshot) of every file under `root` in the cache, as cached() reads them, `row`
        what changes when its row is written again; the snapshot is None, not read, for a path that
        `known` ({path: row}) holds at that same row."""
        prefix = os.fsencode(os.path.join(os.path.abspath(root), ""))
        for key, *row, snap in self.db.execute("SELECT path, mtime_ns, ctime_ns, size, version, snapshot "
                                               "FROM files"):
            if key.startswith(prefix):
                path, row = os.fsdecode(key), tuple(row)
                yield path, row, None if known.get(path) == row else json.loads(snap)

    def in_folder(self, folder):
        """(path, snapshot) of every file directly in `folder` in the cache, as last read."""
        prefix = os.fsencode(os.path.join(os.path.abspath(folder), ""))
        # the paths starting with the prefix, which ends in "/", sort between it and the same ending in "0"
        for key, snap in self.db.execute("SELECT path, snapshot FROM files WHERE path >= ? AND path < ?",
                                         (prefix, prefix[:-1] + b"0")):
            if b"/" not in key[len(prefix):]:
                yield os.fsdecode(key), json.loads(snap)

    def paths(self, root):
        """The path of every file under `root` in the cache."""
        prefix = os.fsencode(os.path.join(os.path.abspath(root), ""))
        for (key,) in self.db.execute("SELECT path FROM files"):
            if key.startswith(prefix):
                yield os.fsdecode(key)

    def count(self, root):
        """How many files under `root` the cache holds."""
        return sum(1 for _ in self.paths(root))

    def prune(self, root, files):
        """Drop the files under `root` that are not in `files` (moved or deleted); return how many."""
        prefix = os.fsencode(os.path.join(os.path.abspath(root), ""))
        keep = {os.fsencode(os.path.abspath(f)) for f in files}
        gone = [(k,) for (k,) in self.db.execute("SELECT path FROM files")
                if k.startswith(prefix) and k not in keep]
        self.db.executemany("DELETE FROM files WHERE path = ?", gone)
        self.db.execute("DELETE FROM tag_names WHERE path NOT IN (SELECT path FROM files)")
        self.commit()
        return len(gone)

    def commit(self):
        self.db.commit()
        self.pending = 0

    def close(self):
        try:
            self.commit()
        finally:
            self.db.close()


def read_back(state_dir, paths=(), moves=(), root=None):
    """The cache brought up to date with what a pass did to the music files: `paths` it wrote read
    again, each of `moves` (src, dst) followed to where it went; those outside `root` left out."""
    music = lambda path: os.path.splitext(path)[1].lower() in AUDIO_EXT
    inside = lambda path: root is None or Path(path).is_relative_to(root)
    with MetadataCache(state_dir) as cache:
        for src, dst in moves:
            if music(dst) and inside(dst):
                cache.moved(src, dst)
            elif music(dst):
                cache.forget(src)
        for path in paths:
            if music(path) and inside(path):
                cache.snapshot(path)


def genres(snap):
    """The non-empty genre values of a snapshot, [] for an unreadable file."""
    return [v.strip() for v in (snap or {}).get("tags", {}).get("genre", []) if v.strip()]


def metadata(snap):
    """{artist, title, album, duration} of a snapshot, or None for an unreadable file."""
    if snap is None:
        return None

    def first(key):
        values = snap["tags"].get(key)
        return values[0] if values else None

    return {"artist": first("artist"), "title": first("title"), "album": first("album"),
            "duration": snap["duration"]}
