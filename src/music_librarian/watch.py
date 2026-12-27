"""
watch — watches the Inbox and runs the import, continuously (the container's process).

Every --interval seconds the Inbox root is read again (a plain listing, the
library is not walked). The import runs once its content has not changed
since the previous tick and has not already been handled as is: no run on
every tick during a copy, nor for an item left in place. A pass also runs
once a day, empty Inbox included, to purge _done/.

With --organize-at HH:MM, the filing of changed folders (organize --since)
runs every day from that time, unless a full pass already happened since (state/last_run
date): a container restart or a manual pass does not make it run twice.
Without a known last pass nothing runs (a full pass is long, it is done by
hand).

  music-librarian watch
  music-librarian watch --organize-at 02:00 --enrich-at "sun 03:00"

watch applies every pass it runs, its own and the dashboard's; --apply is accepted and does
nothing. The commands run by hand stay dry runs without --apply.

With --enrich-at "DAY HH:MM" (mon … sun, French names accepted), the enrichment of the whole
library (enrich: missing gain, covers, lyrics) runs every week from that
slot, unless it already ran since (state/enrich_last_run). It first reads every
file again into the metadata cache (enrich --rescan). Without a known
pass, the first one runs at the next slot, not at startup.

With --physical-at "DAY HH:MM", the albums of the Discogs collection are marked (physical) every
week from that slot, unless a pass already did since (state/physical_last_run), the same way;
without $DISCOGS_TOKEN the slot is left out.

With --listen [HOST:]PORT, the dashboard (web/) is served on that address
(every interface without a host): the recent runs and their output, the
schedule and the Inbox. The passes it asks for are queued and run by this
loop, between its other jobs, each as a dry run first. It
answers to an address, a name without a dot or under a local suffix (.local,
.lan…), and the names of --web-hosts, never to another name (DNS rebinding).

Once a day, what `delete` took out of the library over 30 days ago leaves the trash for good.

The import options (--settle, --no-enrich…) apply to every import; --root,
--state-dir and the Lyrion ones to organize too.
On SIGTERM or Ctrl-C, the current pass stops cleanly, then the loop.
"""
import argparse
import os
import sys
import time
import traceback
from datetime import date, datetime, timedelta
from pathlib import Path

from music_librarian import delete, enrich, importer, organize, physical
from music_librarian.editions import discogs
from music_librarian.enrich import genres
from music_librarian.core.lock import EXIT_LOCKED, STOP, handle_stop_signals, resume
from music_librarian.core.log import Log
from music_librarian.core import runs
from music_librarian.core.runs import recorded
from music_librarian.integrations import lyrion
from music_librarian.web.passes import Requests, passes


def signature(inbox_dir: Path):
    """Inbox content (names, sizes, dates); None if it is empty or missing."""
    try:
        items = importer.list_items(inbox_dir)
    except FileNotFoundError:
        return None
    return tuple((it.name, tuple(it.snapshot())) for it in items) or None


def hhmm(s):
    try:
        return datetime.strptime(s, "%H:%M").time()
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a time as HH:MM: {s!r}") from None


WAKE_CHECK = 0.5  # seconds between two checks for a dashboard request during a pause
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
FRENCH_DAYS = ["lun", "mar", "mer", "jeu", "ven", "sam", "dim"]  # accepted too


def weekly(s):
    """'sun 03:00' -> (6, time(3, 0))."""
    try:
        day, at = s.split()
        day = day.lower()[:3]
        return (DAYS.index(day) if day in DAYS else FRENCH_DAYS.index(day)), hhmm(at)
    except (ValueError, argparse.ArgumentTypeError):
        raise argparse.ArgumentTypeError(
            f"expected a slot as 'DAY HH:MM' (DAY among {', '.join(DAYS)}): {s!r}"
        ) from None


def address(s):
    """'[HOST:]PORT' -> (host, port), every interface without a host."""
    host, _, port = s.rpartition(":")
    try:
        return host or "0.0.0.0", int(port)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected [HOST:]PORT: {s!r}") from None


def host_names(s):
    """'nas.example.org, music.example.org' -> {'nas.example.org', 'music.example.org'}"""
    return {name.strip().lower().rstrip(".") for name in s.split(",") if name.strip()}


def last_slot(t: datetime, day, at):
    """Last weekly slot passed (or in progress) at time t."""
    slot = datetime.combine(t.date() - timedelta(days=(t.weekday() - day) % 7), at)
    return slot if slot <= t else slot - timedelta(days=7)


