"""
enrich — enrichment pass over the whole library (weekly).

Each tool only handles what is missing or off:
  - genres:     enrich/genres.py, only the files whose genre is not in the
                validated list's spelling (unknown genres are reported;
                --no-genres to leave them);
  - replaygain: enrich/replaygain.py, only the files without gain (--no-replaygain
                to leave them);
  - cover-files: enrich/cover_files.py, each album's folder.jpg put in place from the
                best image at hand, renamed, converted or written from the tags;
  - covers:     enrich/covers.py, only where folder.jpg differs from the embedded
                cover (--no-covers to leave both cover steps);
  - lyrics:     enrich/lyrics.py, only the files without lyrics (this is what
                catches lyrics published after the import; --no-lyrics to leave
                them, the slowest tool as it looks each file up online);
  - dates:      dates.py, a whole date cut down to its year, the original and
                recording dates removed (--no-dates to leave them);
  - releasetypes: releasetypes.py, the release types aligned with their validated
                list (unknown types are reported), a missing one filled from the
                album's tracks or looked up online (--no-releasetypes to leave them);
  - foreign:    foreign.py, the tags other tools leave: MusicBrainz's, AcoustID's
                and iTunes' (--no-foreign to leave them);
  - repeats:    repeats.py, the fields holding a value twice or several values,
                before split, which leaves those alone (--no-repeats to leave them);
  - split:      split/, the credits holding several names, decisions taken in
                state/split-decisions.txt included (--no-split to leave them);
  - dedupe:     dedupe/, the spellings decided in state/artist-aliases.txt
                (--no-dedupe to leave them).

With --apply, album folders are handed to the tools in batches: on SIGTERM or
Ctrl-C, the current batch completes (no tag write is cut short) and the rest is
done on the next pass. Each batch ends on a PROGRESS line (folders done, time
spent and left) and each tool on one summary, its batches' counts added up.
The lock is held: no organize or import while tags are being rewritten.

A dry run reads only the metadata cache and the library's folders, never the
network nor ffmpeg, each tool once over the whole library: what is decided
locally (genres from the list, cover files, covers, dates, release types, foreign tags,
repeats, split, dedupe) is shown change by change, what needs a lookup or a
measure (ReplayGain, lyrics, release types) is counted, with the time the pass applied would
take, tool by tool.

  music-librarian enrich          # dry run: what each tool would do, how long
  music-librarian enrich --apply
  music-librarian enrich --rescan # first read the whole library again (scan --force)

The tools read the tags through the metadata cache (media/metadata_cache.py),
so a pass only opens the files that changed; a complete pass drops the files
gone from the library from it. The end of an --apply pass that left none of the
four tools out is recorded in state/enrich_last_run.

Exit codes: 0 = OK, 2 = a tool failed, 3 = another pass is running,
4 = stopped before the end.
"""
import argparse
import contextlib
import os
import re
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from music_librarian import dates, dedupe, foreign, releasetypes, repeats, scan, split
from music_librarian.core import arguments
from music_librarian.core.lock import EXIT_LOCKED, EXIT_STOPPED, STOP, Locked, handle_stop_signals, locked
from music_librarian.core.log import Log, count, rough
from music_librarian.core.runs import recorded
from music_librarian.core.state import read_stamp, state_path, write_stamp
from music_librarian.enrich import cover_files
from music_librarian.enrich.common import ESTIMATE, ESTIMATE_LINE, album_folders, estimate
from music_librarian.media.metadata_cache import MetadataCache
from music_librarian.split.library import CreditOptions

LAST_RUN = "enrich_last_run"
BATCH = 20  # folders per tool call: a lyrics batch takes one to two minutes
TOOLS = ("genres", "replaygain", "covers", "lyrics")
DRY = dict.fromkeys(TOOLS, "--dry-run")
# the steps in their order: TOOLS run as commands over batches of folders, the others in this process
ORDER = ("genres", "replaygain", "cover-files", "covers", "lyrics", "dates", "releasetypes", "foreign",
         "repeats", "split", "dedupe")
