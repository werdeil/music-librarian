"""A Deezer download asked from the overview's Inbox or from the Chrome extension: queued for watch as
any pass, applied at once as an upload is, refused while the download is off (deezer/config.py).

The extension's routes (/deezer/ext/…) answer only a request bearing the key made on the Deezer settings
page from a chrome-extension:// origin, and 404 before a key is made. They only queue a download and tell how
far it has got: the extension polls GET /deezer/ext/request/<id>.
"""
import hmac
import re

from flask import abort, jsonify, render_template, request

from music_librarian import deezer
from music_librarian.core import runs
from music_librarian.deezer import config, kept
from music_librarian.deezer.api import ArlRefused, user_license_token
from music_librarian.deezer.client import Client, DeezerError
from music_librarian.web.common import refused, submit, when
from music_librarian.web.history import progress
from music_librarian.web.passes import CANCELLED, DONE

EXTENSION_ORIGIN = "chrome-extension://"
TOTAL = re.compile(r"^(?:ALBUM|PLAYLIST) .* \((\d+) tracks?\)$")
TRACK_DONE = ("DOWNLOAD ", "SKIPPED  ")
ARL_SHAPE = re.compile(r"^[0-9A-Za-z]{100,400}$")
SHARED_LINK = re.compile(r"(?:https?://)?(?:link\.deezer\.com/s/[A-Za-z0-9]+|(?:www\.)?deezer\.com/\S+)",
                         re.IGNORECASE)


def register(app, ctx):
    """Add the route of the overview's Deezer form."""

    def arl_page(status=200, **shown):
        if ctx.requests is None or not config.keys_set():
            abort(404)
        current = config.arl(state_dir=ctx.state_dir)
        source = "kept" if kept.arl(ctx.state_dir) else "env" if current else None
        refused_at = kept.refused(ctx.state_dir, current) if current else None
        return render_template("deezer_settings.html", source=source,
                               refused=when(refused_at) if refused_at else None,
                               key=kept.extension_key(ctx.state_dir), **shown), status

    @app.get("/deezer/settings")
    def deezer_settings_page():
        return arl_page()

    @app.post("/deezer/settings/key")
    def deezer_key_create():
        """Make a key for the Chrome extension, replacing the one before."""
        if ctx.requests is None or not config.keys_set():
            abort(404)
        kept.new_extension_key(ctx.state_dir)
        return arl_page(key_made=True)

    @app.post("/deezer/settings/arl")
    def deezer_arl_save():
        """Check the arl sent with Deezer, then keep it in place of DEEZER_ARL, with its license token."""
        value = request.form.get("arl", "").strip()
        if not ARL_SHAPE.match(value):
            return arl_page(400, error="deezer_arl_malformed")
        try:
            token = user_license_token(Client(value))
        except ArlRefused:
            return arl_page(400, error="deezer_arl_rejected")
        except DeezerError:
            return arl_page(502, error="deezer_arl_unreachable")
        try:
            kept.save_arl(ctx.state_dir, value)
            kept.save_token(ctx.state_dir, value, token)
        except OSError:
            return arl_page(500, error="deezer_arl_not_kept")
        return arl_page(saved=True)

    @app.get("/deezer/share")
    def deezer_share():
        """The page Android's share sheet opens: the form filled with the Deezer link shared, which
        downloads only once sent, as a GET may come from any site."""
        shared = " ".join(request.args.get(name, "") for name in ("url", "text", "title"))
        found = SHARED_LINK.search(shared)
        ready = ctx.requests is not None and config.enabled(state_dir=ctx.state_dir)
        return render_template("deezer_share.html", ready=ready,
                               item=found[0] if found else shared.strip())

    @app.post("/deezer")
    def deezer_download():
        if ctx.requests is None or not config.enabled(state_dir=ctx.state_dir):
            abort(403)
        value = request.form.get("item", "")
        kind = deezer.kind_of(value) or "album"
        try:
            item = deezer.item_id(kind, value)
        except ValueError:
            return refused("deezer_refused", value=value)
        return submit(ctx, "deezer", {"kind": kind, "ids": [item]}, True)


def tracks_done(lines):
    """(tracks gone through, tracks to go through) of a deezer pass's output so far."""
    total = sum(int(m[1]) for m in (TOTAL.match(line) for line in lines) if m)
    return sum(1 for line in lines if line.startswith(TRACK_DONE)), total


def register_extension(app, ctx):
    """Add the routes of the Chrome extension."""

    def cors(response, origin):
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers["Access-Control-Max-Age"] = "600"
        response.headers["Vary"] = "Origin"
        return response

    def guarded(answer):
        """`answer()`'s response, once a key is made, from an extension's origin and, but for a
        preflight, with the key."""
        key = kept.extension_key(ctx.state_dir)
        if not key:
            abort(404)
        origin = request.headers.get("Origin", "").rstrip("/")
        if not origin.startswith(EXTENSION_ORIGIN) or len(origin) == len(EXTENSION_ORIGIN):
            return jsonify(error=f"refused origin {origin or '(none)'}: only a Chrome extension may ask"), 403
        if request.method == "OPTIONS":
            return cors(app.response_class(status=204), origin)
        sent = request.headers.get("Authorization", "")
        if not hmac.compare_digest(sent.encode(), f"Bearer {key}".encode()):
            return cors(jsonify(error="wrong key"), origin), 401
        response, status = answer()
        return cors(response, origin), status

    @app.route("/deezer/ext/health", methods=["GET", "OPTIONS"])
    def deezer_ext_health():
        return guarded(lambda: (jsonify(status="ok", enabled=config.enabled(state_dir=ctx.state_dir),
                                       apply=True), 200))

    @app.route("/deezer/ext/request", methods=["POST", "OPTIONS"])
    def deezer_ext_request():
        return guarded(_queue)

    @app.route("/deezer/ext/request/<int:request_id>", methods=["GET", "OPTIONS"])
    def deezer_ext_request_state(request_id):
        return guarded(lambda: _state(request_id))

    def _queue():
        if ctx.requests is None or not config.enabled(state_dir=ctx.state_dir):
            reason = ("the dashboard queues no pass" if ctx.requests is None
                      else "the Deezer download is off: no arl, or DEEZER_PRE_KEY and DEEZER_IV not set")
            return jsonify(error=f"the dashboard cannot download: {reason}"), 403
        body = request.get_json(silent=True)
        value = str(body.get("id", "")) if isinstance(body, dict) else ""
        kind = deezer.kind_of(value) or "album"
        try:
            item = deezer.item_id(kind, value)
        except ValueError:
            return jsonify(error="expected an album id, or the deezer.com address of an album or a "
                                 "playlist"), 400
        asked = ctx.requests.submit("deezer", {"kind": kind, "ids": [item]}, True)
        return jsonify(id=asked.id), 201

    def _state(request_id):
        asked = ctx.requests.get(request_id) if ctx.requests else None
        if asked is None or asked.command != "deezer":
            return jsonify(error="no such request"), 404
        run = runs.get(ctx.state_dir, asked.run_id) if asked.run_id is not None else None
        lines = runs.read_log(ctx.state_dir, run["id"])[0] if run else []
        done, total = tracks_done(lines)
        answer = dict(state=asked.state, code=asked.code, done=done, total=total,
                      step=(progress(ctx.state_dir, run) or {}).get("step", ""))
        if asked.state in (DONE, CANCELLED) and run:
            answer["summary"] = run["summary"]
        return jsonify(answer), 200
