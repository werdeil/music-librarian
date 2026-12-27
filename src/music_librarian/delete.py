"""
delete — takes tracks out of the library, and the folders this leaves empty.

  music-librarian delete PATH...            # dry run
  music-librarian delete "Beyonce/4/01 Run the World.m4a" --apply
  music-librarian delete "Beyonce/4" --apply --yes

PATH is a track or a folder (every track under it) of the library, relative to the root or
absolute. A folder left without any track gives its cover, lyrics and notes files too, then goes
once empty, with the parents this empties; one holding anything else is left with those files.
With --apply, the number of tracks has to be typed before anything is deleted, unless --yes.
What is deleted goes to the state folder (trash/), through the journal: `music-librarian undo`
puts it back for 30 days, after which it is deleted for good.

Exit codes: 0 = OK, 2 = something was refused or failed, 3 = another pass is running,
4 = stopped or not confirmed.
"""
import os
import secrets
import shutil
import sys
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from music_librarian.core import arguments
from music_librarian.core.files import AUDIO_EXT, is_junk, prune_empty, relative
from music_librarian.core.journal import Journal, finish, move_file
from music_librarian.core.lock import STOP, Locked, handle_stop_signals, locked
from music_librarian.core.log import Log, count
from music_librarian.core.runs import recorded
from music_librarian.core.state import state_path
from music_librarian.integrations import lyrion
from music_librarian.integrations.lyrion import Lyrion
from music_librarian.media import metadata_cache
from music_librarian.organize.scan import collect
from music_librarian.split.library import run_locked

TRASH = "trash"
TRASH_DAYS = 30
SIDE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".heic", ".lrc", ".txt", ".nfo", ".cue", ".log",
            ".m3u", ".m3u8", ".pdf"}


@dataclass
class Target:
    """A track to delete. With `seen`, its stamp() when it was picked: one changed since is refused."""
    path: Path
    seen: tuple | None = None


@dataclass
class Options:
    root: Path
    targets: list = field(default_factory=list)
    apply: bool = False
    state_dir: Path = field(default_factory=state_path)
    lyrion: Lyrion | None = None
    confirm: Callable[[int], bool] | None = None   # asked with the number of tracks, before deleting them

    def __post_init__(self):
        self.root = Path(self.root).resolve()
        for target in self.targets:
            target.path = located(self.root, target.path)


@dataclass
class Plan:
    """The tracks to delete, the side files that go with them and the folders this empties."""
    tracks: list
    sides: list
    folders: list
    refused: int = 0


def located(root: Path, path):
    """`path` from the root, its folder resolved but not the file itself, which may be a link."""
    path = root / path
    return path.parent.resolve() / path.name if path.name not in ("", "..") else path.resolve()


def stamp(path: Path):
    """(size, mtime in ns) of a file, or None once it is gone."""
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns


def is_track(path: Path):
    return path.suffix.lower() in AUDIO_EXT and not is_junk(path)


def by_depth(tracks, root: Path):
    """The folders of the tracks, the root left out, the deepest first: one may empty the next."""
    return sorted({p.parent for p in tracks} - {root}, key=lambda d: (-len(d.parts), d))


def side_files(folder: Path, going=frozenset()):
    """The files that go with the last track of `folder`, once those `going` are out; None while it
    keeps a track, a folder or a file of another kind, which keeps them there."""
    left = [p for p in sorted(folder.iterdir()) if p not in going and not is_junk(p)]
    if all(p.is_file() and p.suffix.lower() in SIDE_EXT for p in left):
        return left
    return None


def emptied(folder: Path, gone, root: Path):
    """`folder`, then its parents holding nothing but it and what is in `gone`, below the root."""
    out = [folder]
    while (parent := out[-1].parent) != root and all(p == out[-1] or p in gone for p in parent.iterdir()):
        out.append(parent)
    return out


def plan(opts: Options, log):
    """The Plan of the pass, each file logged; nothing is changed."""
    tracks, refused = [], 0
    for target in opts.targets:
        path, rel = target.path, relative(target.path, opts.root)
        why = "not a track of the library" if not path.is_relative_to(opts.root) or not is_track(path) \
            else "file missing" if not path.is_file() \
            else "changed since it was picked" if target.seen and tuple(target.seen) != stamp(path) else None
        if why:
            log(f"REFUSED  ({why})  {rel}")
            refused += 1
        elif path not in tracks:
            log(f"DELETE   {rel}")
            tracks.append(path)
    going, sides, folders = set(tracks), [], []
    for folder in by_depth(tracks, opts.root):
        found = side_files(folder, going)
        if found is None:
            continue
        for path in found:
            log(f"DELETE   (no track left beside it)  {relative(path, opts.root)}")
        sides += found
        going.update(found)
        empty = emptied(folder, going, opts.root)
        going.update(empty)
        folders += empty
    folders.sort()
    for folder in folders:
        log(f"FOLDER   (left empty)  {relative(folder, opts.root)}")
    return Plan(tracks, sides, folders, refused)


def to_trash(path: Path, opts: Options, batch: Path, journal, log):
    """The file moved to the trash's `batch`, under its path in the library; where it went, None
    once it failed, the file left in place."""
    kept = batch / path.relative_to(opts.root)
    try:
        move_file(path, kept, journal)
    except OSError as e:
        if os.path.lexists(path):
            kept.unlink(missing_ok=True)
        log(f"ERROR    ({e.strerror or e})  {relative(path, opts.root)}")
        return None
    return kept


