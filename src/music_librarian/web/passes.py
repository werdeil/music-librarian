"""The passes asked for from the dashboard, queued for the watch loop to run one at a time.

The dashboard's thread only submits; the loop of watch runs each request between its other
jobs, so a requested pass never competes with them for the lock.
"""
import argparse
import itertools
import queue
import re
import secrets
import threading
import time
from dataclasses import dataclass, field, replace

from music_librarian import (cover, deezer, dedupe, delete, enrich, importer, organize, physical, playcounts,
                             releasetypes, scan, split, tag)
from music_librarian.core.lock import STOP, resume
from music_librarian.core.runs import recorded
from music_librarian.split.library import CreditOptions

QUEUED, STARTED, DONE, CANCELLED = "queued", "started", "done", "cancelled"
KEPT = 50
JOURNAL_NAME = re.compile(r"^[\w.-]+\.jsonl$")
UPLOADS = "uploads"
UPLOAD_NAME = re.compile(r"^[0-9a-f]{32}\.jpg$")
UPLOAD_DAYS = 7

# the options each command takes from the dashboard, kept in the run history: booleans, but undo's
# journal, tag's edits ([[path, field, value, seen]]) and cover ([folder, upload]), cover's folder and
# image (an upload), delete's folder and files ([[name, size, mtime]]), deezer's kind and ids
OPTIONS = {
    "import": (),
    "organize": ("since",),
    "enrich": ("rescan", "no_genres", "no_replaygain", "no_covers", "no_lyrics", "no_dates",
               "no_releasetypes", "no_foreign", "no_repeats", "no_split", "no_dedupe"),
    "scan": ("force", "tags"),
    "split": (),
    "dedupe": (),
    "undo": ("journal",),
    "tag": ("edits", "cover"),
    "cover": ("folder", "image", "no_embed"),
    "delete": ("folder", "files"),
    "genres": (),
    "releasetypes": (),
    "playcounts": ("no_backfill", "dpsv"),
    "deezer": ("kind", "ids"),
    "physical": (),
}
# the headed groups the boxes of a form are shown in, every option of OPTIONS in one; a form not named here
# shows its boxes in one group without heading
OPTION_GROUPS = {
    "enrich": (("read", ("rescan",)),
               ("fill", ("no_replaygain", "no_covers", "no_lyrics", "no_releasetypes")),
               ("tidy", ("no_genres", "no_dates", "no_foreign", "no_repeats")),
               ("credits", ("no_split", "no_dedupe"))),
}
# the boxes of the forms that make a pass long, and whether ticked or unticked
LONG_WHEN = {"since": False, "rescan": True, "force": True}
FORMS = {command: names for command, names in OPTIONS.items()
         if command not in ("undo", "tag", "cover", "delete", "deezer")}


def box(name):
    """The form's box for an option: a no_x option is the box x, ticked by default."""
    return name[3:] if name.startswith("no_") else name


def ticked(name, options):
    """Whether the box of option `name` was ticked for a request with these `options`."""
    return not options.get(name) if name.startswith("no_") else bool(options.get(name))


def boxes_ticked(command, options):
    """The boxes of `command`'s form ticked for these options, in the form's order."""
    return [box(name) for name in FORMS.get(command, ()) if ticked(name, options)]


@dataclass
class Request:
    """A pass asked for: `run_id` is set once it is recorded, `code` once it ends."""
    id: int
    command: str
    options: dict = field(default_factory=dict)
    apply: bool = False
    state: str = QUEUED
    run_id: int | None = None
    code: int | None = None


