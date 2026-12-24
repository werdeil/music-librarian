"""The library's pages: the albums and tracks of the metadata cache, searched field by field, those
without lyrics or with a field holding a value twice, an album's page with its tracks' lyrics and
its cover, and the forms that queue their edits."""
import io
import json
from urllib.parse import parse_qsl, urlencode

from flask import (abort, jsonify, redirect, render_template, request, send_file, send_from_directory,
                   url_for)
from werkzeug.datastructures import MultiDict

from music_librarian import cover, dates, editions, releasetypes, repeats, tag
from music_librarian.core import runs
from music_librarian.core.files import AUDIO_EXT, is_junk
from music_librarian.core.lock import EXIT_LOCKED
from music_librarian.enrich import genres, lyrics as enrich_lyrics
from music_librarian.lyrics import INSTRUMENTAL, awaited
from music_librarian.media import artwork, fields, metadata_cache, tags
from music_librarian.split import guests
from music_librarian.split.rules import guests_to_add, names_of, title_without_feat
from music_librarian.web import artists, history, library, physical, query, thumbs
from music_librarian.web.common import (LASTING, POSTPONED, WORK_LISTS, paged, place, refused, submit, texts,
                                        timed, validated_genres)
from music_librarian.web.passes import CANCELLED, DONE, keep_upload, upload_path

MAX_UPLOAD = 32 * 1024 * 1024
AHEAD = 2   # albums of a work list read ahead of their page
LISTED = {"lyrics": library.without_lyrics, "mixed": library.with_mixed, "dates": library.with_dates,
          "feat": library.with_feat, "repeats": library.with_repeats}
PROVIDERS = {"lrclib": "LRCLIB", "netease": "NetEase", "musixmatch": "Musixmatch"}
NEEDED = ("album", "year", "genre", "disctotal", "releasetype")   # the album fields no track may lack
DIFFER, MISSING, OUTSIDE = "differ", "missing", "outside"   # why an album field is marked, with dates.FORMAT


def rejection(t, candidate):
    """One candidate a lyrics lookup turned down, in words: what the provider had and how it differs."""
    differs = []
    for field in candidate["differs"]:
        if field != "duration":
            differs.append(t[f"lookup_differs_{field}"])
        elif candidate["duration"] is None or candidate["expected"] is None:
            differs.append(t["lookup_differs_duration_unknown"])
        else:
            differs.append(t["lookup_differs_duration"].format(
                got=query.minutes(candidate["duration"]), expected=query.minutes(candidate["expected"])))
    return t["lookup_candidate"].format(
        source=PROVIDERS.get(candidate["provider"], candidate["provider"]),
        title=candidate["title"] or "?", artist=candidate["artist"] or "?", differs=", ".join(differs))


def outside_types(album, mapping):
    """The release types of `album` the list's `mapping` does not know; none when it cannot be read (None)."""
    if mapping is None:
        return ()
    return tuple(kind for kind in album.types if releasetypes.resolve([kind], mapping) is None)


def with_wrong_type(albums, mapping, later=None):
    """The albums with a track without release type or a type outside the list's `mapping`, those
    with the most tracks without one first, those of `later` last as library.without_lyrics orders them."""
    later = later or {}
    return sorted((a for a in albums if a.untyped or outside_types(a, mapping)),
                  key=lambda a: (later.get(a.folder, 0.0), -a.untyped, a.folder))


def album_marks(tracks, kinds=None):
    """{album field: why the album page marks it}: DIFFER when the readable `tracks` hold different
    values, MISSING when one lacks a field of NEEDED (the album artist too unless every track is flagged
    compilation), dates.FORMAT for a year that is not one alone, OUTSIDE for a release type the list's
    mapping `kinds` does not know."""
    values = [library.album_values(library.as_tags(held)) for _, held in tracks if held]
    needed = NEEDED if values and all(v["compilation"] for v in values) else (*NEEDED, "albumartist")
    out = {}
    for name in library.ALBUM_FIELDS:
        if len({v[name] for v in values}) > 1:
            out[name] = DIFFER
        elif name in needed and any(not v[name] for v in values):
            out[name] = MISSING
    if "year" not in out and dates.FORMAT in dates.problems([v["year"] for v in values]):
        out["year"] = dates.FORMAT
    if "releasetype" not in out and kinds is not None and values and values[0]["releasetype"] \
            and releasetypes.resolve([values[0]["releasetype"]], kinds) is None:
        out["releasetype"] = OUTSIDE
    return out