def carry_out(opts: Options, planned: Plan, journal, log, stats):
    """Move what is planned to the trash; whether a stop cut it short."""
    batch = opts.state_dir / TRASH / f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(4)}"
    moves, stopped = [], False
    for i, path in enumerate(planned.tracks):
        if STOP.is_set():
            log(f"STOP     requested: {count(len(planned.tracks) - i, 'track')} not deleted")
            stopped = True
            break
        kept = to_trash(path, opts, batch, journal, log)
        if kept is None:
            stats["errors"] += 1
        else:
            moves.append((path, kept))
    stats["deleted"] = len(moves)
    for folder in by_depth([src for src, _ in moves], opts.root):
        for path in side_files(folder) or ():
            if to_trash(path, opts, batch, journal, log) is None:
                stats["errors"] += 1
            else:
                stats["side files"] += 1
        if all(is_junk(p) and p.is_file() for p in folder.iterdir()):
            for junk in folder.iterdir():
                junk.unlink(missing_ok=True)
        stats["folders removed"] += prune_empty(folder, {opts.root})
    metadata_cache.read_back(opts.state_dir, (), moves, opts.root)
    if moves and opts.lyrion is not None:
        opts.lyrion.moved = True   # for lyrion.rescan(), which note() only asks for files brought in
    return stopped


def delete_pass(opts: Options, log):
    """A delete pass, without taking the lock: the caller holds it when `opts.apply`."""
    started = time.time()
    log(f"[{'APPLY' if opts.apply else 'DRY-RUN'}] deleting from {opts.root}")
    stats = defaultdict(int)
    planned = plan(opts, log)
    stats["refused"] = planned.refused
    journal = Journal(opts.state_dir, dict(root=str(opts.root), started=started, argv=sys.argv[1:]))
    stopped = False
    if not opts.apply:
        stats["to delete"], stats["side files"] = len(planned.tracks), len(planned.sides)
        stats["folders to remove"] = len(planned.folders)
    elif planned.tracks and opts.confirm and not opts.confirm(len(planned.tracks)):
        log("STOP     not confirmed: nothing deleted")
        stopped = True
    elif planned.tracks:
        lyrion.await_scan(opts.lyrion, True, log)
        stopped = carry_out(opts, planned, journal, log, stats)
    journal.close()
    log("\n--- Delete summary ---")
    for key in ("to delete", "deleted", "side files", "folders to remove", "folders removed", "refused",
                "errors"):
        if stats[key]:
            log(f"{key:>20}: {stats[key]}")
    return finish(journal, opts.root, log, stats, stopped) or (2 if stats["refused"] else 0)


def run(opts: Options, log):
    """A delete pass, under the lock with `apply`."""
    return run_locked(delete_pass, opts, log)


def empty_trash(state_dir: Path, log):
    """Delete for good what went to the trash over TRASH_DAYS ago; False when another pass holds
    the lock, the trash then left as it is."""
    trash = state_dir / TRASH
    if not trash.is_dir():
        return True
    limit = time.time() - TRASH_DAYS * 86400
    try:
        with locked(state_dir):
            old = [batch for batch in trash.iterdir() if batch.is_dir() and batch.stat().st_mtime < limit]
            for batch in old:
                shutil.rmtree(batch, ignore_errors=True)
    except Locked:
        return False
    if old:
        log(f"TRASH    emptied of {count(len(old), 'deletion')} older than {TRASH_DAYS} days")
    return True


def targets(root: Path, paths, log):
    """The Targets of the paths given, a folder standing for every track under it; None once one is
    refused for holding the whole library."""
    out = []
    for given in paths:
        path = located(root, given)
        if path.is_dir():
            if root.is_relative_to(path.resolve()):
                log(f"REFUSED  (the whole library)  {given}")
                return None
            out += [Target(p) for p in collect([path]) if is_track(p)]
        else:
            out.append(Target(path))
    return out


def typed(n):
    """Whether the number of tracks was typed back."""
    try:
        return input(f"Type {n} to delete {count(n, 'track')}: ").strip() == str(n)
    except EOFError:
        return False


def main(argv=None):
    ap = arguments.parser("delete", "Delete tracks, and the folders this leaves empty.")
    arguments.add_root(ap)
    ap.add_argument("paths", nargs="+", help="tracks or folders of the library, from its root or absolute")
    ap.add_argument("--yes", action="store_true", help="with --apply, delete without asking")
    arguments.add_apply(ap, "delete the tracks, once confirmed")
    lyrion.add_arguments(ap)
    arguments.add_state_dir(ap)
    arguments.add_syslog(ap)
    args = ap.parse_args(argv)
    log = Log(args.syslog)
    if args.apply and not args.yes and not sys.stdin.isatty():
        log("ERROR    --apply asks to confirm: run it in a terminal, or with --yes")
        return 2
    root = Path(args.root).resolve()
    found = targets(root, args.paths, log)
    if found is None:
        return 2
    opts = Options(root=root, targets=found, apply=args.apply, state_dir=state_path(args.state_dir),
                   confirm=None if args.yes else typed)
    opts.lyrion = lyrion.from_args(args, opts.root, opts.state_dir)
    return recorded(lambda: lyrion.rescanned(opts.lyrion, run(opts, log), log), log, opts.state_dir, "delete",
                    opts.apply)


if __name__ == "__main__":
    handle_stop_signals()
    sys.exit(main())
