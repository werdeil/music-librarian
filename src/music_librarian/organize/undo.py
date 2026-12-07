"""Undo a pass by replaying its journal backwards: moves, then tag changes."""
import json
import shlex
import time
from collections import defaultdict
from pathlib import Path

from music_librarian.core.files import prune_empty, relative
from music_librarian.core.journal import Journal, move_file
from music_librarian.core.lock import EXIT_STOPPED, STOP
from music_librarian.core.log import count
from music_librarian.integrations import lyrion
from music_librarian.media import fields, metadata_cache


def values(v):
    """A journaled value as a field's values: a list as is, a string (split, dedupe) as one value."""
    return v if isinstance(v, list) else [v] if v else []


def shown(v, field=None):
    return fields.brief(field, values(v))


def plan_tags(recs, root, log):
    """Tag changes that can be undone, as (path where the file is now, field, written, original):
    the file still holds the value written. A file moved after its tag change, in the same
    journal, is read where it went."""
    todo, refused = [], 0
    moves = defaultdict(list)   # source -> [(position in the journal, destination)]
    for i, r in enumerate(recs):
        if r.get("type") == "move":
            moves[Path(r["src"])].append((i, Path(r["dst"])))
    for i in reversed(range(len(recs))):
        r = recs[i]
        if r.get("type") != "tag":
            continue
        path, at = Path(r["path"]), i
        while (later := next(((j, dst) for j, dst in moves.get(path, ()) if j > at), None)):
            at, path = later
        try:
            current = fields.read_field(path, r["field"])
        except Exception:
            current = None
        if current is None:
            log(f"REFUSED  (file missing or unreadable)  {relative(path, root)}")
            refused += 1
        elif current != values(r["new"]):
            log(f"REFUSED  ({r['field']} changed since)  {relative(path, root)}")
            refused += 1
        else:
            log(f"RESTORE  {r['field']} of {relative(path, root)}\n"
                f"         {shown(r['new'], r['field'])} → {shown(r['old'], r['field'])}")
            todo.append((path, r["field"], r["new"], r["old"]))
    return todo, refused


def restore_tags(tags, done, journal, root, log):
    """Restore the tags where each file is once the moves in `done` (current, original) are
    undone; (stopped, failed writes, the paths written)."""
    back = dict(done)
    failed, written = 0, []
    for i, (path, field, cur, orig) in enumerate(tags):
        if STOP.is_set():
            log(f"STOP     requested: {count(len(tags) - i, 'tag restore')} not done")
            return True, failed, written
        for _ in range(len(back)):   # bounded: a file moved there and back makes a cycle
            path = back.get(path, path)
        try:
            fields.write(path, field, values(orig))
        except Exception as e:
            log(f"ERROR    ({e})  {relative(path, root)}")
            failed += 1
            continue
        journal.tag(path, field, cur, orig)
        written.append(path)
    return False, failed, written


def undo(args, root, state_dir, log, db=None):
    jpath = Path(args.undo)
    recs = [json.loads(line) for line in jpath.read_text(encoding="utf-8").splitlines()
            if line.strip()]
    moves = [(Path(r["dst"]), Path(r["src"])) for r in reversed(recs)
             if r.get("type") == "move"]
    mode = "APPLY" if args.apply else "DRY-RUN"
    log(f"[{mode}] undoing {jpath} ({count(len(moves), 'move')})")
    stopped = False

    todo, refused = [], 0
    freed, taken = set(), set()   # the places the restores before this one empty or fill
    there = lambda p: p in taken or (p not in freed and p.exists())
    for cur, orig in moves:
        if not there(cur):
            log(f"REFUSED  (file missing)  {relative(cur, root)}")
            refused += 1
        elif there(orig):
            log(f"REFUSED  (original place taken)  {relative(orig, root)}")
            refused += 1
        else:
            log(f"RESTORE  {relative(cur, root)}\n         → {relative(orig, root)}")
            todo.append((cur, orig))
            taken.discard(cur)
            freed.add(cur)
            freed.discard(orig)
            taken.add(orig)
    tags, tags_refused = plan_tags(recs, root, log)
    refused += tags_refused

    journal = Journal(state_dir, dict(root=str(root), undo_of=str(jpath),
                                      started=time.time()))
    pruned = 0
    done, written = [], []
    if args.apply:
        for i, (cur, orig) in enumerate(todo):
            if STOP.is_set():
                log(f"STOP     requested: {count(len(todo) - i, 'restore')} not done")
                stopped = True
                break
            move_file(cur, orig, journal)
            done.append((cur, orig))
        if not stopped:
            stopped, failed, written = restore_tags(tags, done, journal, root, log)
            refused += failed
        for d in sorted({cur.parent for cur, _ in todo}, key=lambda d: -len(d.parts)):
            pruned += prune_empty(d, {root})
        metadata_cache.read_back(state_dir, written, done, root)
    journal.close()

    log("\n--- Undo summary ---")
    log(f"{'to restore':>20}: {len(todo)}")
    if tags:
        log(f"{'tags to restore':>20}: {len(tags)}")
    if refused:
        log(f"{'refused':>20}: {refused}")
    if pruned:
        log(f"{'folders removed':>20}: {pruned}")
    if journal.path:
        log(f"{'journal':>20}: {journal.path}")
    lyrion_ok = lyrion.carry_over(db, done if args.apply else todo, args.apply, log)
    if not lyrion_ok and journal.path:
        log(f"{'Lyrion retry':>20}: music-librarian organize --lyrion-replay "
            f"{shlex.quote(str(journal.path))} --apply")
    return EXIT_STOPPED if stopped else 2 if refused else 0 if lyrion_ok else lyrion.EXIT_LYRION
