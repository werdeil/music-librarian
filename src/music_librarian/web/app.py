"""The dashboard: its context, the overview and the header's activity, and the app put together
from the pages of history.py, albums.py and reviews.py, behind the checks of security.py.

Everything shown is read from the state folder and the Inbox on each request; the pages
themselves change nothing.
"""
import os
import threading
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import time as clock

from flask import Flask, g, jsonify, render_template, request, url_for
from werkzeug.security import safe_join

from music_librarian import __version__
from music_librarian.core import runs
from music_librarian.core.files import JUNK_NAMES
from music_librarian.lyrics import enabled_providers
from music_librarian.deezer import config as deezer_config, kept as deezer_kept
from music_librarian.editions import discogs
from music_librarian.media import artwork
from music_librarian.web import (albums, deezer, deletion, download, failed, history, library, playcounts,
                                 reviews, security, thumbs, uploads)
from music_librarian.web.common import (LASTING, compressed, kept_collection, place, server_timing, texts,
                                        validated_genres, when)
from music_librarian.web.history import duration, shown, stoppable, to_check
from music_librarian.web.i18n import TRANSLATIONS, pick_lang
from music_librarian.web.passes import LONG_WHEN, OPTION_GROUPS, OPTIONS

BACKGROUND = "#212121"
HOME_PASSES = ("import", "organize", "enrich", "scan")


def home_passes():
    """The passes the overview offers: physical too once Discogs can be asked."""
    return HOME_PASSES + (("physical",) if discogs.token() else ())
POLLED = {"static", "health", "manifest", "built", "activity_fragment", "run_log", "album_cover",
          "album_thumb", "request_state", "speculation_rules", "download_state"}
# a page is fetched as the pointer rests on its link: no GET of the dashboard changes anything
SPECULATION = {"prefetch": [{"where": {"and": [{"href_matches": "/*"},
                                               {"not": {"selector_matches": "[download], [target]"}}]},
                             "eagerness": "moderate"}]}


@dataclass
class Context:  # pylint: disable=too-many-instance-attributes  # one per setting of watch shown
    """What the dashboard shows of the watch that serves it."""
    root: Path
    inbox: Path
    state_dir: Path
    interval: float = 30
    organize_at: time | None = None
    enrich_at: tuple | None = None   # (weekday, time), as watch.weekly parses it
    physical_at: tuple | None = None
    requests: object = None          # web.passes.Requests; None shows no form
    hosts: frozenset = frozenset()   # the names it answers to besides security.local_host's
    lyrion: object = None            # integrations.lyrion.Lyrion; None shows no Lyrion page


def next_daily(now, at):
    slot = datetime.combine(now.date(), at)
    return slot if slot > now else slot + timedelta(days=1)


def next_weekly(now, day, at):
    slot = datetime.combine(now.date() + timedelta(days=(day - now.weekday()) % 7), at)
    return slot if slot > now else slot + timedelta(days=7)


def inbox_state(inbox: Path):
    """The names of the entries in the Inbox's _failed/, or None for a missing Inbox."""
    return failed.entries(inbox) if inbox.is_dir() else None


def without_login(url):
    parts = urlsplit(url)
    return parts._replace(netloc=parts.netloc.rpartition("@")[2]).geturl()


def environment(ctx: Context):
    """What the overview shows of the setup watch runs with, beside its folders."""
    validated = validated_genres(ctx.state_dir)
    scan = ctx.lyrion.scan if ctx.lyrion else None
    return dict(providers=[name for name, _ in enabled_providers()],
                genres=None if validated is None else len(set(validated.values())),
                lyrion_db=ctx.lyrion.db if ctx.lyrion else None,
                lyrion_url=without_login(scan.url) if scan else None,
                lyrion_rescans=bool(ctx.lyrion and ctx.lyrion.rescans), deezer=deezer_state(ctx))


def deezer_state(ctx: Context):
    """What the overview shows of the Deezer download: None while its keys are not set, else where
    its arl comes from ("kept", "env" or None), whether Deezer refused it, and whether the extension
    has a key."""
    if ctx.requests is None or not deezer_config.keys_set():
        return None
    current = deezer_config.arl(state_dir=ctx.state_dir)
    source = "kept" if deezer_kept.arl(ctx.state_dir) else "env" if current else None
    return dict(arl=source, refused=bool(current) and deezer_kept.refused(ctx.state_dir, current) is not None,
                extension=bool(deezer_kept.extension_key(ctx.state_dir)))


def manifest_of(t):
    """The web app manifest that lets a browser install the dashboard, its strings from `t`."""
    def icon(name, size, purpose="any"):
        return dict(src=url_for("static", filename=name), sizes=f"{size}x{size}", type="image/png",
                    purpose=purpose)
    home = url_for("home")
    return dict(name="music-librarian", short_name="Librarian", description=t["app_description"],
                lang=pick_lang(request.accept_languages), start_url=home, scope=home,
                display="standalone", background_color=BACKGROUND, theme_color=BACKGROUND,
                share_target=dict(action=url_for("deezer_share"), method="GET",
                                  params=dict(title="title", text="text", url="url")),
                icons=[icon("icon-192.png", 192), icon("icon-512.png", 512),
                       icon("icon-maskable-512.png", 512, "maskable")])


