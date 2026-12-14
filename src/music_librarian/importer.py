"""
importer — imports what is dropped in the Inbox into the library.

For each Inbox item (an album folder, or a loose file):
  1. FLAC → ALAC conversion and its checks (media/convert.py);
  2. filing with organize, all or nothing: on any problem the whole item
     goes to _failed/; of several titles, a track keeps the one its file is
     named after;
  3. enrichment (genres, ReplayGain, cover, lyrics) of the target folders only,
     then the dates cut down to their year (dates.py), the release types
     filled in and aligned with their list (releasetypes.py, looked up online
     only with the enrichment), the tags other tools leave removed
     (foreign.py), the values held twice kept once (repeats.py), the split of
     their credits holding several names (split/) and the spellings decided in
     the artist aliases (dedupe/);
  4. the original item (FLAC included) goes to _done/YYYY-MM-DD/, purged
     after 7 days.

Dry run by default. --apply to actually do it.

  music-librarian import            # see what would be done
  music-librarian import --apply    # import

Paths: --inbox / $MUSIC_LIBRARIAN_INBOX, --root / $MUSIC_LIBRARIAN_ROOT.
One --apply pass at a time (lock shared with organize). On SIGTERM or
Ctrl-C, the item being filed is completed; the one being converted and the
following ones stay in the Inbox for the next pass.

Exit codes: 0 = OK, 2 = at least one item failed or an enrichment failed,
3 = another pass is running, 4 = stopped before the end.
"""
import argparse
import contextlib
import os
import shutil
import subprocess
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import partial
from pathlib import Path

from music_librarian import dates, dedupe, enrich, foreign, organize, releasetypes, repeats, split
from music_librarian.core import arguments
from music_librarian.core.files import AUDIO_EXT, is_junk, relative
from music_librarian.core.lock import EXIT_LOCKED, EXIT_STOPPED, STOP, Locked, handle_stop_signals, locked
from music_librarian.core.log import Buffer, Log, count
from music_librarian.core.runs import recorded
from music_librarian.core.state import state_path
from music_librarian.integrations import lyrion
from music_librarian.integrations.lyrion import Lyrion
from music_librarian.media import fields
from music_librarian.media.artwork import COVER
from music_librarian.media.convert import ConversionError, convert, probe
from music_librarian.organize.scan import read_tags
from music_librarian.split.library import CreditOptions

ERRORS, DONE, WORK = "_failed", "_done", "_processing"
UNFILED = "_unfiled"  # side files of a done item that did not follow it
RESERVED = {ERRORS, DONE, WORK}
# audio formats recognized but not handled: the item goes to _failed
OTHER_AUDIO = {".wav", ".aif", ".aiff", ".ogg", ".oga", ".opus", ".wma", ".ape", ".wv",
               ".dsf", ".dff", ".aac", ".m4b", ".mp2", ".mka", ".alac", ".mpc", ".tta"}
# side files that follow the album into the library; the others (.txt, .nfo,
# .log…) stay with the original in _done/
ANNEX_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".pdf", ".lrc", ".cue"}
# covers renamed to folder.jpg (the library's name, and the one enrich/covers.py
# looks for), unless the folder already has one
COVER_NAMES = {"cover.jpg", "cover.jpeg", "front.jpg", "front.jpeg"}
OK, FAILED, STOPPED = "ok", "failed", "stopped"  # outcome of an item


@dataclass
class Options:  # pylint: disable=too-many-instance-attributes  # one per command-line option
    inbox: Path
    root: Path
    apply: bool = False
    settle: float = 10
    keep_days: int = 7
    enrich: bool = True
    split: bool = True
    dedupe: bool = True
    state_dir: Path = field(default_factory=state_path)
    syslog: bool = False
    lyrion: Lyrion | None = None

    def __post_init__(self):
        self.inbox, self.root = Path(self.inbox).resolve(), Path(self.root).resolve()


class Reject(Exception):
    """Problem with an item: it goes to _failed."""


class Stopped(Exception):
    """Stop requested while an item is being prepared: it stays in the Inbox."""


