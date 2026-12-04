"""The review answer files edited as text on the dashboard: the split decisions, the artist aliases,
the genre list and the awaited lyrics. A file is checked whole, then written as typed, only while it
still holds what the form was read from (its digest); the version it replaced is kept in edits/ in
the state folder for one step back. A save has the review queue the file bears on built again.

A pass or an album's page may write a file between the check of its digest and its replacement
(split adds the credits it cannot settle, the lyrics found are no longer awaited): an accepted risk,
one write long.
"""
import hashlib
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from flask import abort, redirect, render_template, request, url_for

from music_librarian.dedupe import aliases as aliases_file
from music_librarian.enrich import genres
from music_librarian.lyrics import awaited
from music_librarian.physical import collection, marks
from music_librarian.physical import shown as shown_release
from music_librarian.split import decisions
from music_librarian.web.common import refused

EDITS = "edits"


@dataclass
class Edited:
    path: Path
    check: Callable
    header: str          # the text of a file not written yet
    rules: str           # the endpoint of the page that shows the file
    command: str = None  # the pass that applies it
    lock: threading.Lock = None
    saved: Callable = lambda: None
    shown: Callable = None    # the text shown, when it is not the file's own
    stored: Callable = None   # text -> the file's text, when it is not the text itself


def digest(path: Path):
    """The file's sha256, "" when there is none."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return ""


def read(path: Path):
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


def typed(text):
    """The form's text with its line ends as a file holds them, ending with one."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")
    return text + "\n" if text else ""