def static_stamp(folder, filename):
    """What changes when the static file does, for its URL: its time, "" for none."""
    path = safe_join(folder, filename)
    try:
        return str(os.stat(path).st_mtime_ns) if path else ""
    except OSError:
        return ""


def create_app(ctx: Context, build_now=False, stopped: threading.Event | None = None):
    """The dashboard's app; with `build_now`, its lists start building at once, else on the
    first request, and its covers are kept warm until `stopped` is set."""
    app = Flask(__name__)
    token = security.register(app, ctx)
    index = library.Index(ctx.root, ctx.state_dir)
    later = reviews.Postponed(ctx.state_dir)
    orphans_waiting, orphans = playcounts.register(app, ctx, later)
    waiting, queues = reviews.register(app, ctx, index, later, orphans_waiting if ctx.lyrion else None)
    history.register(app, ctx)
    albums.register(app, ctx, index, later)
    deletion.register(app, ctx)
    download.register(app, ctx, stopped or threading.Event())
    uploads.register(app, ctx)
    failed.register(app, ctx)
    deezer.register(app, ctx)
    deezer.register_extension(app, ctx)
    built_in_background = (index.albums, *queues, *orphans)
    credit_queue, genre_queue, type_queue = queues
    shows = {"library_page": (index.albums,), "artist_page": (index.albums,),
             "missed_lyrics": (index.albums,), "physical_questions": (index.albums,),
             "cover_questions": (index.albums,),
             "reviews_page": (*queues, index.albums),
             "review_split": (credit_queue,), "review_dedupe": (credit_queue,),
             "split_questions": (credit_queue,), "dedupe_questions": (credit_queue,),
             "genre_questions": (genre_queue,),
             "review_genres": (genre_queue,), "genre_list_page": (genre_queue,),
             "type_questions": (type_queue,), "review_releasetypes": (type_queue,),
             "type_list_page": (type_queue,), "untyped_albums": (index.albums,),
             "lyrion_page": orphans, "lyrion_orphan": orphans}

    @app.context_processor
    def language():
        lang = pick_lang(request.accept_languages)
        return dict(lang=lang, t=TRANSLATIONS[lang], ctx=ctx, version=__version__, csrf=token,
                    num=lambda n: f"{n:,}".replace(",", TRANSLATIONS[lang]["thousands"]),
                    waiting_total=lambda: sum(n or 0 for n in waiting().values()), activity=activity(),
                    rebuilding=request.endpoint in shows and not settled(request.endpoint),
                    cover_url=cover_url, build_percent=lambda: build_percent(request.endpoint), place=place(),
                    small_cover=artwork.SMALL,
                    release_name=lambda kind: release_name(TRANSLATIONS[lang], kind))

    def release_name(t, kind):
        """A validated release type as the pages show it: its name in `t`, else capitalized."""
        return t.get(f"release_{kind}") or kind[:1].upper() + kind[1:]

    def cover_url(rel, small=False):
        return url_for("album_thumb" if small else "album_cover", folder=rel,
                       v=thumbs.cover_version(ctx.root, rel))

    def settled(page=None):
        """Whether the lists `page` shows are built, every list without a page."""
        return all(value.ready() for value in shows.get(page, built_in_background))

    def build_percent(page=None):
        values = shows.get(page, built_in_background)
        return round(100 * sum(value.progress() for value in values) / len(values))

    def start_builds():
        for value in built_in_background:
            value.start()

    @app.before_request
    def start_timing():
        g.started = clock.perf_counter()

    app.after_request(compressed)

    @app.after_request
    def timing_header(response):
        if "started" in g:
            response.headers["Server-Timing"] = server_timing(g.started)
        return response

    @app.url_defaults
    def static_version(endpoint, values):
        if endpoint == "static" and "filename" in values:
            stamps = g.setdefault("static_stamps", {})
            name = values["filename"]
            if name not in stamps:
                stamps[name] = static_stamp(app.static_folder, name)
            values.setdefault("v", stamps[name])

    @app.after_request
    def lasting_static(response):
        if request.endpoint == "static" and response.status_code == 200 \
                and request.args.get("v") == static_stamp(app.static_folder, request.view_args["filename"]):
            response.headers["Cache-Control"] = LASTING
        return response

    @app.before_request
    def start_builds_on_request():
        if request.endpoint not in POLLED:
            start_builds()

    @app.after_request
    def speculation_header(response):
        if response.mimetype == "text/html":
            response.headers["Speculation-Rules"] = f'"{url_for("speculation_rules")}"'
        return response

    @app.get("/speculation-rules.json")
    def speculation_rules():
        response = jsonify(SPECULATION)
        response.mimetype = "application/speculationrules+json"
        return response

    @app.get("/health")
    def health():
        return {"status": "ok", "version": __version__}

    @app.get("/manifest.webmanifest")
    def manifest():
        response = jsonify(manifest_of(texts()))
        response.mimetype = "application/manifest+json"
        return response

    @app.get("/")
    def home():
        t = texts()
        now = datetime.now()
        latest = {c: shown(r) for c, r in runs.latest(ctx.state_dir).items()}
        week_ago = (now - timedelta(days=7)).timestamp()
        problems = sum(1 for r in runs.since(ctx.state_dir, week_ago)[:runs.KEEP] if to_check(r))
        schedule = [("import", t["every_seconds"].format(n=f"{ctx.interval:g}"), None)]
        if ctx.organize_at:
            schedule.append(("organize", t["daily_at"].format(at=f"{ctx.organize_at:%H:%M}"),
                             when(next_daily(now, ctx.organize_at).timestamp())))
        else:
            schedule.append(("organize", t["not_scheduled"], None))
        if ctx.enrich_at:
            day, at = ctx.enrich_at
            schedule.append(("enrich", t["weekly_at"].format(day=t["days"][day], at=f"{at:%H:%M}"),
                             when(next_weekly(now, day, at).timestamp())))
        else:
            schedule.append(("enrich", t["not_scheduled"], None))
        if ctx.physical_at:
            day, at = ctx.physical_at
            schedule.append(("physical", t["weekly_at"].format(day=t["days"][day], at=f"{at:%H:%M}"),
                             when(next_weekly(now, day, at).timestamp())))
        inbox = inbox_state(ctx.inbox)
        return render_template(
            "home.html", **to_do(inbox), latest=latest, schedule=schedule, problems=problems,
            inbox=inbox,
            passes={command: OPTIONS[command] for command in home_passes()}, long_when=LONG_WHEN,
            option_groups=OPTION_GROUPS,
            env=environment(ctx), deezer_keys=deezer_config.keys_set(),
            deezer_ready=deezer_config.enabled(state_dir=ctx.state_dir),
            upload=dict(extensions=sorted(uploads.SENT_EXT), junk=sorted(JUNK_NAMES),
                        max_file=uploads.MAX_FILE))

    def to_do(inbox):
        """What the Library section shows, `inbox` as inbox_state() returns it: `stats` None until
        the index is first built, `building` while a rebuild runs behind the figures shown."""
        stats = index.stats()
        downloads = deezer_state(ctx)
        todo = dict(waiting(), failed=len(inbox or ()),
                    deezer_arl=int(bool(downloads and (downloads["refused"] or not downloads["arl"]))))
        return dict(todo=todo, switched_off=set(reviews.KINDS) - set(todo), stats=stats,
                    scanned=library.cache_stamp(ctx.state_dir)[0] is not None,
                    building=stats is not None and not index.albums.ready(),
                    percent=round(100 * index.albums.progress()),
                    physical_kept=kept_collection(ctx.state_dir) is not None,
                    deezer_arl_missing=bool(downloads and not downloads["arl"]),
                    genre_list=validated_genres(ctx.state_dir) is not None)

    @app.get("/tiles")
    def tiles_fragment():
        return render_template("_tiles.html", **to_do(inbox_state(ctx.inbox)))

    def activity():
        """The passes running now, those the dashboard queued and the last one ended, for the header."""
        recent = runs.recent(ctx.state_dir, 20)
        running = [dict(shown(r), stoppable=stoppable(ctx, r))
                   for r in recent if runs.status(r) == runs.RUNNING]
        last = next((shown(r) for r in recent if runs.status(r) != runs.RUNNING), None)
        return dict(running=running, queued=ctx.requests.pending() if ctx.requests else [], last=last,
                    lyrion_scan=lyrion_scan())

    def lyrion_scan():
        """The scan of Lyrion's being followed, as last read: never asked about from here."""
        scan = ctx.lyrion.scan if ctx.lyrion else None
        read = scan.shown if scan else None
        if read is None:
            return None
        percent = round(100 * read["done"] / read["total"]) if read["total"] else None
        return dict(read, percent=percent, duration=duration(clock.time() - read["since"]))

    @app.get("/built")
    def built():
        page = request.args.get("page")
        return jsonify(ready=settled(page), percent=build_percent(page))

    @app.get("/activity")
    def activity_fragment():
        return render_template("_activity.html")

    @app.errorhandler(404)
    def not_found(_error):
        return render_template("not_found.html"), 404

    if build_now:
        start_builds()
        threading.Thread(target=compile_templates, args=(app,), name="web-templates", daemon=True).start()
        threading.Thread(target=thumbs.keep_warm, name="web-thumbs", daemon=True,
                         args=(ctx.root, ctx.state_dir, index, stopped or threading.Event())).start()
    return app


def compile_templates(app):
    """Have Jinja compile every template ahead of its first page."""
    for name in app.jinja_env.list_templates():
        app.jinja_env.get_template(name)
