"""The cover review of the dashboard: the albums whose cover is small (artwork.SMALL), the smallest
first, one per page. A sharper cover is looked up online by hand only (editions.covers), its candidate
kept with the dashboard's uploads and shown beside the album's own; taking it queues an applied cover
pass that replaces folder.jpg alone, which the next enrich embeds. An album answered is not asked about
again while its cover's size stays one of those its answer noted, in cover-review.json in the state
folder."""
import json
import os
import threading
from pathlib import Path

from flask import abort, jsonify, redirect, render_template, request, url_for

from music_librarian.core import runs
from music_librarian.core.files import AUDIO_EXT, is_junk
from music_librarian.editions import album_of, covers
from music_librarian.media import artwork, metadata_cache, tags
from music_librarian.media.metadata_cache import MetadataCache
from music_librarian.web import history, library, thumbs
from music_librarian.web.common import asked_at, question_list, refused, submit
from music_librarian.web.passes import DONE, keep_upload, upload_path

FILE = "cover-review.json"


def entry(value):
    """An answer as stored, {"sizes", "kept"}, None for anything else; a bare list of sizes, the
    earlier form, stands for a kept cover when it holds one size."""
    if isinstance(value, list):
        return {"sizes": value, "kept": len(value) == 1}
    return value if isinstance(value, dict) and isinstance(value.get("sizes"), list) else None


class Answers:
    """{album folder: {"sizes": the sizes of its cover taken as answered, "kept": whether it was kept
    as it is}}: the size it had when answered, and when a candidate was taken, the candidate's."""

    def __init__(self, state_dir: Path):
        self.path = state_dir / FILE
        self.lock = threading.Lock()

    def _read(self):
        try:
            found = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        held = ((folder, entry(value)) for folder, value in found.items()) if isinstance(found, dict) else ()
        return {folder: value for folder, value in held if value}

    def get(self):
        """{album folder: the sizes taken as answered}."""
        return {folder: value["sizes"] for folder, value in self._read().items()}

    def kept(self):
        """{album folder: the sizes taken as answered} of the albums whose cover was kept."""
        return {folder: value["sizes"] for folder, value in self._read().items() if value.get("kept")}

    def put(self, folder, sizes, kept=False):
        """Note `sizes` as answered for `folder`, kept or replaced, or with none, forget its answer."""
        with self.lock:
            data = self._read()
            if sizes:
                data[folder] = {"sizes": sorted(set(sizes)), "kept": kept}
            else:
                data.pop(folder, None)
            temp = self.path.with_name(self.path.name + ".tmp")
            temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(temp, self.path)


def small(albums):
    """The albums whose cover's size is known and under artwork.SMALL, the smallest first."""
    return sorted((a for a in albums if a.cover_side is not None and a.cover_side < artwork.SMALL),
                  key=lambda a: (a.cover_side, a.folder))


def awaiting(albums, answers):
    return [a for a in small(albums) if a.cover_side not in answers.get(a.folder, ())]


class CoverReview:
    def __init__(self, ctx, index, later):
        self.ctx, self.index, self.later = ctx, index, later
        self.answers = Answers(ctx.state_dir)

    def left(self, albums):
        return None if albums is None else len(awaiting(albums, self.answers.get()))

    def listed(self):
        """[{folder, title, artist, compilation, side, postponed}] of the albums still awaiting an
        answer, in the order the review asks them; None until the album list is built."""
        albums = self.index.get()
        if albums is None:
            return None
        left = awaiting(albums, self.answers.get())
        put_off = self.later.times("covers")
        ordered = self.later.order("covers", range(len(left)), lambda i: left[i].folder)
        return [dict(folder=a.folder, title=a.title, artist=a.artist, compilation=a.compilation,
                     side=a.cover_side, postponed=a.folder in put_off) for a in (left[i] for i in ordered)]

    def item(self, start=0, folder=None):
        """The album `start` places after the first still awaiting an answer, or the album `folder` of
        the library whatever its cover and its answer, its number among those awaiting one, None outside
        them, as a dict for the page, or None; and the count of those left, None until the album list is
        built."""
        albums = self.index.get()
        if albums is None:
            return None, None
        left = awaiting(albums, self.answers.get())
        if folder is not None:
            album = next((a for a in albums if a.folder == folder), None)
            number = next((i + 1 for i, a in enumerate(left) if a.folder == folder), None)
        else:
            start = start if start < len(left) else 0
            key = lambda i: left[i].folder
            i, number = self.later.pick("covers", range(len(left)), key, start, len(left))
            album = left[i] if i is not None else None
        if album is None:
            return None, len(left)
        return dict(album=album, names=names_held(self.ctx.state_dir, self.ctx.root / album.folder, album),
                    number=number, total=len(left), start=start, opened=folder is not None,
                    shown=shown_size(self.ctx.root / album.folder)), len(left)