def register(app, ctx, index, later):
    """Add the library's pages to the app, the albums read from `index` (a library.Index), the
    albums put off in the list of tracks without lyrics kept in `later` (a reviews.Postponed)."""
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD

    def searched(args):
        """What the library page shows for the request's arguments `args`, the albums or tracks
        found None until the album list is built."""
        words = args.get("q", "").strip()
        sort = args.get("sort") if args.get("sort") in library.SORTS else "artist"
        view = args.get("view") if args.get("view") in library.VIEWS else "albums"
        search = query.from_args(args)
        keep = dict(q=words or None, sort=None if sort == "artist" else sort,
                    view=None if view == "albums" else view)
        address = urlencode({k: v for k, v in {**keep, **search.args()}.items() if v}, doseq=True, safe=":")
        catalog = index.catalog()
        found = None if catalog is None else library.find(catalog, words, search, sort, view)
        return dict(query=words, sort=sort, view=view, search=search, keep=keep, address=address,
                    filtered=bool(words or search.conditions), found=found,
                    empty=catalog is not None and not catalog.albums)

    @app.get("/library")
    def library_page():
        shown = searched(request.args)
        rows = [condition_row(c) for c in shown["search"].conditions] + [condition_row(None)]
        t = texts()
        shown.update(rows=rows, groups=query.GROUPS, operators=query.OPERATORS, bare=query.BARE,
                     kinds=query.FIELDS,
                     presets={name: {**search.args(), **shown["keep"]}
                              for name, search in query.PRESET_SEARCHES.items()},
                     operator_names={op: t[f"op_{op}"] for ops in query.OPERATORS.values() for op in ops},
                     paging={**shown["keep"], **shown["search"].args()},
                     views={name: url_for("library_page", **{**shown["keep"], **shown["search"].args(),
                                                             "view": None if name == "albums" else name})
                            for name in library.VIEWS})
        found = shown.pop("found")
        if found is None:
            return render_template("library.html", building=True, **shown)
        at = {a.folder: i for i, a in enumerate(found.albums)}
        if shown["view"] == "artists":
            named = library.find_artists(index.catalog(), shown["query"], shown["search"])
            listed, page, pages = paged(named, library.TRACK_PAGE)
            total = len(named)
        elif shown["view"] == "tracks":
            listed, page, pages = paged(found.tracks, library.TRACK_PAGE)
            total = len(found.tracks)
        else:
            listed, page, pages = paged(found.albums, library.PAGE)
            total = len(found.albums)
        return render_template("library.html", total=total, page=page, pages=pages, listed=listed,
                               counts=found.counts, matched=found.matched, at=at,
                               columns=shown["search"].columns(), cell=query.cell, **shown)

    @app.get("/library/artists.tsv")
    def artists_download():
        """The artists the library page's search lists, as a text file to download; nothing is written."""
        shown = searched(request.args)
        catalog = index.catalog()
        if catalog is None:
            abort(503)
        text = artists.tsv(library.find_artists(catalog, shown["query"], shown["search"]))
        return send_file(io.BytesIO(text.encode("utf-8")), "text/tab-separated-values; charset=utf-8",
                         as_attachment=True, download_name="artists.tsv")

    def condition_row(c):
        """A row of the search form: a condition, or a blank one for None."""
        if c is None:
            return dict(field="any", tag="", op="contains", value="", upto="", kind=query.TEXT, blank=True)
        field, name = ("tag", c.field[4:]) if c.field.startswith("tag.") else (c.field, "")
        return dict(field=field, tag=name, op=c.op, value=c.value, upto=c.upto, kind=c.kind, blank=False)

    def followed(rel):
        """The pass ?request= names, as the album's page follows it: the request, its run once
        recorded, the journal it wrote, and where to ask whether it ended; None without one."""
        asked = ctx.requests.get(request.args.get("request", type=int)) if ctx.requests else None
        if asked is None:
            return None
        run = runs.get(ctx.state_dir, asked.run_id) if asked.run_id is not None else None
        journal = history.run_journal(ctx, run)
        return dict(asked=asked, run=history.shown(run) if run else None,
                    progress=history.progress(ctx.state_dir, run),
                    done=asked.state in (DONE, CANCELLED), journal=journal.name if journal else None,
                    locked=asked.state == DONE and asked.code == EXIT_LOCKED,
                    poll=url_for("request_state", request_id=asked.id, folder=rel, **place()))

    def work_list(name):
        """The albums of the work list `name`, in its order; None until the album list is built."""
        if name == "search":
            found = searched(MultiDict(parse_qsl(place().get("search", ""))))["found"]
            return None if found is None else found.albums
        everything = index.get()
        if everything is None:
            return None
        if name == "repeats":
            return library.with_repeats(everything)
        return ordered(name, everything)

    def ordered(name, everything):
        """The albums of the work list `name` of POSTPONED, those put off last."""
        if name == "untyped":
            return with_wrong_type(everything, type_mapping(), later.times(name))
        return LISTED[name](everything, later.times(name))

    def type_mapping():
        return releasetypes.mapping_of(releasetypes.list_path(ctx.state_dir))

    def warm(*rels):
        library.WARMER.ask(*filter(None, (library.album_folder(ctx.root, r) for r in rels)))

    def in_work_list(rel, sorted_out=False):
        """Where the album stands in the work list it was opened from, with its neighbours and its
        number, in the lyrics list counted from the first album not put off in the round under way;
        for an album the list no longer holds (fixed, or with `sorted_out` its page holding no track
        to sort out, whatever the album list says), its neighbours where it stood. None without one."""
        where = place()
        albums = work_list(where["list"]) if where else None
        if albums is None:
            return None
        folders = [a.folder for a in albums
                   if not (sorted_out and where["list"] == "lyrics" and a.folder == rel)]
        if rel in folders:
            at = folders.index(rel)
            before, after = at - 1, at + 1
        else:
            at = None
            after = min(where["at"], len(folders))
            before = after - 1
        page = url_for(WORK_LISTS[where["list"]])
        if where.get("search"):
            page += "?" + where["search"]
        keep = {k: v for k, v in where.items() if k != "at"}

        def step(folder, position):
            return url_for("album_page", folder=folder, **keep, at=position)
        ahead = dict.fromkeys(folders[(after + i) % len(folders)] for i in range(AHEAD)) if folders else {}
        warm(*[f for f in ahead if f != rel])
        postponed = where["list"] in POSTPONED
        seen = later.seen(where["list"], folders) if postponed and at is not None else 0
        return dict(name=where["list"], page=page, position=at, later=postponed,
                    number=None if at is None else (seen + at) % len(folders) + 1, total=len(folders),
                    previous=step(folders[before], before) if before >= 0 else None,
                    next=step(folders[after], after) if after < len(folders)
                    else step(folders[0], 0) if postponed and folders and folders[0] != rel
                    else None)

    def shown_value(name, values):
        """A field's values as the preview shows them, the lyrics by their number of lines."""
        t = texts()
        if not values:
            return t["value_none"]
        if name != fields.LYRICS:
            return fields.brief(name, values)
        if values[0] == INSTRUMENTAL:
            return t["lyrics_instrumental"]
        lines = len(values[0].split("\n"))
        return (t["line_one"] if lines == 1 else t["line_many"]).format(n=lines)

    def album_view(rel, folder, status=200, **shown):
        """The album's page, `shown` adding what a form posted to it asks to show."""
        with timed("files"):
            tracks = library.tracks_of(folder)
        lyrics = library.with_lyrics(tracks)
        gains = {name: values[fields.REPLAYGAIN] if values else [] for name, values in tracks}
        repeated = library.repeated_fields(tracks)
        total = library.total_length(tracks)
        mapping = validated_genres(ctx.state_dir) or {}
        with timed("list"):
            catalog = index.catalog()
            waiting = catalog.awaited.get(rel, set()) if catalog else set()
            sorted_out = not any(values and lyrics[name] is False and name not in waiting
                                 for name, values in tracks)
            counted = catalog.album(rel) if catalog else None
            if not sorted_out or (counted and counted.without_lyrics):
                index.settle(rel, sorted_out)
            found = library.reread_album(tracks)
            if counted and any(getattr(counted, name) != value for name, value in found.items()):
                index.note(rel, found)
            work = in_work_list(rel, sorted_out)
        owned = physical.album_state(tracks)
        page = render_template("album.html", folder=rel, tracks=tracks, common=library.common(tracks),
                               spread=library.spread(tracks),
                               discs=library.discs_shown(tracks),
                               composers=library.filled(tracks, "composer"),
                               groupings=library.filled(tracks, "grouping"),
                               disc_of=library.disc_of,
                               disc_names=library.disc_names(tracks),
                               seen=library.seen_state(tracks), genres=sorted(set(mapping.values())),
                               release_types=releasetypes.validated(releasetypes.list_path(ctx.state_dir)),
                               lyrics=lyrics, mark=INSTRUMENTAL,
                               awaited=waiting,
                               unsorted=len(catalog.unsorted(rel)) if catalog and not sorted_out else 0,
                               repeated=repeated, repeated_album=library.album_repeats(repeated),
                               marks=album_marks(tracks, type_mapping()),
                               lengths={n: query.minutes(v[fields.LENGTH]) if v else None
                                        for n, v in tracks},
                               total=None if total is None else history.duration(total),
                               gains={n: fields.track_gain(v) or ("?" if v else None)
                                      for n, v in gains.items()},
                               followed=followed(rel), work=work, physical=owned,
                               guests={file: (named, kept, guests_to_add(title, [artist]),
                                              title_without_feat(title))
                                       for file, artist, title, named, kept
                                       in guests.Kept(ctx.state_dir).listed(tracks)},
                               covers=library.album_covers(ctx.state_dir, folder), **shown)
        return page, status

    @app.get("/library/album")
    def album_page():
        rel = request.args.get("folder", "")
        folder = library.album_folder(ctx.root, rel)
        if folder is None:
            return refused("album_gone", 404)
        return album_view(rel, folder, unchanged=request.args.get("unchanged") == "1")

    @app.get("/library/lyrics")
    def missed_lyrics():
        everything = index.get()
        if everything is None:
            return render_template("lyrics.html", building=True)
        albums = ordered("lyrics", everything)
        shown, page, pages = paged(albums, library.PAGE)
        warm(*[a.folder for a in shown[:AHEAD]])
        return render_template("lyrics.html", items=shown, postponed=later.times("lyrics"),
                               offset=(page - 1) * library.PAGE,
                               tracks=sum(a.without_lyrics for a in albums), count=len(albums),
                               page=page, pages=pages,
                               awaited=len(awaited.entries(ctx.state_dir)))

    @app.get("/library/mixed")
    def mixed_albums():
        everything = index.get()
        if everything is None:
            return render_template("mixed.html", building=True)
        albums = ordered("mixed", everything)
        shown, page, pages = paged(albums, library.PAGE)
        return render_template("mixed.html", items=shown, postponed=later.times("mixed"),
                               offset=(page - 1) * library.PAGE,
                               count=len(albums), page=page, pages=pages)

    @app.get("/library/dates")
    def dated_albums():
        everything = index.get()
        if everything is None:
            return render_template("dates.html", building=True)
        albums = ordered("dates", everything)
        shown, page, pages = paged(albums, library.PAGE)
        return render_template("dates.html", items=shown, postponed=later.times("dates"),
                               offset=(page - 1) * library.PAGE,
                               count=len(albums), page=page, pages=pages)

    @app.get("/library/untyped")
    def untyped_albums():
        everything = index.get()
        if everything is None:
            return render_template("untyped.html", building=True)
        kinds = type_mapping()
        albums = with_wrong_type(everything, kinds, later.times("untyped"))
        shown, page, pages = paged(albums, library.PAGE)
        return render_template("untyped.html", items=shown, postponed=later.times("untyped"),
                               offset=(page - 1) * library.PAGE, count=len(albums), page=page, pages=pages,
                               outside={a.folder: outside_types(a, kinds) for a in shown},
                               unknown=len({k for a in albums for k in outside_types(a, kinds)}),
                               rules=len(releasetypes.entries(releasetypes.list_path(ctx.state_dir))))

    @app.get("/library/feat")
    def feat_albums():
        everything = index.get()
        if everything is None:
            return render_template("feat.html", building=True)
        albums = ordered("feat", everything)
        shown, page, pages = paged(albums, library.PAGE)
        return render_template("feat.html", items=shown, postponed=later.times("feat"),
                               offset=(page - 1) * library.PAGE,
                               tracks=sum(a.feat for a in albums), count=len(albums), page=page, pages=pages,
                               kept=len(guests.entries(ctx.state_dir)))

    @app.get("/library/repeats")
    def repeated_values():
        everything = index.get()
        if everything is None:
            return render_template("repeats.html", building=True)
        albums = ordered("repeats", everything)
        shown, page, pages = paged(albums, library.PAGE)
        return render_template("repeats.html", items=shown, postponed=later.times("repeats"),
                               offset=(page - 1) * library.PAGE,
                               tracks=sum(a.repeated for a in albums), count=len(albums),
                               page=page, pages=pages)

    @app.post("/library/album")
    def edit_album():
        """Show what the form changes on the album's page, or with apply=1, queue it applied."""
        rel = request.form.get("folder", "")
        folder = library.album_folder(ctx.root, rel)
        if folder is None:
            abort(404)
        try:
            seen = json.loads(request.form.get("seen", ""))
            if any(library.track_file(ctx.root, rel, name) is None for name, _ in seen["tracks"]):
                abort(400)
            asked = library.edits(rel, request.form, seen)
        except (ValueError, KeyError, TypeError):
            abort(400)
        apply = request.form.get("apply") == "1"
        new_cover, embedded = (kept_cover(), None) if apply else folder_cover(folder)
        if not asked and new_cover is None:
            return redirect(url_for("album_page", folder=rel, unchanged="1"))
        for _, name, value, _ in asked:
            try:
                fields.check(name, [value])
                if (why := repeats.refusal(name, [value])) is not None:
                    raise fields.FieldError(why)
            except fields.FieldError as e:
                return album_view(rel, folder, 400, form=request.form, bad_value=str(e), new_cover=new_cover)
        if apply:
            options = {"edits": asked, "cover": [rel, new_cover] if new_cover else None}
            return submit(ctx, "tag", options, True, rel)
        edits = [tag.Edit(ctx.root / path, name, value, seen) for path, name, value, seen in asked]
        shown = tag.preview(tag.Options(root=ctx.root, edits=edits, state_dir=ctx.state_dir))
        changes = library.preview_changes(shown, ctx.root, shown_value)
        changes["cover"] = embedded
        return album_view(rel, folder, form=request.form, preview=changes, new_cover=new_cover)

    def kept_cover():
        """The upload name of the cover a preview kept, None for none."""
        name = request.form.get("cover", "")
        return name if ctx.requests is not None and upload_path(ctx.state_dir, name) else None

    def folder_cover(folder):
        """(the upload name of the album's folder.jpg, kept for the tag pass to embed, (its size, the
        number of tracks whose embedded cover differs)), or (None, None) when there is no readable
        folder.jpg or every track embeds it."""
        jpg = cover.present(folder) if ctx.requests is not None else None
        data = jpg.read_bytes() if jpg else b""
        dims = artwork.image_size(data)
        if not dims:
            return None, None
        differ = sum(tags.read_cover(path) != data for path in cover.tracks_of(folder))
        if not differ:
            return None, None
        return keep_upload(ctx.state_dir, data), (cover.dimensions(dims).replace("x", " × "), differ)

    @app.get("/library/upload/<name>")
    def uploaded_cover(name):
        path = upload_path(ctx.state_dir, name)
        if path is None:
            abort(404)
        return send_from_directory(path.parent, path.name, mimetype="image/jpeg")

    @app.errorhandler(413)
    def too_large(_error):
        return refused("cover_too_large", 413, mb=MAX_UPLOAD // 1024 // 1024)

    @app.post("/library/track/lyrics/lookup")
    def look_up_lyrics():
        """What the providers have for one track of an album's page, for its lyrics box, looked up
        with the artist, title and album typed in its form: {"text": the lyrics, the INSTRUMENTAL
        mark or null, "message": what was found, "anyway": null, or what the first candidate turned down
        with lyrics answered, to take all the same: {"text", "label" of its button, "message" once taken}}."""
        path = library.track_file(ctx.root, request.form.get("folder", ""), request.form.get("file", ""))
        if path is None:
            abort(404)
        if ctx.requests is None:
            abort(403)
        typed = {key: next(iter(names_of(request.form.get(key, ""))), None)
                 for key in ("artist", "title", "album")}
        text, source, turned_down = enrich_lyrics.look_up_track(path, typed)
        t = texts()
        anyway = None
        if turned_down:
            message = t["lookup_rejected_by"].format(
                candidates=t["lookup_separator"].join(rejection(t, r) for r in turned_down))
            taken = next((r for r in turned_down if r["text"]), None)
            if taken:
                provider = PROVIDERS.get(taken["provider"], taken["provider"])
                anyway = {"text": taken["text"], "label": t["lookup_anyway"].format(source=provider),
                          "message": t["lookup_taken"].format(source=provider)}
        elif text is None:
            message = t.get(f"lookup_{source}".replace(" ", "_"), t["lookup_none"])
        else:
            key = "lookup_instrumental" if text == INSTRUMENTAL else "lookup_found"
            message = t[key].format(source=PROVIDERS.get(source, source))
        return jsonify(text=text, message=message, anyway=anyway)

    @app.post("/library/album/editions")
    def look_up_editions():
        """The editions the providers know of an album of the dashboard, looked up with the album artist
        and album typed in its form, as an HTML fragment for its page, each genre with the validated
        one the list gives it, each release type as (given, the one its list gives it, None outside it);
        those of another number of tracks or without a year folded away. Writes nothing."""
        folder = library.album_folder(ctx.root, request.form.get("folder", ""))
        if folder is None:
            abort(404)
        if ctx.requests is None:
            abort(403)
        snapshots = [tags.read_snapshot(p) for p in sorted(folder.iterdir())
                     if p.is_file() and p.suffix.lower() in AUDIO_EXT and not is_junk(p)]
        album = editions.album_of(snapshots, {"artist": request.form.get("albumartist", ""),
                                              "title": request.form.get("album", ""),
                                              "compilation": request.form.get("compilation", "")})
        found, source, unreachable = editions.look_up(album)
        mapping = validated_genres(ctx.state_dir) or {}
        kinds = releasetypes.mapping_of(releasetypes.list_path(ctx.state_dir)) or {}
        for edition in found:
            edition["genres"] = [(name, genres.resolve([name], mapping) or name)
                                 for name in edition["genres"]]
            given = edition.get("releasetype", "")
            edition["releasetype"] = (given, releasetypes.resolve([given], kinds) if given else None)
        held = source == editions.HELD
        if held:
            source = dict.fromkeys(n for e in found[1:] for n in e["sources"])
        kept = lambda e: e["exact"] or (e["year"] and (e["matches"] or e["tracks"] is None))
        others = [e for e in found if not kept(e)] if any(map(kept, found)) else []
        return render_template("_editions.html", editions=found, shown=[e for e in found if kept(e)] or found,
                               others=others, held=held, names=editions.NAMES,
                               source=", ".join(editions.NAMES[n] for n in source) if found else None,
                               why=None if found else source.replace(" ", "_"),
                               unreachable=", ".join(editions.NAMES[n] for n in unreachable))

    def track_meta(rel, path):
        """The track's metadata as the album list holds it, read from the file when it holds none."""
        catalog = index.catalog()
        known = [meta for t, meta in (catalog.bare if catalog else [])
                 if (t.folder, t.name) == (rel, path.name)]
        return known[0] if known else metadata_cache.metadata(tags.read_snapshot(path))

    @app.post("/library/track/lyrics/awaited")
    def await_lyrics():
        """Mark one track of an album's page as awaited, or with awaited=0 no longer;
        {"awaited": its state}."""
        rel = request.form.get("folder", "")
        path = library.track_file(ctx.root, rel, request.form.get("file", ""))
        if path is None:
            abort(404)
        if ctx.requests is None:
            abort(403)
        wanted = request.form.get("awaited") == "1"
        (awaited.mark if wanted else awaited.unmark)(ctx.state_dir, [track_meta(rel, path)])
        return jsonify(awaited=wanted)

    @app.post("/library/track/feat/kept")
    def keep_guests():
        """Keep one track of an album's page as it is in the list of feat. in the title, or with
        kept=0 no longer; {"kept": its state}."""
        path = library.track_file(ctx.root, request.form.get("folder", ""), request.form.get("file", ""))
        if path is None:
            abort(404)
        if ctx.requests is None:
            abort(403)
        try:
            values = fields.read_all(path)
        except Exception:
            abort(404)
        artist, title = guests.artist_of(values["artist"]), next(iter(values["title"]), "")
        wanted = request.form.get("kept") == "1"
        if wanted:
            guests.keep(ctx.state_dir, [(artist, title)])
        else:
            guests.release(ctx.state_dir, artist, title)
        return jsonify(kept=wanted)

    @app.post("/library/album/later")
    def album_later():
        """Put the album off to the end of its work list of POSTPONED, unless it left the list,
        then step on (see step_on)."""
        rel, name = request.form.get("folder", ""), request.form.get("list", "lyrics")
        if library.album_folder(ctx.root, rel) is None or name not in POSTPONED:
            abort(404)
        if rel in [a.folder for a in work_list(name) or []]:
            later.put(name, rel)
            if all(a.folder in later.times(name) for a in work_list(name)):
                later.reset(name)
        return step_on(rel, request.form.get("at", 0, type=int), name)

    def step_on(rel, at, name="lyrics"):
        """Open the album of the work list `name` now standing at `at`, where `rel` stood, the first
        one past the end; the list once none but `rel` is left."""
        folders = [a.folder for a in work_list(name) or []]
        following = next((i for i in (at, 0) if i < len(folders) and folders[i] != rel), None)
        if following is None:
            return redirect(url_for(WORK_LISTS[name]))
        return redirect(url_for("album_page", folder=folders[following], list=name, at=following))

    @app.get("/library/cover")
    def album_cover():
        return cover_response(small=False)

    @app.get("/library/thumb")
    def album_thumb():
        return cover_response(small=True)

    def cover_response(small):
        rel = request.args.get("folder", "")
        folder = library.album_folder(ctx.root, rel)
        if folder is None:
            abort(404)
        jpg = library.cover_file(folder)
        if small and jpg is not None:
            response = app.response_class(thumbs.thumb(ctx.state_dir, rel, jpg), mimetype="image/jpeg")
        elif (found := thumbs.cover(folder)) is None:
            response = send_from_directory(app.static_folder, "no-cover.svg")
        else:
            body, mime = (small and artwork.thumbnail(found[0], thumbs.SIDE)) or found
            response = app.response_class(body, mimetype=mime)
        # only a folder.jpg's time tells an embedded cover rewritten in place
        lasting = jpg is not None and request.args.get("v") == thumbs.cover_version(ctx.root, rel)
        response.headers["Cache-Control"] = LASTING if lasting else "max-age=300"
        return response