SUMMARY_TITLE = re.compile(r"^--- (.+) summary ---$")
SUMMARY_LINE = re.compile(r"^\s*(.+?): (.*)$")
# the counts of a step's summary that say what it does or would do, repeated in the pass's summary
WORK = re.compile(r"(.+ )?to (look up|rewrite|remove|cut|clean|split)|re-tagged|without gain|filled|written|"
                  r"tagged")


def enrichers():
    """(name, command) called with the target folders as arguments."""
    return [
        (name, [sys.executable, "-m", f"music_librarian.enrich.{name}"])
        for name in TOOLS
    ]


def run_tool(cmd, env, log):
    """The tool's exit code, its output passed on to `log` line by line. A stop requested
    meanwhile is passed on to the tool as SIGTERM, which ends the file it is on, then stops."""
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                          encoding="utf-8", errors="backslashreplace") as p:
        stopping = False
        for line in p.stdout:
            log(line.rstrip("\n"))
            if STOP.is_set() and not stopping:
                p.send_signal(signal.SIGTERM)
                stopping = True
    return p.returncode


def album_dirs(root: Path):
    """(folders holding at least one music file, in order, and those files)."""
    found = list(album_folders([str(root)]))
    return [Path(d) for d, _files in found], [f for _d, files in found for f in files]


@dataclass
class Options:  # pylint: disable=too-many-instance-attributes  # one per option of the command
    root: Path
    apply: bool = False
    state_dir: Path = field(default_factory=state_path)
    batch: int = BATCH
    rescan: bool = False
    dates: bool = True
    releasetypes: bool = True
    foreign: bool = True
    repeats: bool = True
    split: bool = True
    dedupe: bool = True
    left_out: frozenset = frozenset()   # names of TOOLS not run

    def __post_init__(self):
        self.root = Path(self.root).resolve()


def last_run(state_dir: Path):
    return read_stamp(state_dir, LAST_RUN)


def main(argv=None):
    ap = arguments.parser("enrich", "Enrich the whole library.")
    arguments.add_root(ap)
    arguments.add_apply(ap, "write the tags")
    ap.add_argument("--batch", type=int, default=BATCH, help=f"folders per tool call (default: {BATCH})")
    ap.add_argument("--rescan", action="store_true",
                    help="first read every file of the library again into the metadata cache")
    ap.add_argument("--no-genres", action="store_true", help="without aligning the genres")
    ap.add_argument("--no-replaygain", action="store_true", help="without measuring the missing gains")
    ap.add_argument("--no-covers", action="store_true",
                    help="without putting each album's folder.jpg in place nor embedding it")
    ap.add_argument("--no-lyrics", action="store_true", help="without looking the lyrics up")
    ap.add_argument("--no-dates", action="store_true",
                    help="without cutting the dates down to their year nor removing the other dates")
    ap.add_argument("--no-releasetypes", action="store_true",
                    help="without filling the release types in nor aligning them with their list")
    ap.add_argument("--no-foreign", action="store_true",
                    help="without removing the tags other tools leave (ids, sort names...)")
    ap.add_argument("--no-repeats", action="store_true",
                    help="without rewriting the fields holding a value twice")
    ap.add_argument("--no-split", action="store_true", help="without splitting the credits")
    ap.add_argument("--no-dedupe", action="store_true", help="without applying the artist aliases")
    arguments.add_state_dir(ap)
    arguments.add_syslog(ap)
    args = ap.parse_args(argv)
    opts = Options(root=args.root, apply=args.apply, state_dir=state_path(args.state_dir),
                   batch=args.batch, rescan=args.rescan,
                   dates=not args.no_dates, releasetypes=not args.no_releasetypes,
                   foreign=not args.no_foreign, repeats=not args.no_repeats,
                   split=not args.no_split, dedupe=not args.no_dedupe,
                   left_out=frozenset(name for name in TOOLS if getattr(args, f"no_{name}")))
    log = Log(args.syslog)
    return recorded(lambda: run(opts, log), log, opts.state_dir, "enrich", opts.apply)


def run(opts: Options, log):
    """An enrichment pass, under the lock with `apply`."""
    try:
        with locked(opts.state_dir) if opts.apply else contextlib.nullcontext():
            return enrich_all(opts, log)
    except Locked as e:
        log(f"LOCKED   another pass is running ({e}), giving up")
        return EXIT_LOCKED