def shown_size(folder: Path):
    """(width, height) of the cover the album's page shows, None when unreadable."""
    found = thumbs.cover(folder) if folder.is_dir() else None
    size = artwork.image_size(found[0]) if found else None
    return size[1:] if size else None


def best_side(state_dir: Path, folder: Path):
    """The smaller side of the album's largest cover, folder.jpg or embedded, None for none known:
    the cover the next enrich puts in place (enrich.cover_files), which a candidate has to beat."""
    held = library.album_covers(state_dir, folder)
    measures = [held.folder, *(measure for measure, _n in held.embedded if isinstance(measure, dict))]
    return max((n for n in map(artwork.side, measures) if n), default=None)


def album_asked(folder: Path, typed=None):
    """The album as the providers take it, from its tracks' tags, with the artist and title of `typed`:
    a blank artist stands for none, a blank title for the tags'. Another name than the tags' drops the
    MusicBrainz and Discogs ids."""
    snapshots = [tags.read_snapshot(p) for p in sorted(folder.iterdir())
                 if p.is_file() and p.suffix.lower() in AUDIO_EXT and not is_junk(p)]
    held, asked = album_of(snapshots), album_of(snapshots, typed)
    if typed and not typed.get("artist", asked["artist"]).strip():
        asked["artist"] = ""
    if (asked["artist"], asked["title"]) != (held["artist"], held["title"]):
        asked["mbid"] = asked["discogs"] = ""
    return asked


def names_held(state_dir: Path, folder: Path, album):
    """{"artist", "title"} a lookup of the library's `album` searches, from the metadata cache."""
    snapshots = []
    if (state_dir / metadata_cache.FILE).exists():
        with MetadataCache(state_dir) as cache:
            snapshots = [snap for _path, snap in cache.in_folder(folder) if snap is not None]
    held = album_of(snapshots) if snapshots else {"artist": album.artist, "title": album.title}
    return {"artist": held["artist"], "title": held["title"]}


