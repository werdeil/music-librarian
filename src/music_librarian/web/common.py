"""What the dashboard's pages share: times as shown, the language's strings, a page of a list,
a refusal, and the pass a form queues."""
import gzip
import math
import os
import threading
import time
from contextlib import contextmanager
from datetime import datetime

from flask import abort, g, redirect, render_template, request, url_for
from werkzeug.exceptions import RequestEntityTooLarge

from music_librarian.enrich import genres
from music_librarian.physical import collection
from music_librarian.tag import genre_list
from music_librarian.web.i18n import TRANSLATIONS, pick_lang
from music_librarian.web.passes import OPTIONS


WORK_LISTS = {"repeats": "repeated_values", "mixed": "mixed_albums", "dates": "dated_albums",   # its page
              "untyped": "untyped_albums",
              "lyrics": "missed_lyrics", "feat": "feat_albums",
              "search": "library_page"}
# the work lists whose albums Later puts off
POSTPONED = ("lyrics", "mixed", "dates", "untyped", "feat", "repeats")
LASTING = f"max-age={365 * 24 * 3600}, immutable"   # for a URL that changes with what it serves
COMPRESSED = {"text/html", "text/css", "text/javascript", "text/plain", "application/json",
              "application/manifest+json", "image/svg+xml"}
COMPRESS_FROM = 1024   # bytes
RACY = 2_000_000_000   # ns: a file changed this lately may change again within its time's granularity

_read_files, _read_lock = {}, threading.Lock()


def read_kept(path, read):
    """read(path), kept until the file's time, size or inode changes, so a value shared by every
    caller and never to be changed."""
    try:
        st = os.stat(path)
        stamp = st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino
    except OSError:
        stamp = None
    with _read_lock:
        held = _read_files.get((path, read))
    if held and held[0] == stamp:
        return held[1]
    value = read(path)
    if stamp is None or time.time_ns() - stamp[1] >= RACY:
        with _read_lock:
            _read_files[path, read] = stamp, value
    return value


class ByBuild:
    """What was worked out from each of the last two builds, found by the object it derives from:
    a page still served the previous build while the next is prepared keeps its own."""

    def __init__(self):
        self.held, self.lock = [], threading.Lock()

    def get(self, key):
        with self.lock:
            return next((value for k, value in self.held if k is key), None)

    def put(self, key, value):
        with self.lock:
            self.held = [(key, value)] + [(k, v) for k, v in self.held if k is not key][:1]
        return value


def _collection(path):
    return collection.kept(path.parent)


def kept_collection(state_dir):
    """collection.kept(), read again only once its file changed: never to be changed."""
    return read_kept(state_dir / collection.FILE, _collection)


def _genre_list(path):
    return genre_list(path.parent, lambda _msg: None)


def validated_genres(state_dir):
    """tag.genre_list() of the state folder, read again only once the list changes."""
    return read_kept(genres.list_path(state_dir), _genre_list)


@contextmanager
def timed(name):
    """Add the time the block takes to the response's Server-Timing header, as `name`."""
    start = time.perf_counter()
    try:
        yield
    finally:
        g.setdefault("timings", []).append((name, time.perf_counter() - start))


def compressed(response):
    """The response gzipped when the request takes it and it is text worth it; a static file's ETag
    turned weak, as it names the file whatever its encoding."""
    if response.mimetype not in COMPRESSED or response.status_code != 200 \
            or "Content-Encoding" in response.headers \
            or (response.is_streamed and not response.direct_passthrough):
        return response
    response.vary.add("Accept-Encoding")
    if "gzip" not in request.accept_encodings:
        return response
    response.direct_passthrough = False
    data = response.get_data()
    if len(data) < COMPRESS_FROM:
        return response
    response.set_data(gzip.compress(data, compresslevel=6))
    response.headers["Content-Encoding"] = "gzip"
    etag, weak = response.get_etag()
    if etag and not weak:
        response.set_etag(etag, weak=True)
    return response


def server_timing(started):
    """The Server-Timing header of a request handled since `started` (time.perf_counter())."""
    parts = [*g.get("timings", []), ("total", time.perf_counter() - started)]
    return ", ".join(f"{name};dur={seconds * 1000:.1f}" for name, seconds in parts)


def when(timestamp):
    return f"{datetime.fromtimestamp(timestamp):%Y-%m-%d %H:%M}"


def texts():
    """The strings of the language the request asks for."""
    return TRANSLATIONS[pick_lang(request.accept_languages)]


def paged(items, size):
    """(the items of the page ?page= asks for, that page, the number of pages), a page out of
    range taken as the nearest one."""
    pages = max(math.ceil(len(items) / size), 1)
    page = min(max(request.args.get("page", 1, type=int), 1), pages)
    return items[(page - 1) * size:page * size], page, pages


def question_list(template, items, question, size, **shown):
    """A review's list page from `items`, the rows of its questions in the order it asks them, None
    while its queue is built: a page of them, each with `href`, its question at the endpoint
    `question`, and `start`, where Start leads."""
    if items is None:
        return render_template(template, building=True, **shown)
    rows, page, pages = paged(items, size)
    offset = (page - 1) * size
    asked = lambda n: url_for(question, **{"from": n})
    return render_template(template, items=[dict(row, href=asked(offset + i)) for i, row in enumerate(rows)],
                           count=len(items), offset=offset, page=page, pages=pages, start=asked(offset),
                           **shown)


def asked_at():
    """{"from": the place in its review of the question a form answered}, for the redirect that shows
    the question now standing there."""
    return {"from": max(request.form.get("from", 0, type=int), 0)}


def refused(key, status=400, **values):
    """The page that tells why a request was refused, from the string `key`."""
    return render_template("not_found.html", message=texts()[key].format(**values)), status


def place():
    """The work list an album's page was opened from, as the request carries it on: {"list": name,
    "at": the album's position in it}, and for a search of the library {"search": its address's
    query}; {} for none. The album's page keeps it in its links and forms."""
    try:
        values = request.values
    except RequestEntityTooLarge:   # the 413 page: its form is the one too large to read
        return {}
    name = values.get("list")
    if name not in WORK_LISTS:
        return {}
    out = {"list": name, "at": max(values.get("at", 0, type=int), 0)}
    return {**out, "search": values.get("search", "")} if name == "search" else out


def submit(ctx, command, options, apply, album=None):
    """Queue the pass for watch and redirect to its page, or to the page of `album` (a folder
    relative to the root) that follows it; 403 without a queue or for an unknown command."""
    if ctx.requests is None or command not in OPTIONS:
        abort(403)
    request_id = ctx.requests.submit(command, options, apply).id
    if album is not None:
        return redirect(url_for("album_page", folder=album, request=request_id, **place()))
    return redirect(url_for("request_page", request_id=request_id, **from_review(request.form)))


def from_review(values):
    """What a pass asked from a review's own page carries on, for its run to lead back there."""
    return {"review": 1} if values.get("review") else {}