def tool_env(opts):
    return {**os.environ, "MUSIC_LIBRARIAN_STATE": str(opts.state_dir), "PYTHONIOENCODING": "utf-8",
            "PYTHONUNBUFFERED": "1"}


def tool_pass(name, folders, opts: Options, log, *flags):
    """One tool of enrichers() on `folders`, under the lock with `apply`; its exit code."""
    cmd = [*dict(enrichers())[name], *flags, *([] if opts.apply else [DRY[name]])]
    try:
        with locked(opts.state_dir) if opts.apply else contextlib.nullcontext():
            log(f"[{'APPLY' if opts.apply else 'DRY-RUN'}] {name}: {', '.join(map(str, folders))}")
            return run_tool([*cmd, *map(str, folders)], tool_env(opts), log)
    except Locked as e:
        log(f"LOCKED   another pass is running ({e}), giving up")
        return EXIT_LOCKED


class ToolOutput:
    """The log of one tool over its batches: its lines passed on to `log`, the `key: value`
    lines of each batch's summary added up instead, to be shown once by summary()."""

    def __init__(self, log):
        self.log = log
        self.title = None
        self.counts = {}
        self.seconds = 0
        self.in_summary = False
        self.blank = False

    def __call__(self, line):
        found = ESTIMATE_LINE.match(line)
        if found:
            self.seconds += int(found[1])
        title = SUMMARY_TITLE.match(line)
        if title:
            self.title, self.in_summary, self.blank = title[1], True, False
            return
        if self.in_summary and (pair := SUMMARY_LINE.match(line)):
            if not found:
                self.add(*pair.groups())
            return
        if self.blank:
            self.log("")
        self.blank = not line
        if line:
            self.log(line)

    def add(self, key, value):
        if value.isdigit():
            self.counts[key] = self.counts.get(key, 0) + int(value)
        else:
            self.counts[key] = value

    def end_batch(self):
        if self.blank:
            self.log("")
        self.in_summary = self.blank = False

    def summary(self, spent=None):
        if self.title is None:
            return
        self.log(f"\n--- {self.title} summary ---")
        for key, value in self.counts.items():
            if value:
                self.log(f"{key:>20}: {value}")
        if self.seconds:
            self.log(f"{ESTIMATE:>20}: {estimate(self.seconds)}")
        if spent is not None:
            self.log(f"{'time':>20}: {rough(spent)}")


class StepOutput:
    """The log of one step run in this process: its lines passed on to `log`, the `key: value` lines of
    its summary kept in `counts` and its estimate in `seconds`."""

    def __init__(self, log):
        self.log, self.counts, self.seconds, self.in_summary = log, {}, 0, False

    def __call__(self, line):
        self.log(line)
        if (found := ESTIMATE_LINE.match(line)):
            self.seconds += int(found[1])
        elif SUMMARY_TITLE.match(line.strip()):
            self.in_summary = True
        elif self.in_summary and (pair := SUMMARY_LINE.match(line)):
            self.counts[pair[1]] = pair[2]


def work_of(counts):
    """{key: count} of what a step's summary `counts` say it does or would do."""
    return {key: int(value) for key, value in counts.items()
            if WORK.fullmatch(key) and str(value).isdigit() and int(value)}


def progress(name, i, batches, done, total, started):
    """The PROGRESS line after batch i of `batches`, `done` folders of `total` behind."""
    spent = time.time() - started
    line = f"PROGRESS {name}  batch {i}/{batches}, {done}/{count(total, 'folder')}, {rough(spent)} spent"
    return f"{line}, {rough(spent * (total - done) / done)} left" if done < total else line


def tool_batches(name, cmd, batches, env, log):
    """Run the tool `name` on each batch; (the names of its failed batches, the estimate it
    printed in seconds, its summary counts), or None once stopped."""
    out, failed, started, done = ToolOutput(log), [], time.time(), 0
    total = sum(map(len, batches))
    for i, batch in enumerate(batches, 1):
        if STOP.is_set():
            log(f"STOP     requested: {name} stopped at batch {i}/{len(batches)}, "
                f"resumed on the next pass")
            out.summary()
            return None
        try:
            # what a stopped tool left is done next pass
            code = run_tool([*cmd, *map(str, batch)], env, out)
            ok = code in (0, EXIT_STOPPED)
        except OSError as e:
            log(f"         {e}")
            ok = False
        out.end_batch()
        done += len(batch)
        if not ok:
            log(f"FAILED   {name}, batch {i}/{len(batches)} ({batch[0]} …)")
            failed.append(name)
        if STOP.is_set():
            log(f"STOP     requested: {name} stopped after batch {i}/{len(batches)}, "
                f"resumed on the next pass")
            out.summary()
            return None
        if len(batches) > 1:
            log(progress(name, i, len(batches), done, total, started))
    out.summary(time.time() - started if len(batches) > 1 else None)
    return failed, out.seconds, out.counts