def register(app, ctx, index, later):
    """Add the cover review to the app; return its CoverReview, `later` the reviews.Postponed the
    albums put off are kept in."""
    review = CoverReview(ctx, index, later)
    running = {}   # {album folder: what cover_look_up_progress() gives of its lookup}

    def page(item, left, **shown):
        try:
            done = json.loads(request.args["done"]) if "done" in request.args else None
        except ValueError:
            done = None
        return render_template("review_covers.html", item=item, left=left, done=done, names=covers.NAMES,
                               sources=", ".join(covers.NAMES[s] for s in covers.sources()),
                               kept=len(review.answers.kept()), **shown)

    def asked_album():
        """(the folder posted, its Album of the album list), 404 for any other folder."""
        rel = request.form.get("folder", "")
        albums = index.get() or []
        album = next((a for a in albums if a.folder == rel), None)
        if album is None or library.album_folder(ctx.root, rel) is None:
            abort(404)
        return rel, album

    @app.get("/reviews/covers/questions")
    def cover_questions():
        return question_list("questions_covers.html", review.listed(), "review_covers", library.PAGE,
                             rules=len(review.answers.kept()))

    @app.get("/reviews/covers")
    def review_covers():
        """The next album of the review, or with `folder`, that album, opened from its page."""
        folder = request.args.get("folder")
        item, left = review.item(request.args.get("from", 0, type=int), folder)
        if folder is not None and left is not None and item is None:
            abort(404)
        return page(item, left)

    @app.get("/reviews/covers/look-up")
    def cover_look_up_progress():
        """How far the lookup running for the album `folder` is, {} without one: {"title_only", "total" and
        "done" sources, "waiting": the names of those still to answer}."""
        return jsonify(running.get(request.args.get("folder", ""), {}))

    @app.post("/reviews/covers/look-up")
    def look_up_cover():
        """The review's page of the album posted, with the sharper cover the sources found, kept with
        the uploads. Writes nothing else."""
        if ctx.requests is None:
            abort(403)
        rel, album = asked_album()
        skipped = request.form.getlist("skip")
        best = max(album.cover_side or 0, best_side(ctx.state_dir, ctx.root / rel) or 0)
        typed = {k: request.form[k] for k in ("artist", "title") if k in request.form}
        asked = album_asked(ctx.root / rel, typed)

        def told(title_only, total, waiting):
            running[rel] = dict(title_only=title_only, total=total, done=total - len(waiting),
                                waiting=", ".join(covers.NAMES[s] for s in waiting))
        try:
            found = covers.look_up(asked, best, frozenset(skipped), told)
        finally:
            running.pop(rel, None)
        upload = keep_upload(ctx.state_dir, found.candidate.data) if found.candidate else None
        item, left = review.item(folder=rel)
        item.update(start=request.form.get("from", 0, type=int), opened=bool(request.form.get("opened")))
        return page(item, left, found=found, upload=upload, skipped=skipped, asked=asked,
                    unreachable=", ".join(covers.NAMES[s] for s in found.unreachable))

    @app.post("/reviews/covers/upload")
    def upload_cover():
        """The review's page of the album posted, with the image file sent shown beside its cover,
        converted to JPEG if need be, never shrunk, and kept with the uploads. Writes nothing else."""
        if ctx.requests is None:
            abort(403)
        rel, _album = asked_album()
        sent = request.files.get("image")
        item, left = review.item(folder=rel)
        item.update(start=request.form.get("from", 0, type=int), opened=bool(request.form.get("opened")))
        try:
            jpeg, dims = artwork.as_jpeg(sent.read() if sent else b"")
        except (artwork.NotAnImage, OSError):
            return page(item, left, refused=True), 400
        return page(item, left, upload=keep_upload(ctx.state_dir, jpeg), uploaded=dims[1:])

    @app.post("/reviews/covers/take")
    def take_cover():
        """Queue the cover pass that puts the candidate as folder.jpg, applied, the album then answered."""
        if ctx.requests is None:
            abort(403)
        rel, album = asked_album()
        name = request.form.get("image", "")
        image = upload_path(ctx.state_dir, name)
        if image is None:
            abort(400)
        size = artwork.image_size(image.read_bytes())
        review.answers.put(rel, [album.cover_side, *([min(size[1:])] if size else [])])
        options = {"folder": rel, "image": name, "no_embed": True}
        if request.form.get("opened"):
            return submit(ctx, "cover", options, True, rel)
        asked = ctx.requests.submit("cover", options, True)
        done = json.dumps(dict(folder=rel, kind="taken", request=asked.id))
        return redirect(url_for("review_covers", done=done, **asked_at()))

    @app.post("/reviews/covers/taken/undo")
    def undo_taken():
        """Take back a cover taken in the review, without confirmation as it was taken: its pass
        withdrawn while it waits, else the journal it wrote undone, applied; the album then asked
        about again."""
        rel = request.form.get("folder", "")
        asked = ctx.requests.get(request.form.get("request", type=int)) if ctx.requests else None
        if asked is None or asked.command != "cover" or asked.options.get("folder") != rel:
            abort(404)
        if not ctx.requests.cancel(asked.id):
            if asked.state != DONE:
                return refused("cover_undo_running", 409)
            run = runs.get(ctx.state_dir, asked.run_id) if asked.run_id is not None else None
            journal = history.run_journal(ctx, run)
            if journal is not None:
                ctx.requests.submit("undo", {"journal": journal.name}, True)
        review.answers.put(rel, [])
        return redirect(url_for("review_covers", **asked_at()))

    @app.post("/reviews/covers/keep")
    def keep_cover():
        rel, album = asked_album()
        review.answers.put(rel, [*review.answers.get().get(rel, ()), album.cover_side], kept=True)
        if request.form.get("opened"):
            return redirect(url_for("album_page", folder=rel))
        done = json.dumps(dict(folder=rel, kind="kept"))
        return redirect(url_for("review_covers", done=done, **asked_at()))

    @app.post("/reviews/covers/undo")
    def undo_cover():
        rel = request.form.get("folder", "")
        if rel not in review.answers.get():
            abort(404)
        review.answers.put(rel, [])
        if request.form.get("back") == "kept":
            back = {"review": 1} if request.form.get("review") else {}
            return redirect(url_for("covers_kept_page", **back))
        return redirect(url_for("review_covers", **asked_at()))

    @app.get("/reviews/covers/kept")
    def covers_kept_page():
        """The albums whose cover was kept as it is, each put back into the review from here."""
        albums = {a.folder: a for a in index.get() or []}
        rows = [(folder, albums.get(folder), sizes) for folder, sizes in review.answers.kept().items()]
        return render_template("covers_kept.html", rows=sorted(rows, key=lambda row: row[0].casefold()))

    return review