def now():
    return datetime.now()


def watched(fn, log, command, opts, trigger):
    """fn()'s exit code, kept in the run history as a pass started by watch: at its start,
    for new items in the Inbox, for the day's import, or on its schedule."""
    return recorded(fn, log, opts.state_dir, command, opts.apply, origin="watch", trigger=trigger)


def safe(fn, log, what):
    try:
        return fn()
    except Exception:
        log(f"ERROR    {what} interrupted:\n{traceback.format_exc()}")
        return 2


class Imports:
    """The import, once the Inbox content has settled and was not handled as is, and once a day.
    `run(trigger)` runs it."""

    def __init__(self, inbox: Path, run):
        self.inbox, self.run = inbox, run
        self.previous = self.handled = self.day = None

    def tick(self, log):
        current = signature(self.inbox)
        settled = current is not None and current == self.previous and current != self.handled
        if date.today() != self.day or settled:
            trigger = "start" if self.day is None else "inbox" if settled else "daily"
            if safe(lambda: self.run(trigger), log, "import") != EXIT_LOCKED:
                # an item left in place is only retried once it changes
                self.handled, self.day = signature(self.inbox), date.today()
            log("")
        self.previous = current


class NightlyOrganize:
    """organize --since every day from `at`, unless a full pass already ran since."""

    def __init__(self, at, opts):
        self.at, self.opts = at, opts
        self.day = self.warned = None

    def tick(self, log):
        t = now()
        slot = datetime.combine(t.date(), self.at)
        last = organize.last_run(self.opts.state_dir)
        if t < slot or self.day == t.date():
            return
        if last is None:
            if self.warned != t.date():
                log(f"WARNING  nightly organize skipped: no last pass in {self.opts.state_dir} "
                    f"(run 'organize --apply' once by hand)")
                self.warned = t.date()
        elif last >= slot.timestamp():
            self.day = t.date()
        else:
            log(f"ORGANIZE nightly (folders changed since "
                f"{datetime.fromtimestamp(last):%Y-%m-%d %H:%M})")
            if safe(lambda: watched(lambda: organize.run(self.opts, log).code, log, "organize", self.opts,
                                    "schedule"),
                    log, "organize") != EXIT_LOCKED:
                self.day = t.date()
            log("")


class Weekly:
    """The pass `module.run` every week from the (day, time) slot `at`, unless `module.last_run`
    says it already ran since."""

    def __init__(self, module, command, at, opts, started):
        self.module, self.command, self.at, self.opts, self.started = module, command, at, opts, started
        self.slot = None

    def tick(self, log):
        slot = last_slot(now(), *self.at)
        # no known pass: the first one runs at the next slot
        last = self.module.last_run(self.opts.state_dir) or self.started
        if last < slot.timestamp() and self.slot != slot:
            log(f"{self.command.upper():<8} weekly (slot of {slot:%Y-%m-%d %H:%M})")
            run = lambda: self.module.run(self.opts, log)
            if safe(lambda: watched(run, log, self.command, self.opts, "schedule"),
                    log, self.command) != EXIT_LOCKED:
                self.slot = slot
            log("")


class Trash:
    """The tracks deleted long ago taken out of the trash, once a day."""

    def __init__(self, state_dir):
        self.state_dir, self.day = state_dir, None

    def tick(self, log):
        if self.day != date.today() and safe(lambda: delete.empty_trash(self.state_dir, log), log, "trash"):
            self.day = date.today()


def start_dashboard(args, physical_at, import_opts, requests, log):
    from music_librarian.web import server  # pylint: disable=import-outside-toplevel  # Flask only with --listen
    ctx = server.Context(root=import_opts.root, inbox=import_opts.inbox, state_dir=import_opts.state_dir,
                         interval=args.interval, organize_at=args.organize_at,
                         enrich_at=args.enrich_at, physical_at=physical_at, requests=requests,
                         hosts=frozenset(args.web_hosts),
                         lyrion=import_opts.lyrion)
    if import_opts.lyrion and import_opts.lyrion.scan:
        import_opts.lyrion.scan.follows = True
    return server.serve(ctx, args.listen, log)


def pause(seconds, wake):
    """Wait `seconds`, or less once a stop is requested or `wake` is set."""
    end = time.monotonic() + seconds
    while True:
        STOP.wait(min(WAKE_CHECK, max(end - time.monotonic(), 0)))
        if STOP.is_set() or wake.is_set() or time.monotonic() >= end:
            return