class Item:
    def __init__(self, path: Path):
        self.path = path                      # album folder or loose file
        self.name = path.name
        self.is_dir = path.is_dir()

    def files(self):
        if not self.is_dir:
            return [self.path]
        out = []
        for dirpath, dirnames, filenames in os.walk(self.path):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            out += [Path(dirpath) / n for n in sorted(filenames)]
        return out

    def rel(self, p: Path):
        return p.relative_to(self.path) if self.is_dir else Path(p.name)

    def snapshot(self):
        snap = []
        for p in self.files():
            try:
                st = p.stat()
                snap.append((str(p), st.st_size, st.st_mtime))
            except OSError:
                snap.append((str(p), None, None))
        return snap


def list_items(inbox: Path):
    return [Item(p) for p in sorted(inbox.iterdir())
            if p.name not in RESERVED and not p.name.startswith(".")]


def stable_items(items, settle):
    """Keep the items where no file changed for `settle` seconds (copy
    finished)."""
    if settle <= 0:
        return items, []
    before = {it.name: it.snapshot() for it in items}
    time.sleep(settle)
    ok, busy = [], []
    for it in items:
        (ok if it.snapshot() == before[it.name] else busy).append(it)
    return ok, busy


def free_name(d: Path, name, is_dir=True):
    """d/name, or d/name (2), (3)… if already taken."""
    stem, ext = (name, "") if is_dir else os.path.splitext(name)
    p, i = d / name, 2
    while p.exists():
        p = d / f"{stem} ({i}){ext}"
        i += 1
    return p


def enrich_targets(dirs, log):
    ok = True
    for name, cmd in enrich.enrichers():
        log(f"ENRICH   ({name})  {count(len(dirs), 'folder')}")
        try:
            r = subprocess.run([*cmd, *map(str, dirs)], check=False)
            failed = r.returncode not in (0, EXIT_STOPPED)
        except OSError as e:
            failed = True
            log(f"         {e}")
        if not failed and r.returncode == EXIT_STOPPED:
            log(f"STOP     enrichment {name} stopped: caught up by the weekly pass")
        if failed:
            log(f"FAILED   enrichment {name}: caught up by the weekly pass")
            ok = False
    return ok


def fix_credits(opts, dirs, log):
    """Cuts the dates down to their year, fills the release types in, removes the tags other tools leave,
    rewrites the fields holding a value twice, then splits and unifies the credits of `dirs`, under the
    lock import already holds."""
    ok = True
    for name, wanted, tag_pass, pass_options in (
            ("dates", True, dates.dates_pass, CreditOptions),
            ("release types", True, partial(releasetypes.releasetypes_pass, look_up=opts.enrich),
             CreditOptions),
            ("foreign tags", True, foreign.foreign_pass, CreditOptions),
            ("repeated values", True, repeats.repeats_pass, CreditOptions),
            ("credit split", opts.split, split.split_pass, split.Options),
            ("artist aliases", opts.dedupe, dedupe.dedupe_pass, dedupe.Options)):
        if wanted and not STOP.is_set() and tag_pass(
                pass_options(root=opts.root, paths=dirs, apply=True, state_dir=opts.state_dir), log):
            log(f"FAILED   {name}: caught up by the weekly pass")
            ok = False
    return ok


def organize_paths(opts, paths, apply, log, overrides=None):
    """Files `paths` with organize, under the lock import already holds."""
    return organize.organize_pass(organize.Options(
        root=opts.root, paths=paths, apply=apply, state_dir=opts.state_dir,
        lyrion=opts.lyrion, interruptible=False, overrides=overrides or {}), log)


def named_titles(tracks, log):
    """{path: the title to keep} of `tracks` ({path: name shown}) holding several titles, one of
    which their file is named after."""
    kept = {}
    for p, shown in tracks.items():
        try:
            values = fields.read(p)["title"]
        except Exception:
            continue
        title = len(repeats.once(values)) > 1 and repeats.named_title(values, p)
        if title:
            kept[p] = title
            log(f"TITLE    {shown}: {repeats.shown(values)!r} → {title!r}, as the file is named")
    return kept


def own_copy(p: Path):
    """Replace the hard link `p` by a copy of it, so that a write leaves the original intact."""
    if p.stat().st_nlink > 1:
        tmp = p.with_name(f".{p.name}.copy")
        shutil.copy2(p, tmp)
        os.replace(tmp, p)


