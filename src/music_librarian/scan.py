"""
scan — read the metadata of the whole library into the metadata cache.

Only the files whose size or modification time changed since they were last
read are opened, and the files gone from the library are dropped, so after a
first full read a scan takes as long as listing the library. Every command that
checks tags (enrich and its tools, import) reads through the same cache. Nothing
in the library is changed. Without a genre list in the state folder, a scan that
went through the whole library writes one: each genre it found, validated.
The summary counts the tracks per genre, then the embedded covers by their smaller side; with --tags,
the names of the tags the tracks hold, format by format, each with the number of tracks holding it.

  music-librarian scan                # refresh state/metadata.db, then the summary
  music-librarian scan --force        # read every file again, whatever the cache holds
  music-librarian scan --tags         # the summary, then the tag names of each format

Exit codes: 0 = OK, 4 = stopped before the end.
"""
import os
import sys
import time
from bisect import bisect_right
from collections import Counter, defaultdict

from music_librarian.core import arguments
from music_librarian.core.lock import EXIT_STOPPED, STOP
from music_librarian.core.log import Log, count
from music_librarian.core.runs import recorded
from music_librarian.core.state import state_path
from music_librarian.enrich.common import album_folders, rough
from music_librarian.media import artwork, metadata_cache
from music_librarian.media.metadata_cache import MetadataCache

PROGRESS_EVERY = 1000
SIDES = ("< 300 px", "300-499 px", "500-799 px", "800-999 px", "1000-1499 px", ">= 1500 px")


def progress(read, seen, total, started):
    """The SCAN line once `read` files were opened, `seen` of `total` gone through."""
    spent = time.time() - started
    line = f"SCAN     {seen}/{count(total, 'file')}, {read} read, {rough(spent)} spent"
    return f"{line}, {rough(spent * (total - seen) / seen)} left" if seen < total else line


def cover_key(measured):
    """The line of the covers' summary an embedded cover's artwork.measure(), None for none, counts
    on: a range of SIDES, "without cover" or "size unknown"."""
    if not measured:
        return "without cover"
    side = artwork.side(measured)
    return "size unknown" if side is None else SIDES[bisect_right(artwork.SIDE_EDGES, side)]


def covers_summary(measured, log):
    """The embedded covers' artwork.measure() of the readable tracks, by smaller side."""
    held = Counter(cover_key(m) for m in measured)
    log("\n--- Embedded covers by smaller side ---")
    for key in (*SIDES, "size unknown", "without cover"):
        if held[key]:
            log(f"{key:>20}: {held[key]}")


def names_summary(per_format, files, log):
    """The tag names held, {format: Counter of names}, format by format, the most frequent first,
    `files` counting the tracks of each format."""
    for ext in sorted(per_format, key=lambda e: (-files[e], e)):
        log(f"\n--- Tag names of {count(files[ext], ext + ' track')} ---")
        for name, n in sorted(per_format[ext].items(), key=lambda kv: (-kv[1], kv[0])):
            log(f"{n:>8}  {name}")


def run(root, state_dir, log, force=False, list_tags=False):
    """Refresh the cache for every music file under `root`; return the exit code."""
    # enrich imports scan, then runs enrich.genres with -m: imported at module level, it would be loaded twice
    from music_librarian.enrich import genres  # pylint: disable=import-outside-toplevel
    per_genre, names = Counter(), Counter()
    per_format, files_per_format = defaultdict(Counter), Counter()
    seen, covers, reported, unreadable = [], [], 0, 0
    folders = list(album_folders([str(root)], log))
    total = sum(len(files) for _folder, files in folders)
    log(f"SCAN     {count(total, 'file')} to go through")
    started = time.time()
    with MetadataCache(state_dir, force) as cache:
        for _folder, files in folders:
            if STOP.is_set():
                log("STOP     requested: the files left are read on the next scan")
                break
            for path in files:
                snap = cache.snapshot(path)
                seen.append(path)
                if snap is None:
                    log(f"ERROR    {path}: no readable tags")
                    unreadable += 1
                else:
                    covers.append(snap.get("artwork"))
                    if list_tags:
                        ext = os.path.splitext(path)[1].lower().lstrip(".")
                        files_per_format[ext] += 1
                        per_format[ext].update(cache.tag_names(path) or ())
                values = metadata_cache.genres(snap)
                per_genre.update(values[:1] or ["(none)"])
                names.update(values)
                if cache.read_from_disk >= reported + PROGRESS_EVERY:
                    reported = cache.read_from_disk
                    log(progress(reported, len(seen), total, started))
        stopped = STOP.is_set()
        removed = 0 if stopped else cache.prune(root, seen)
        read, cached = cache.read_from_disk, cache.from_cache
    seeded = 0 if stopped else genres.seed(genres.list_path(state_dir), names)
    if seeded:
        log(f"GENRES   {count(seeded, 'genre')} of the library written to {genres.list_path(state_dir)}")

    log(f"\n--- Scan summary{' (stopped)' if stopped else ''} ---")
    for key, value in (("files", len(seen)), ("read", read), ("from cache", cached),
                       ("removed", removed), ("unreadable", unreadable)):
        if value or key == "files":
            log(f"{key:>20}: {value}")
    log("\n--- Tracks per genre ---")
    for genre, n in sorted(per_genre.items(), key=lambda kv: (-kv[1], kv[0])):
        log(f"{n:>8}  {genre}")
    covers_summary(covers, log)
    if list_tags:
        names_summary(per_format, files_per_format, log)
    return EXIT_STOPPED if stopped else 0


def main(argv=None):
    ap = arguments.parser("scan", "Read the library's metadata into the metadata cache.")
    arguments.add_root(ap)
    ap.add_argument("--force", action="store_true", help="read every file again, ignoring the cache")
    ap.add_argument("--tags", action="store_true",
                    help="list the names of the tags the tracks hold, format by format, never their values")
    arguments.add_state_dir(ap)
    arguments.add_syslog(ap)
    args = ap.parse_args(argv)
    log, state_dir = Log(args.syslog), state_path(args.state_dir)
    flags = "".join(f" --{name}" for name in ("force", "tags") if getattr(args, name))
    log(f"[SCAN{flags}] {args.root}")
    return recorded(lambda: run(args.root, state_dir, log, args.force, args.tags), log, state_dir, "scan",
                    False)


if __name__ == "__main__":
    sys.exit(main())
