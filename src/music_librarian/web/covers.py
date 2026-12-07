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

from flask import abort, redirect, render_template, request, url_for

from music_librarian.core.files import AUDIO_EXT, is_junk
from music_librarian.editions import album_of, covers
from music_librarian.media import artwork, tags
from music_librarian.web import library
from music_librarian.web.passes import keep_upload, upload_path

FILE = "cover-review.json"


class Answers:
    """{album folder: the sizes of its cover taken as answered}: the size it had when kept as it is,
    and when a candidate was taken, the candidate's."""

    def __init__(self, state_dir: Path):
        self.path = state_dir / FILE
        self.lock = threading.Lock()

    def get(self):
        try:
            found = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return found if isinstance(found, dict) else {}

    def put(self, folder, sizes):
        """Note `sizes` as answered for `folder`, or with none, forget its answer."""
        with self.lock:
            data = self.get()
            if sizes:
                data[folder] = sorted(set(sizes))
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

    def item(self, start=0, folder=None):
        """The album `start` places after the first still awaiting an answer, or the album `folder`
        whatever its answer, as a dict for the page, or None; and the count of those left, None
        until the album list is built."""
        albums = self.index.get()
        if albums is None:
            return None, None
        queue, answers = small(albums), self.answers.get()
        left = [i for i, a in enumerate(queue) if a.cover_side not in answers.get(a.folder, ())]
        if folder is not None:
            i = next((i for i, a in enumerate(queue) if a.folder == folder), None)
            number = i + 1 if i is not None else None
        else:
            i, number = self.later.pick("covers", left, lambda i: queue[i].folder, start, len(queue))
        if i is None:
            return None, len(left)
        album = queue[i]
        return dict(album=album, number=number, total=len(queue), start=start,
                    shown=shown_size(self.ctx.root / album.folder)), len(left)


def shown_size(folder: Path):
    """(width, height) of the cover the album's page shows, None when unreadable."""
    found = library.cover(folder) if folder.is_dir() else None
    size = artwork.image_size(found[0]) if found else None
    return size[1:] if size else None


def best_side(state_dir: Path, folder: Path):
    """The smaller side of the album's largest cover, folder.jpg or embedded, None for none known:
    the cover the next enrich puts in place (enrich.cover_files), which a candidate has to beat."""
    held = library.album_covers(state_dir, folder)
    measures = [held.folder, *(measure for measure, _n in held.embedded if isinstance(measure, dict))]
    return max((n for n in map(artwork.side, measures) if n), default=None)


def album_asked(folder: Path):
    """The album as the providers take it, from its tracks' tags."""
    return album_of([tags.read_snapshot(p) for p in sorted(folder.iterdir())
                     if p.is_file() and p.suffix.lower() in AUDIO_EXT and not is_junk(p)])


def register(app, ctx, index, later):
    """Add the cover review to the app; return its CoverReview, `later` the reviews.Postponed the
    albums put off are kept in."""
    review = CoverReview(ctx, index, later)

    def page(item, left, **shown):
        try:
            done = json.loads(request.args["done"]) if "done" in request.args else None
        except ValueError:
            done = None
        return render_template("review_covers.html", item=item, left=left, done=done, names=covers.NAMES,
                               **shown)

    def asked_album():
        """(the folder posted, its Album of the review), 404 for any album outside it."""
        rel = request.form.get("folder", "")
        albums = index.get() or []
        album = next((a for a in small(albums) if a.folder == rel), None)
        if album is None or library.album_folder(ctx.root, rel) is None:
            abort(404)
        return rel, album

    @app.get("/reviews/covers")
    def review_covers():
        return page(*review.item(request.args.get("from", 0, type=int)))

    @app.post("/reviews/covers/look-up")
    def look_up_cover():
        """The review's page of the album posted, with the sharper cover the sources found, kept with
        the uploads. Writes nothing else."""
        if ctx.requests is None:
            abort(403)
        rel, album = asked_album()
        best = best_side(ctx.state_dir, ctx.root / rel)
        found = covers.look_up(album_asked(ctx.root / rel), max(album.cover_side, best or 0))
        upload = keep_upload(ctx.state_dir, found.candidate.data) if found.candidate else None
        item, left = review.item(folder=rel)
        item["start"] = request.form.get("from", 0, type=int)
        return page(item, left, found=found, upload=upload,
                    unreachable=", ".join(covers.NAMES[s] for s in found.unreachable))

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
        asked = ctx.requests.submit("cover", {"folder": rel, "image": name, "no_embed": True}, True)
        done = json.dumps(dict(folder=rel, kind="taken", request=asked.id))
        return redirect(url_for("review_covers", done=done))

    @app.post("/reviews/covers/keep")
    def keep_cover():
        rel, album = asked_album()
        review.answers.put(rel, [*review.answers.get().get(rel, ()), album.cover_side])
        return redirect(url_for("review_covers", done=json.dumps(dict(folder=rel, kind="kept"))))

    @app.post("/reviews/covers/undo")
    def undo_cover():
        rel = request.form.get("folder", "")
        if rel not in review.answers.get():
            abort(404)
        review.answers.put(rel, [])
        return redirect(url_for("review_covers"))

    return review