@dataclass
class Contents:
    """The files of an item, by what the import does with them."""
    flacs: list = field(default_factory=list)     # converted to ALAC
    audio: list = field(default_factory=list)     # ALAC or MP3, filed as they are
    annexes: list = field(default_factory=list)   # side files that follow the album
    left: list = field(default_factory=list)      # kept with the original in _done/
    junk: list = field(default_factory=list)


def classify(item):
    """The item's Contents. Raises Reject for an unhandled format or an item without audio."""
    c = Contents()
    for p in item.files():
        ext = p.suffix.lower()
        if is_junk(p):
            c.junk.append(p)
        elif ext == ".flac":
            c.flacs.append(p)
        elif ext in AUDIO_EXT:
            if ext == ".m4a":
                codec, _ = probe(p)
                if codec != "alac":
                    raise Reject(f"{p.name}: .m4a in {codec}, not ALAC")
            c.audio.append(p)
        elif ext in OTHER_AUDIO:
            raise Reject(f"{p.name}: format {ext} not handled")
        elif ext in ANNEX_EXT:
            c.annexes.append(p)
        else:
            c.left.append(p)
    if not c.flacs and not c.audio:
        raise Reject("no audio file")
    return c


def annex_names(item, annexes):
    """Relative name of each side file in the library: cover.jpg → folder.jpg."""
    has_cover = {item.rel(p).parent for p in annexes if p.name.lower() == COVER}
    out = {}
    for p in annexes:
        rel = item.rel(p)
        if p.name.lower() in COVER_NAMES and rel.parent not in has_cover:
            has_cover.add(rel.parent)
            rel = rel.with_name(COVER)
        out[p] = rel
    return out


def link_or_copy(src: Path, dst: Path):
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dst)        # same disk: instant, the original stays intact
    except OSError:
        shutil.copy2(src, dst)


def to_errors(opts, item, reason, log):
    log(f"ERROR    {item.name}: {reason}")
    if opts.apply:
        dst = free_name(opts.inbox / ERRORS, item.name, item.is_dir)
        shutil.move(str(item.path), str(dst))
        log(f"         → {dst}")


def process(opts, item, log):
    """Return (OK | FAILED | STOPPED, target folders)."""
    try:
        contents = classify(item)
    except (Reject, subprocess.CalledProcessError, ValueError) as e:
        to_errors(opts, item, e, log)
        return FAILED, set()

    log(f"\n=== {item.name}  ({len(contents.flacs)} FLAC, {len(contents.audio)} ALAC/MP3, "
        f"{count(len(contents.annexes), 'side file')})")
    names = annex_names(item, contents.annexes)
    for p, rel in names.items():
        if rel.name != p.name:
            log(f"COVER    {item.rel(p)} → {rel.name}")
    for p in contents.left:
        log(f"KEPT     {item.rel(p)}: kept with the original in {DONE}/")
    if not opts.apply:
        return preview(opts, item, contents, names, log)

    work = opts.inbox / WORK / item.name
    if work.exists():
        log(f"ERROR    {item.name}: {work} already exists (interrupted pass?), "
            f"item left in place")
        return FAILED, set()
    try:
        build_work(opts, item, contents, names, work, log)
    except (Reject, ConversionError, Stopped, OSError, subprocess.CalledProcessError, ValueError,
            fields.FieldError) as e:
        remove_work(work)
        if isinstance(e, Stopped):
            log(f"STOP     {item.name}: left in the Inbox for the next pass")
            return STOPPED, set()
        to_errors(opts, item, e, log)
        return FAILED, set()

    report = organize_paths(opts, [work], True, log.child("music-librarian"))  # organize's syslog tag
    if report.code:
        log(f"ERROR    {item.name}: filing incomplete, item and {work} left "
            f"in place (journal: {report.journal})")
        return FAILED, set()
    finish(opts, item, contents.junk, work, log)
    return OK, {dst.parent for _, dst in report.done if dst.suffix.lower() in AUDIO_EXT}


