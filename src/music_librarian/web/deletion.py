"""The deletion of an album's tracks: the album is searched for, its tracks ticked, then what goes is
shown and has to be confirmed twice, a box and a button, before the pass is queued."""
import json

from flask import abort, render_template, request

from music_librarian import delete
from music_librarian.core.files import relative
from music_librarian.web import library, query
from music_librarian.web.common import paged, refused, submit


def register(app, ctx, index):
    """Add the pages that delete an album's tracks to the app."""

    def asked_folder():
        rel = request.values.get("folder", "")
        if ctx.requests is None:
            abort(403)
        return rel, library.album_folder(ctx.root, rel)

    def words():
        """What the album was searched for with, which every page carries on for the way back."""
        return request.values.get("q", "").strip()

    def picked(folder):
        """[[file name, size, mtime]] of the tracks the form ticks, as its page showed them."""
        try:
            seen = [(str(name), int(size), int(mtime)) for name, size, mtime
                    in json.loads(request.form.get("seen", ""))]
            seen = [seen[i] for i in sorted({int(i) for i in request.form.getlist("track")})]
        except (ValueError, TypeError, IndexError):
            abort(400)
        if any("/" in name or not delete.is_track(folder / name) for name, *_ in seen):
            abort(400)
        return seen

    def choice(rel, folder, **shown):
        tracks = library.tracks_of(folder)
        seen = [[name, *(delete.stamp(folder / name) or (0, 0))] for name, _ in tracks]
        return render_template("delete.html", folder=rel, tracks=tracks, common=library.common(tracks),
                               seen=json.dumps(seen), days=delete.TRASH_DAYS, query=words(), **shown)

    @app.get("/library/delete")
    def delete_search():
        if ctx.requests is None:
            abort(403)
        asked, catalog = words(), index.catalog()
        if catalog is None:
            return render_template("delete_search.html", query=asked, building=True)
        found = library.find(catalog, asked, query.Search(), "artist", "albums").albums if asked else []
        albums, page, pages = paged(found, library.PAGE)
        return render_template("delete_search.html", query=asked, albums=albums, page=page, pages=pages)

    @app.get("/library/album/delete")
    def delete_page():
        rel, folder = asked_folder()
        return refused("album_gone", 404) if folder is None else choice(rel, folder)

    @app.post("/library/album/delete")
    def delete_tracks():
        """Show what deleting the ticked tracks takes away, or with apply=1 and confirm=1, queue it."""
        rel, folder = asked_folder()
        if folder is None:
            return refused("album_gone", 404)
        seen = picked(folder)
        if not seen:
            return choice(rel, folder, none_picked=True)
        planned = delete.plan(delete.Options(
            root=ctx.root, state_dir=ctx.state_dir,
            targets=[delete.Target(folder / name, (size, mtime)) for name, size, mtime in seen]),
            lambda _msg: None)
        if planned.refused:
            return choice(rel, folder, changed=True), 409
        apply = request.form.get("apply") == "1"
        if apply and request.form.get("confirm") == "1":
            return submit(ctx, "delete", {"folder": rel, "files": seen}, True,
                          None if folder in planned.folders else rel)
        return render_template("delete_confirm.html", folder=rel, seen=json.dumps(seen), planned=planned,
                               shown=lambda path: relative(path, ctx.root), unconfirmed=apply,
                               days=delete.TRASH_DAYS, query=words())