class Requests:
    """The queue between the dashboard and watch, a job of its loop. `runners` maps each command
    to fn(request, log) -> exit code; `guard(fn, log, what)` runs one, logging a crash."""

    def __init__(self, runners, guard):
        self.runners, self.guard = runners, guard
        self.queue = queue.Queue()
        self.wake = threading.Event()
        self.ids = itertools.count(1)
        self.known = {}
        self.lock = threading.Lock()

    def submit(self, command, options, apply):
        request = Request(next(self.ids), command, dict(options), apply)
        self.known[request.id] = request
        for old in list(self.known)[:-KEPT]:
            del self.known[old]
        self.queue.put(request)
        self.wake.set()
        return request

    def get(self, request_id):
        return self.known.get(request_id)

    def pending(self):
        return [r for r in self.known.values() if r.state == QUEUED]

    def cancel(self, request_id):
        """Take a request out of the queue before it starts; False once it started."""
        with self.lock:
            request = self.known.get(request_id)
            if request is None or request.state != QUEUED:
                return False
            request.state = CANCELLED
            return True

    def tick(self, log):
        self.wake.clear()
        while not STOP.is_set():
            try:
                request = self.queue.get_nowait()
            except queue.Empty:
                return
            with self.lock:
                if request.state == CANCELLED:
                    continue
                request.state = STARTED
            request.code = self.guard(lambda r=request: self.runners[r.command](r, log), log, request.command)
            request.state = DONE
            log("")
            resume()


def journal_path(state_dir, name):
    """The journal of that file name in the state folder, or None for any other name."""
    path = state_dir / "journal" / name
    return path if JOURNAL_NAME.match(name) and path.is_file() else None


def upload_path(state_dir, name):
    """The uploaded image of that file name in the state folder, or None for any other name."""
    path = state_dir / UPLOADS / name
    return path if UPLOAD_NAME.match(name) and path.is_file() else None


def keep_upload(state_dir, data):
    """The file name `data` is kept under until a pass puts it in place. An upload stays
    UPLOAD_DAYS, so that the dry run can be applied: older ones are removed."""
    folder = state_dir / UPLOADS
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.iterdir():
        if UPLOAD_NAME.match(old.name) and old.stat().st_mtime < time.time() - UPLOAD_DAYS * 86400:
            old.unlink(missing_ok=True)
    name = f"{secrets.token_hex(16)}.jpg"
    (folder / name).write_bytes(data)
    return name


