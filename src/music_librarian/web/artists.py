"""An artist's page: a name the album artist, artist and composer tags credit, as Lyrion splits
them on ";", its tracks counted by field, its albums, and its renaming: the tags crediting it
rewritten by a tag pass, and an alias written for what is imported later."""
from flask import abort, redirect, render_template, request, url_for

from music_librarian import tag
from music_librarian.dedupe import FIELDS
from music_librarian.split.rules import LYRION_SEPARATOR, key, names_of
from music_librarian.web import library
from music_librarian.web.common import submit


def register(app, ctx, index, reviews):
    """Add the artist's page to the app, the tracks read from `index` (a library.Index), the
    alias written through `reviews` (a reviews.Reviews)."""

    def artist_view(name, status=200, **shown):
        catalog = index.catalog()
        if catalog is None:
            return render_template("artist.html", name=name, building=True)
        artist = library.artist_of(catalog, name)
        albums = [a for a in catalog.albums if a.folder in artist.albums] if artist else []
        return render_template("artist.html", name=name, artist=artist, albums=albums,
                               new=shown.pop("new", name), **shown), status

    @app.get("/library/artist")
    def artist_page():
        name = request.args.get("name", "")
        if not name:
            abort(404)
        return artist_view(name)

    @app.post("/library/artist")
    def rename_artist():
        """Show what renaming the artist changes on its page, or with apply=1, write the alias
        and queue the tag pass applied."""
        old = request.form.get("name", "")
        new = " ".join(request.form.get("new", "").split())
        catalog = index.catalog()
        if not old or catalog is None:
            abort(400)
        if not new or new == old:
            return redirect(url_for("artist_page", name=old))
        loop = reviews.loop_of(old, new)
        if loop:
            return artist_view(old, 409, new=new, loop=" → ".join(loop))
        asked = renamed(catalog, old, new)
        if request.form.get("apply") == "1":
            reviews.rename(old, new)
            return submit(ctx, "tag", {"edits": asked}, True)
        edits = [tag.Edit(ctx.root / path, name, value, seen) for path, name, value, seen in asked]
        shown = tag.preview(tag.Options(root=ctx.root, edits=edits, state_dir=ctx.state_dir))
        return artist_view(old, new=new, preview=library.preview_changes(shown, ctx.root))


def renamed(catalog, old, new):
    """The tag pass's edits, [[path, field, value, values seen]], that credit `new` where a
    field of a single value credits `old`, the name kept once."""
    out = []
    for t in catalog.tracks:
        for field in FIELDS:
            values = t.values.get(field, [])
            if len(values) != 1 or old not in names_of(values[0]):
                continue
            names = {}
            for n in names_of(values[0]):
                names.setdefault(key(new if n == old else n), new if n == old else n)
            out.append([f"{t.folder}/{t.name}", field, LYRION_SEPARATOR.join(names.values()), values])
    return out


def tsv(artists):
    """The library.Artists as tab-separated text, a header line then one line per name: the name, its
    albums, and its tracks in each credit field."""
    head = ["name", "albums", *FIELDS]
    rows = [[" ".join(a.name.split()), str(len(a.albums)), *(str(a.roles[f]) for f in FIELDS)]
            for a in artists]
    return "".join("\t".join(row) + "\n" for row in [head, *rows])