def enrich_all(opts, log):
    started = time.time()
    if opts.rescan and scan.run(opts.root, opts.state_dir, log, force=True) == EXIT_STOPPED:
        return EXIT_STOPPED
    dirs, files = album_dirs(opts.root)
    env = tool_env(opts)
    batches = ([dirs[i:i + opts.batch] for i in range(0, len(dirs), opts.batch)] if opts.apply
               else [[opts.root]] if dirs else [])
    tools = {name: cmd for name, cmd in enrichers() if name not in opts.left_out}
    log(f"[{'APPLY' if opts.apply else 'DRY-RUN'}] enriching {opts.root}: {count(len(dirs), 'folder')}"
        + (f", {count(len(batches), 'batch', 'batches')}" if tools else ""))
    in_process = {name: (tag_pass, pass_options) for name, wanted, tag_pass, pass_options in (
        ("cover-files", "covers" in tools, cover_files.cover_files_pass, CreditOptions),
        ("dates", opts.dates, dates.dates_pass, CreditOptions),
        ("releasetypes", opts.releasetypes, releasetypes.releasetypes_pass, CreditOptions),
        ("foreign", opts.foreign, foreign.foreign_pass, CreditOptions),
        ("repeats", opts.repeats, repeats.repeats_pass, CreditOptions),
        ("split", opts.split, split.split_pass, split.Options),
        ("dedupe", opts.dedupe, dedupe.dedupe_pass, dedupe.Options)) if wanted}
    steps = [name for name in ORDER if name in tools or name in in_process]
    failed, estimated, work = [], {}, {}
    for rank, name in enumerate(steps, 1):
        log(f"ENRICH   ({name})  step {rank}/{len(steps)}")
        if name in in_process:
            tag_pass, pass_options = in_process[name]
            out = StepOutput(log)
            code = tag_pass(pass_options(root=opts.root, apply=opts.apply, state_dir=opts.state_dir), out)
            if code == EXIT_STOPPED:
                return EXIT_STOPPED
            if code:
                failed.append(name)
            work[name] = work_of(out.counts)
            if out.seconds:
                estimated[name] = out.seconds
            continue
        cmd = tools[name] if opts.apply else [*tools[name], DRY[name]]
        outcome = tool_batches(name, cmd, batches, env, log)
        if outcome is None:
            return EXIT_STOPPED
        failed += outcome[0]
        work[name] = work_of(outcome[2])
        if outcome[1]:
            estimated[name] = outcome[1]
    with MetadataCache(opts.state_dir) as cache:
        removed = cache.prune(opts.root, files)
    added = {}
    for done in work.values():
        for key, n in done.items():
            added[key] = added.get(key, 0) + n
    shown = list(added.items()) or [("changes", 0)]
    if removed:
        shown.append(("gone from cache", removed))
    if failed:
        shown.append(("failed batches", f"{len(failed)} ({', '.join(sorted(set(failed)))})"))
    shown += [(name + " time", rough(seconds)) for name, seconds in estimated.items()]
    if estimated:
        shown.append((ESTIMATE, rough(sum(estimated.values()))))
    if opts.apply:
        shown.append(("time", rough(time.time() - started)))
    if shown:
        log("\n--- Enrichment summary ---")
        for key, value in shown:
            log(f"{key:>20}: {value}")
    # the weekly slot is skipped once this stamp is newer: a pass leaving a tool out leaves it
    if opts.apply and not opts.left_out:
        write_stamp(opts.state_dir, LAST_RUN, started)
    return 2 if failed else 0


if __name__ == "__main__":
    handle_stop_signals()
    sys.exit(main())