def main(argv=None):
    ap = importer.parser("watch", "Watch the Inbox and run the import.", dry_run=False)
    ap.add_argument("--interval", type=float, default=30,
                    help="seconds between two reads of the Inbox")
    ap.add_argument("--organize-at", type=hhmm, metavar="HH:MM",
                    help="run organize --since every day from this time")
    ap.add_argument("--enrich-at", type=weekly, metavar="DAY HH:MM",
                    help="enrich the whole library every week from this slot (e.g. 'sun 03:00')")
    ap.add_argument("--physical-at", type=weekly, metavar="DAY HH:MM",
                    help="mark the albums of the Discogs collection every week from this slot")
    ap.add_argument("--listen", type=address, metavar="[HOST:]PORT",
                    default=os.environ.get("MUSIC_LIBRARIAN_LISTEN"),
                    help="serve the dashboard on this address (default: $MUSIC_LIBRARIAN_LISTEN)")
    ap.add_argument("--web-hosts", type=host_names, metavar="NAME,…",
                    default=host_names(os.environ.get("MUSIC_LIBRARIAN_WEB_HOSTS", "")),
                    help="names the dashboard is reached by besides an address, a name without a dot "
                         "or under .local, .lan, .home, .home.arpa or .internal "
                         "(default: $MUSIC_LIBRARIAN_WEB_HOSTS)")
    args = ap.parse_args(argv)
    args.apply = True
    import_opts = importer.options(args)
    state_dir = import_opts.state_dir
    organize_opts = organize.Options(root=import_opts.root, since=True, apply=args.apply,
                                     state_dir=state_dir, lyrion=import_opts.lyrion)
    enrich_opts = enrich.Options(root=import_opts.root, apply=args.apply, state_dir=state_dir,
                                 rescan=True)
    physical_opts = physical.Options(root=import_opts.root, apply=args.apply, state_dir=state_dir,
                                     lyrion=import_opts.lyrion)
    import_log = importer.new_log(import_opts)
    jobs = [Imports(args.inbox, lambda trigger: watched(lambda: importer.run(import_opts, import_log),
                                                        import_log, "import", import_opts, trigger))]
    if args.organize_at:
        jobs.append(NightlyOrganize(args.organize_at, organize_opts))
    if args.enrich_at:
        jobs.append(Weekly(enrich, "enrich", args.enrich_at, enrich_opts, now().timestamp()))
    physical_at = args.physical_at if discogs.token() else None
    if physical_at:
        jobs.append(Weekly(physical, "physical", physical_at, physical_opts, now().timestamp()))
    jobs.append(Trash(state_dir))
    runners = passes(import_opts, organize_opts, enrich_opts, import_log, physical_opts)
    requests = Requests(runners, safe)
    if args.listen:
        jobs.insert(0, requests)

    log = Log()
    runs.close_stale(state_dir)
    if args.physical_at and not physical_at:
        log("SKIPPED  weekly physical: $DISCOGS_TOKEN is not set")
    if os.environ.get("MUSIC_LIBRARIAN_GENRES"):
        log(f"WARNING  $MUSIC_LIBRARIAN_GENRES is no longer read: the genre list is "
            f"{genres.list_path(state_dir)}")
    if os.environ.get("GENRE_LOOKUP"):
        log("WARNING  $GENRE_LOOKUP is no longer read: an album's genre is taken from its editions, "
            "on its page")
    server = start_dashboard(args, physical_at, import_opts, requests, log) if args.listen else None
    log(f"[APPLY] watching {args.inbox} "
        f"every {args.interval:g} s"
        + (f", organize every day at {args.organize_at:%H:%M}" if args.organize_at else "")
        + (f", enrich every {DAYS[args.enrich_at[0]]} at {args.enrich_at[1]:%H:%M}"
           if args.enrich_at else "")
        + (f", physical every {DAYS[physical_at[0]]} at {physical_at[1]:%H:%M}" if physical_at else ""))
    while True:
        resume()
        if STOP.is_set():
            break
        for job in jobs:
            resume()
            if STOP.is_set():
                break
            job.tick(log)
        lyrion.rescan(import_opts.lyrion, log, keep=True)
        pause(args.interval, requests.wake)
    if server:
        server.close()
    log("STOP     watch ended")
    return 0


if __name__ == "__main__":
    handle_stop_signals()
    sys.exit(main())