def write(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_bytes(data)
    os.replace(temp, path)


def files_of(state_dir: Path, reviews, genre_review, doubts):
    """{kind: Edited} of the files the editor writes; physical.json is shown as marks.as_text()
    writes it, each release named as the collection kept holds it."""
    def folders():
        built = doubts.queue()
        return None if built is None else {album.folder for album in built[0]}

    def releases():
        kept = collection.kept(state_dir) or {}
        return {r["id"]: shown_release(r).partition(": ")[2] for r in kept.get("releases", [])}

    return dict(
        decisions=Edited(reviews.decisions, decisions.check, decisions.HEADER, "decisions_page", "split",
                         reviews.lock, reviews.edited),
        aliases=Edited(reviews.aliases, aliases_file.check, aliases_file.HEADER, "aliases_page", "dedupe",
                       reviews.lock, reviews.edited),
        genres=Edited(genre_review.path, genres.check, "", "genre_list_page", "genres", genre_review.lock,
                      genre_review.edited),
        awaited=Edited(state_dir / awaited.FILE, awaited.check, awaited.HEADER, "awaited_page",
                       lock=threading.Lock()),
        physical=Edited(state_dir / marks.FILE, lambda text: marks.check(text, folders()), marks.HEADER,
                        "physical_answers_page", "physical", marks.LOCK,
                        shown=lambda: marks.as_text(marks.load(state_dir), releases()),
                        stored=lambda text: marks.stored(marks.from_text(text))))


def dropped(before, text, tracks):
    """[(validated genre, its tracks or None, the genre suggested to keep it as a name of, or None)]
    of the genres the list held `before` (its text) that `text` drops while tracks carry them,
    `tracks` being {validated genre: tracks} or None until counted. The suggestion is the genre
    `text` gives first in the dropped one's place, when it is new to the list."""
    old, new = genres.mapping_of(before), genres.mapping_of(text)
    old_order = list(dict.fromkeys(old.values()))
    new_order = list(dict.fromkeys(new.values()))
    added = [g for g in new_order if g not in set(old.values())]
    out = []
    for genre in old_order:
        if genres.key(genre) in new or (tracks is not None and not tracks.get(genre)):
            continue
        place = old_order.index(genre)
        suggested = new_order[place] if place < len(new_order) and new_order[place] in added else None
        out.append((genre, None if tracks is None else tracks[genre], suggested))
    return out


def kept_as_names(text, choices):
    """The list's `text` with each dropped genre of `choices` ({genre: validated genre or None})
    added as a name of its validated genre."""
    lines = text.splitlines()
    for genre, target in choices.items():
        if target:
            lines = genres.add_to_lines(lines, target, genre)
    return typed("\n".join(lines))


def register(app, ctx, files, tracks_per_genre):
    """Add the editor's pages; return the function that gives a file's page what it shows of the
    editor: {"kind", "saved" (just written), "back" (one step back offered), "restored", "read",
    "command"}. `tracks_per_genre(mapping)` counts the tracks of each validated genre, None until
    known."""
    previous = ctx.state_dir / EDITS

    def edited(kind):
        return files.get(kind) or abort(404)

    def page(kind, text, read_from, status=200, **shown):
        return render_template("edit.html", kind=kind, path=files[kind].path, text=text, read=read_from,
                               rules=files[kind].rules, **shown), status

    @app.get("/reviews/edit/<kind>")
    def edit_file(kind):
        f = edited(kind)
        text = f.shown() if f.shown else read(f.path)
        if text is None and kind == "genres":
            return refused("no_genre_list", 404, path=f.path)
        return page(kind, f.header if text is None else text, digest(f.path))

    @app.post("/reviews/edit/<kind>")
    def save_file(kind):
        f = edited(kind)
        text, read_from = typed(request.form.get("text", "")), request.form.get("read", "")
        problems = f.check(text)
        if problems or request.form.get("resume") == "1":
            return page(kind, text, read_from, 400 if problems else 200, problems=problems)
        tracks = tracks_per_genre(genres.mapping_of(read(f.path) or "")) if kind == "genres" else None
        with f.lock:   # pages are drawn once it is let go: their counts take the reviews' locks
            outcome = written(f, kind, text, read_from, tracks)
        if outcome == "changed":
            return page(kind, text, read_from, 409, changed=True)
        if isinstance(outcome, list):
            return page(kind, text, read_from, losing=outcome,
                        validated=sorted(set(genres.mapping_of(text).values()), key=str.casefold))
        f.saved()
        return redirect(url_for(f.rules, saved=outcome))

    def written(f, kind, text, read_from, tracks):
        """The digest of the file written; "changed" when it no longer is what the form read, or the
        genres it would drop that the form does not say what to do with."""
        if digest(f.path) != read_from:
            return "changed"
        before = read(f.path) or ""
        if kind == "genres":
            losing = dropped(before, text, tracks)
            validated = set(genres.mapping_of(text).values())
            choices = {genre: request.form.get(f"keep-{i}") if request.form.get(f"keep-{i}-how") == "keep"
                       else None for i, (genre, _, _) in enumerate(losing)}
            if losing and (request.form.get("confirm") != "1"
                           or any(t is not None and t not in validated for t in choices.values())):
                return losing
            text = kept_as_names(text, choices)
        write(previous / f.path.name, before.encode("utf-8"))
        write(f.path, (f.stored(text) if f.stored else text).encode("utf-8"))
        return digest(f.path)

    @app.post("/reviews/edit/<kind>/back")
    def back_file(kind):
        f = edited(kind)
        kept = previous / f.path.name
        with f.lock:
            restored = kept.exists() and digest(f.path) == request.form.get("read", "")
            if restored:
                write(f.path, kept.read_bytes())
                kept.unlink()
        if not restored:
            return refused("edit_back_changed", 409)
        f.saved()
        return redirect(url_for(f.rules, restored=1))

    def shown(kind):
        f = files[kind]
        saved = request.args.get("saved")
        current = digest(f.path) if saved else None
        return dict(kind=kind, saved=saved is not None, read=current, command=f.command,
                    back=saved == current and (previous / f.path.name).exists(),
                    restored=request.args.get("restored") == "1",
                    editable=kind != "genres" or f.path.exists())

    return shown