def preview(opts, item, contents: Contents, names, log):
    """The dry run of an item: what it would convert, and where organize would file it."""
    for p in contents.flacs:
        log(f"CONVERT  {item.rel(p)}  → .m4a")
    titles = named_titles({p: item.rel(p) for p in contents.flacs + contents.audio}, log)
    overrides = {p: {**read_tags(p), "title": title} for p, title in titles.items()}
    out = Buffer()
    report = organize_paths(opts, [item.path], False, out, overrides)
    if report.code:
        log(out.text().rstrip())
        log(f"ERROR    {item.name}: would go to {ERRORS}/ (see above)")
        return FAILED, set()
    for src, dst in report.moves:
        if src in contents.left:
            continue
        if src.suffix.lower() == ".flac":
            dst = dst.with_suffix(".m4a")
        elif src in names:
            dst = dst.with_name(names[src].name)
        log(f"ORGANIZE {item.rel(src)}\n         → {relative(dst, opts.root)}")
    return OK, set()


def build_work(opts, item, contents: Contents, names, work: Path, log):
    """Fill the work folder with the FLAC converted and the other tracks and side files linked,
    then check that organize files it whole. Raises Stopped, or what makes the item fail."""
    convert_all(item, contents.flacs, work, log)
    for p in contents.audio:
        link_or_copy(p, work / item.rel(p))
    for p, rel in names.items():
        link_or_copy(p, work / rel)
    tracks = [work / item.rel(p).with_suffix(".m4a") for p in contents.flacs]
    tracks += [work / item.rel(p) for p in contents.audio]
    for p, title in named_titles({p: p.relative_to(work) for p in tracks}, log).items():
        own_copy(p)
        fields.write(p, "title", [title])
    out = Buffer()
    if organize_paths(opts, [work], False, out).code:
        log(out.text().rstrip())
        raise Reject("refused by organize (see above)")


def convert_all(item, flacs, work: Path, log):
    """Convert the item's FLAC into the work folder, one per CPU at a time, each logged once done,
    in order. Raises the first file's error, or Stopped when a stop came before the last ended."""
    def one(p):
        if STOP.is_set():
            raise Stopped
        convert(p, work / item.rel(p).with_suffix(".m4a"))

    with ThreadPoolExecutor(max(min(cpus(), len(flacs)), 1)) as pool:
        futures = [pool.submit(one, p) for p in flacs]
        try:
            for p, future in zip(flacs, futures):
                future.result()
                log(f"CONVERT  {item.rel(p)}")
        except BaseException:
            pool.shutdown(cancel_futures=True)
            raise
    if STOP.is_set():
        raise Stopped


def cpus():
    """The CPUs this process may run on."""
    try:
        return len(os.sched_getaffinity(0))
    except AttributeError:
        return os.cpu_count() or 1


def finish(opts, item, junk, work: Path, log):
    """Move the filed item's original to _done/, with what stayed in the work folder (side files
    that did not follow), then remove the work folder."""
    day = opts.inbox / DONE / date.today().isoformat()
    day.mkdir(parents=True, exist_ok=True)
    kept = free_name(day, item.name, item.is_dir)
    for j in junk:
        j.unlink(missing_ok=True)
    shutil.move(str(item.path), str(kept))
    leftovers = [p for p in work.rglob("*") if p.is_file()]
    if leftovers:
        rest = kept / UNFILED if kept.is_dir() else free_name(day, f"{item.name}{UNFILED}")
        for p in leftovers:
            link_or_copy(p, rest / p.relative_to(work))
        log(f"NOTE     {count(len(leftovers), 'unfiled file')} kept in {rest}")
    shutil.rmtree(work)
    remove_work(work)
    log(f"DONE     {item.name} → {kept}")


def remove_work(work: Path):
    """Remove the work folder, and _processing/ once empty."""
    shutil.rmtree(work, ignore_errors=True)
    with contextlib.suppress(OSError):
        work.parent.rmdir()


def purge(opts, log):
    limit = date.today() - timedelta(days=opts.keep_days)
    d = opts.inbox / DONE
    if not d.is_dir():
        return
    for p in sorted(d.iterdir()):
        try:
            day = date.fromisoformat(p.name)
        except ValueError:
            continue
        if p.is_dir() and day < limit:
            log(f"PURGE    {p}")
            if opts.apply:
                shutil.rmtree(p)