def passes(import_opts, organize_opts, enrich_opts, import_log, physical_opts=None):
    """{command: fn(request, log) -> exit code}, each pass built from the options of watch,
    kept in the run history as started from the dashboard."""
    state_dir, root = import_opts.state_dir, import_opts.root

    def kept(command, fn, log, request):
        return recorded(fn, log, state_dir, command, request.apply, origin="web", request=request)

    def run_import(r, _log):
        opts = replace(import_opts, apply=r.apply)
        return kept("import", lambda: importer.run(opts, import_log), import_log, r)

    def run_organize(r, log):
        opts = replace(organize_opts, apply=r.apply, since=bool(r.options.get("since")))
        return kept("organize", lambda: organize.run(opts, log).code, log, r)

    def run_enrich(r, log):
        opts = replace(enrich_opts, apply=r.apply, rescan=bool(r.options.get("rescan")),
                       dates=not r.options.get("no_dates"), releasetypes=not r.options.get("no_releasetypes"),
                       foreign=not r.options.get("no_foreign"),
                       repeats=not r.options.get("no_repeats"),
                       split=not r.options.get("no_split"), dedupe=not r.options.get("no_dedupe"),
                       left_out=frozenset(name for name in enrich.TOOLS if r.options.get(f"no_{name}")))
        return kept("enrich", lambda: enrich.run(opts, log), log, r)

    def run_scan(r, log):
        return kept("scan", lambda: scan.run(root, state_dir, log, bool(r.options.get("force")),
                                             bool(r.options.get("tags"))), log, r)

    def credits_pass(command, module):
        def run_pass(r, log):
            opts = module.Options(root=root, apply=r.apply, state_dir=state_dir)
            return kept(command, lambda: module.run(opts, log), log, r)
        return run_pass

    def run_undo(r, log):
        def undo_journal():
            journal = journal_path(state_dir, r.options.get("journal", ""))
            if journal is None:
                log(f"ERROR    no journal {r.options.get('journal')!r} in {state_dir / 'journal'}")
                return 2
            args = argparse.Namespace(undo=str(journal), lyrion_replay=None, apply=r.apply)
            return organize.replay(args, replace(organize_opts, apply=r.apply), log)
        return kept("undo", undo_journal, log, r)

    def run_tag(r, log):
        def write():
            edits = [tag.Edit(root / rel, name, value, seen) for rel, name, value, seen in r.options["edits"]]
            new_cover = None
            if r.options.get("cover"):
                folder, name = r.options["cover"]
                image = upload_path(state_dir, name)
                if image is None:
                    log(f"ERROR    the uploaded image is gone (kept {UPLOAD_DAYS} days): upload it again")
                    return 2
                new_cover = (root / folder, image)
            opts = tag.Options(root=root, edits=edits, apply=r.apply, state_dir=state_dir,
                               lyrion=import_opts.lyrion, cover=new_cover)
            return tag.run(opts, log)
        return kept("tag", write, log, r)

    def run_cover(r, log):
        def put():
            image = upload_path(state_dir, r.options.get("image", ""))
            if image is None:
                log(f"ERROR    the image is gone (kept {UPLOAD_DAYS} days): look the cover up again")
                return 2
            opts = cover.Options(root=root, folder=r.options["folder"], image=image, apply=r.apply,
                                 state_dir=state_dir, embed=not r.options.get("no_embed"))
            return cover.run(opts, log)
        return kept("cover", put, log, r)

    def run_delete(r, log):
        folder = root / r.options["folder"]
        opts = delete.Options(root=root, apply=r.apply, state_dir=state_dir, lyrion=import_opts.lyrion,
                              targets=[delete.Target(folder / name, (size, mtime))
                                       for name, size, mtime in r.options["files"]])
        return kept("delete", lambda: delete.run(opts, log), log, r)

    def run_genres(r, log):
        opts = replace(enrich_opts, apply=r.apply)
        return kept("genres", lambda: enrich.tool_pass("genres", [root], opts, log), log, r)

    def run_releasetypes(r, log):
        opts = CreditOptions(root=root, apply=r.apply, state_dir=state_dir)
        return kept("releasetypes", lambda: releasetypes.run(opts, log), log, r)

    def run_playcounts(r, log):
        def give():
            if import_opts.lyrion is None:
                log("ERROR    playcounts needs --lyrion-db (or $LYRION_PERSIST_DB)")
                return 2
            opts = playcounts.Options(root=root, lyrion=import_opts.lyrion, apply=r.apply,
                                      state_dir=state_dir, backfill=not r.options.get("no_backfill"),
                                      dpsv=bool(r.options.get("dpsv")))
            return playcounts.run(opts, log)
        return kept("playcounts", give, log, r)

    def run_deezer(r, log):
        opts = deezer.Options(kind=r.options.get("kind", "album"), ids=list(r.options.get("ids") or []),
                              inbox=import_opts.inbox, apply=r.apply, state_dir=state_dir)
        return kept("deezer", lambda: deezer.run(opts, log), log, r)

    def run_physical(r, log):
        opts = replace(physical_opts or physical.Options(root=root, state_dir=state_dir), apply=r.apply)
        return kept("physical", lambda: physical.run(opts, log), log, r)

    return {"import": run_import, "organize": run_organize, "enrich": run_enrich, "scan": run_scan,
            "split": credits_pass("split", split), "dedupe": credits_pass("dedupe", dedupe),
            "undo": run_undo, "tag": run_tag, "cover": run_cover, "delete": run_delete,
            "genres": run_genres, "releasetypes": run_releasetypes,
            "playcounts": run_playcounts, "deezer": run_deezer, "physical": run_physical}