def parser(command="import", description="Import the Inbox into the library.", dry_run=True):
    """The import's arguments; without `dry_run` (watch), --apply is accepted but neither shown nor
    needed."""
    ap = arguments.parser(command, description)
    inbox_env = os.environ.get("MUSIC_LIBRARIAN_INBOX")
    ap.add_argument("--inbox", type=Path, default=inbox_env, required=not inbox_env,
                    help="drop folder (default: $MUSIC_LIBRARIAN_INBOX)")
    arguments.add_root(ap, type=Path)
    if dry_run:
        arguments.add_apply(ap)
    else:
        ap.add_argument("--apply", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--settle", type=float, default=10,
                    help="seconds without change before handling an item")
    ap.add_argument("--keep-days", type=int, default=7, help="days _done/ is kept")
    ap.add_argument("--no-enrich", action="store_true", help="without genres/ReplayGain/cover/lyrics")
    ap.add_argument("--no-split", action="store_true", help="without splitting the credits")
    ap.add_argument("--no-dedupe", action="store_true", help="without applying the artist aliases")
    lyrion.add_arguments(ap)
    arguments.add_state_dir(ap)
    arguments.add_syslog(ap, "music-import")
    return ap


def options(args):
    """Options from the arguments of `parser()`."""
    opts = Options(inbox=args.inbox, root=args.root, apply=args.apply, settle=args.settle,
                   keep_days=args.keep_days, enrich=not args.no_enrich, split=not args.no_split,
                   dedupe=not args.no_dedupe, state_dir=state_path(args.state_dir), syslog=args.syslog)
    opts.lyrion = lyrion.from_args(args, opts.root, opts.state_dir)
    return opts


def new_log(opts):
    return Log(opts.syslog, ident="music-import")


def main(argv=None):
    opts = options(parser().parse_args(argv))
    log = new_log(opts)
    return recorded(lambda: lyrion.rescanned(opts.lyrion, run(opts, log), log), log, opts.state_dir, "import",
                    opts.apply)


def run(opts: Options, log):
    """An import pass, under the lock with `apply`."""
    log(f"[{'APPLY' if opts.apply else 'DRY-RUN'}] inbox: {opts.inbox}")
    try:
        with locked(opts.state_dir) if opts.apply else contextlib.nullcontext():
            return import_all(opts, log)
    except Locked as e:
        log(f"LOCKED   another pass is running ({e}), giving up")
        return EXIT_LOCKED


def import_all(opts, log):
    if not opts.root.is_dir():
        log(f"ERROR    library not found: {opts.root}")
        return 2
    if opts.apply:
        for d in ERRORS, DONE:
            (opts.inbox / d).mkdir(parents=True, exist_ok=True)
    elif not opts.inbox.is_dir():
        log("Inbox missing: it will be created with --apply")
        return 0

    purge(opts, log)

    if opts.apply:
        for p in opts.inbox.iterdir():
            if p.is_file() and is_junk(p):
                p.unlink(missing_ok=True)
    items = list_items(opts.inbox)
    if not items:
        log("Inbox empty")
        return 0

    items, busy = stable_items(items, opts.settle)
    for it in busy:
        log(f"WAITING  {it.name}: copy in progress, handled on the next pass")

    counts, targets = defaultdict(int), set()
    for i, it in enumerate(items):
        if STOP.is_set():
            counts["left (stopped)"] += len(items) - i
            log(f"STOP     requested: {count(len(items) - i, 'item')} left for the next pass")
            break
        status, t = process(opts, it, log)
        counts[status] += 1
        targets |= t

    enrich_ok = enrich_imported(opts, sorted(targets), log) if targets else True
    log("\n--- Import summary ---")
    for k, v in (("imported", counts[OK]), ("failed", counts[FAILED]),
                 ("left (stopped)", counts[STOPPED] + counts["left (stopped)"]),
                 ("waiting", len(busy)), ("target folders", len(targets))):
        if v:
            log(f"{k:>20}: {v}")
    if STOP.is_set():
        return EXIT_STOPPED
    return 2 if counts[FAILED] or not enrich_ok else 0


def enrich_imported(opts, dirs, log):
    """Enrich the folders the items were filed into, then fix their credits; return whether
    all of it succeeded. A stop leaves it to the weekly pass."""
    ok = True
    if opts.enrich:
        log("")
        if STOP.is_set():
            log("STOP     enrichment skipped: caught up by the weekly pass")
        else:
            ok = enrich_targets(dirs, log)
    if not STOP.is_set():
        log("")
        ok = fix_credits(opts, dirs, log) and ok
    return ok


if __name__ == "__main__":
    handle_stop_signals()
    sys.exit(main())
