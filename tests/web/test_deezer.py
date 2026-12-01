"""A Deezer download asked from the dashboard (web/deezer.py, the deezer pass of web/passes.py)."""
# pylint: disable=redefined-outer-name  # pytest fixtures
import re

import pytest

from music_librarian import deezer, enrich, importer, organize, watch
from music_librarian.core.log import Log
from music_librarian.web import app as web
from music_librarian.deezer import kept
from music_librarian.deezer.api import ArlRefused
from music_librarian.deezer.client import DeezerError
from music_librarian.web import deezer as web_deezer
from music_librarian.web.passes import Requests, passes

EN, FR = {"Accept-Language": "en"}, {"Accept-Language": "fr"}
SETTINGS = {"DEEZER_ARL": "dummy-arl-value", "DEEZER_PRE_KEY": "AAAAAAAAAAAAAAAA",
            "DEEZER_IV": "0001020304050607"}


@pytest.fixture
def configured(monkeypatch):
    for name, value in SETTINGS.items():
        monkeypatch.setenv(name, value)


@pytest.fixture
def ctx(tmp_path):
    (tmp_path / "Inbox").mkdir()
    return web.Context(tmp_path / "Music", tmp_path / "Inbox", tmp_path / "state", True,
                       requests=Requests({}, watch.safe))


def dashboard(ctx, headers=None):
    app = web.create_app(ctx)
    client = app.test_client()
    page = client.get("/", headers=headers or EN).get_data(as_text=True)
    return client, page, re.search(r'name="csrf" value="([^"]+)"', page)[1]


@pytest.mark.usefixtures("configured")
def test_a_button_beside_the_upload_opens_the_form(ctx):
    _client, page, _token = dashboard(ctx)
    assert "Add from Deezer" in page and 'action="/deezer"' in page
    actions = page[page.index('<div class="section-actions">'):]
    assert actions.index("data-upload-open") < actions.index("data-opens-dialog>") \
        < actions.index('class="pass-dialog deezer-dialog"') < actions.index("data-shows-dialog")
    assert 'class="pass-dialog deezer-dialog"' in page and 'name="item"' in page
    _client, page, _token = dashboard(ctx, FR)
    assert "Ajouter depuis Deezer" in page


def test_nothing_shown_without_configuration(ctx):
    client, page, token = dashboard(ctx)
    assert 'action="/deezer"' not in page
    assert client.post("/deezer", data={"csrf": token, "item": "302127"}).status_code == 403
    assert not ctx.requests.pending()


@pytest.mark.usefixtures("configured")
def test_no_license_token_is_needed(ctx):
    client, page, token = dashboard(ctx)
    assert "data-opens-dialog disabled" not in page and 'name="item"' in page
    assert client.post("/deezer", data={"csrf": token, "item": "302127"}).status_code == 302


@pytest.mark.usefixtures("configured")
def test_a_short_link_is_queued_for_the_pass_to_follow(ctx):
    client, _page, token = dashboard(ctx)
    assert client.post("/deezer", data={"csrf": token, "item": "link.deezer.com/s/abc"}).status_code == 302
    assert ctx.requests.pending()[0].options == {"kind": "album", "ids": ["https://link.deezer.com/s/abc"]}


@pytest.mark.usefixtures("configured")
def test_a_share_fills_the_form_and_queues_nothing(ctx):
    client = web.create_app(ctx).test_client()
    shared = {"text": "Listen to Mix on Deezer: https://link.deezer.com/s/357jT7HQ", "title": "Mix"}
    page = client.get("/deezer/share", query_string=shared, headers=EN).get_data(as_text=True)
    assert 'value="https://link.deezer.com/s/357jT7HQ"' in page and 'action="/deezer"' in page
    assert not ctx.requests.pending()
    token = re.search(r'name="csrf" value="([^"]+)"', page)[1]
    item = re.search(r'name="item"[^>]*value="([^"]+)"', page)[1]
    assert client.post("/deezer", data={"csrf": token, "item": item}).status_code == 302
    page = client.get("/deezer/share", query_string={"url": "https://www.deezer.com/fr/album/302127?utm=x"},
                      headers=EN).get_data(as_text=True)
    assert 'value="https://www.deezer.com/fr/album/302127?utm=x"' in page


def test_a_share_tells_when_the_download_is_off(ctx):
    client = web.create_app(ctx).test_client()
    page = client.get("/deezer/share", query_string={"url": "https://link.deezer.com/s/abc"}, headers=EN)
    assert page.status_code == 200 and "The Deezer download is off." in page.get_data(as_text=True)
    assert 'action="/deezer"' not in page.get_data(as_text=True)


@pytest.mark.usefixtures("configured")
def test_refused_without_token(ctx):
    client, _page, _token = dashboard(ctx)
    assert client.post("/deezer", data={"item": "302127"}).status_code == 403
    assert not ctx.requests.pending()


@pytest.mark.usefixtures("configured")
def test_a_download_is_queued_with_its_options(ctx):
    client, _page, token = dashboard(ctx)
    answer = client.post("/deezer", data={"csrf": token, "item": "https://www.deezer.com/fr/playlist/9?x=1"})
    assert answer.status_code == 302
    (asked,) = ctx.requests.pending()
    assert (asked.command, asked.apply, asked.options) == (
        "deezer", True, {"kind": "playlist", "ids": ["9"]})
    assert answer.location.endswith(f"/requests/{asked.id}")
    client.post("/deezer", data={"csrf": token, "item": "302127"})
    assert ctx.requests.pending()[1].options == {"kind": "album", "ids": ["302127"]}


@pytest.mark.usefixtures("configured")
def test_not_an_album_or_a_playlist(ctx):
    client, _page, token = dashboard(ctx)
    answer = client.post("/deezer", data={"csrf": token, "item": "https://example.com/x"}, headers=EN)
    assert answer.status_code == 400
    assert "Not a Deezer album or playlist: https://example.com/x" in answer.get_data(as_text=True)
    assert not ctx.requests.pending()


@pytest.mark.usefixtures("configured")
def test_a_queued_download_writes_no_secret(tmp_path, monkeypatch, capsys):
    inbox, root, state = tmp_path / "Inbox", tmp_path / "Music", tmp_path / "state"
    inbox.mkdir()
    root.mkdir()
    seen = []

    def fake_run(opts, log):
        seen.append(opts)
        log(f"[APPLY] inbox: {opts.inbox}")
        log(repr(opts))
        log("\n--- Deezer summary ---\n              albums: 1")
        return 0
    monkeypatch.setattr(deezer, "run", fake_run)
    import_opts = importer.Options(inbox=inbox, root=root, state_dir=state)
    runners = passes(import_opts, organize.Options(root=root, state_dir=state),
                     enrich.Options(root=root, state_dir=state), Log())
    requests = Requests(runners, watch.safe)
    requests.submit("deezer", {"kind": "album", "ids": ["302127"]}, True)
    requests.tick(Log())
    printed = capsys.readouterr().out
    assert seen[0].inbox == inbox.resolve() and seen[0].apply
    assert "DRY" not in printed and "inbox:" in printed
    written = [p for p in state.rglob("*") if p.is_file()]
    assert written
    for secret in ("dummy-arl-value",):
        assert secret not in printed
        for path in written:
            assert secret.encode() not in path.read_bytes(), path


ORIGIN = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
KEY = "dummy-extension-key"


@pytest.fixture
def extension(ctx, configured):  # pylint: disable=unused-argument
    ctx.state_dir.mkdir(parents=True, exist_ok=True)
    (ctx.state_dir / kept.KEY).write_text(KEY)


def ext(client, method, path, key=KEY, origin=ORIGIN, headers=None, **kwargs):
    headers = {"Origin": origin, **({"Authorization": f"Bearer {key}"} if key else {}), **(headers or {})}
    return client.open(path, method=method, headers=headers, **kwargs)


@pytest.mark.usefixtures("configured")
def test_the_extension_routes_are_off_without_a_key(ctx):
    client = web.create_app(ctx).test_client()
    assert ext(client, "GET", "/deezer/ext/health").status_code == 404
    assert ext(client, "POST", "/deezer/ext/request", json={"kind": "album", "id": "1"}).status_code == 404


@pytest.mark.usefixtures("extension")
def test_the_extension_needs_its_origin_and_its_key(ctx):
    client = web.create_app(ctx).test_client()
    refused = ext(client, "GET", "/deezer/ext/health", origin="https://evil.example")
    assert refused.status_code == 403 and "refused origin https://evil.example" in refused.json["error"]
    assert ext(client, "GET", "/deezer/ext/health", key=None).status_code == 401
    assert ext(client, "GET", "/deezer/ext/health", key="wrong").status_code == 401
    answer = ext(client, "GET", "/deezer/ext/health")
    assert answer.status_code == 200 and answer.json == {"status": "ok", "enabled": True, "apply": True}
    assert answer.headers["Access-Control-Allow-Origin"] == ORIGIN
    assert ext(client, "GET", "/deezer/ext/health", headers={"Host": "evil.example.com"}).status_code == 403


@pytest.mark.usefixtures("extension")
def test_a_preflight_is_answered_for_the_origin_only(ctx):
    client = web.create_app(ctx).test_client()
    answer = ext(client, "OPTIONS", "/deezer/ext/request", key=None)
    assert answer.status_code == 204
    assert answer.headers["Access-Control-Allow-Origin"] == ORIGIN
    assert "Authorization" in answer.headers["Access-Control-Allow-Headers"]
    elsewhere = ext(client, "OPTIONS", "/deezer/ext/request", key=None, origin="https://evil.example")
    assert elsewhere.status_code == 403


@pytest.mark.usefixtures("extension")
def test_the_extension_queues_a_download_and_follows_it(ctx):
    client = web.create_app(ctx).test_client()
    answer = ext(client, "POST", "/deezer/ext/request",
                 json={"id": "https://www.deezer.com/fr/playlist/908622995"})
    assert answer.status_code == 201
    (asked,) = ctx.requests.pending()
    assert answer.json == {"id": asked.id}
    assert asked.options == {"kind": "playlist", "ids": ["908622995"]} and asked.apply
    state = ext(client, "GET", f"/deezer/ext/request/{asked.id}")
    assert state.json == {"state": "queued", "code": None, "done": 0, "total": 0, "step": ""}
    assert ext(client, "GET", "/deezer/ext/request/999").status_code == 404
    answer = ext(client, "POST", "/deezer/ext/request", json={"id": "https://www.deezer.com/fr/album/302127"})
    assert answer.status_code == 201 and ctx.requests.pending()[1].options["kind"] == "album"


@pytest.mark.usefixtures("extension")
def test_the_extension_is_refused_what_the_dashboard_is(ctx):
    client = web.create_app(ctx).test_client()
    refused = ext(client, "POST", "/deezer/ext/request", json={"id": "x"})
    assert refused.status_code == 400 and "expected an album id" in refused.json["error"]
    refused = ext(client, "POST", "/deezer/ext/request", json={"id": "https://deezer.page.link/abc"})
    assert refused.status_code == 400 and "expected an album id" in refused.json["error"]
    assert ext(client, "POST", "/deezer/ext/request", json=["302127"]).status_code == 400
    assert not ctx.requests.pending()


def test_tracks_done():
    lines = ["[APPLY] inbox: /x", "ALBUM    A - B (3 tracks)", "DOWNLOAD One as FLAC", "SKIPPED  Two: no",
             "PLAYLIST Mix (1 track)", "WARNING  cover"]
    assert web_deezer.tracks_done(lines) == (2, 4)


ARL = "a1" * 96   # dummy, the shape of an arl


@pytest.mark.usefixtures("configured")
def test_the_arl_page(ctx):
    client, page, _token = dashboard(ctx)
    assert 'href="/deezer/settings"' in page
    shown = client.get("/deezer/settings", headers=EN).get_data(as_text=True)
    assert "The download goes with DEEZER_ARL." in shown and "dummy-arl-value" not in shown
    assert 'type="password" name="arl"' in shown


def test_no_arl_page_without_the_keys(ctx):
    assert web.create_app(ctx).test_client().get("/deezer/settings").status_code == 404


@pytest.mark.usefixtures("configured")
def test_an_arl_checked_then_kept(ctx, monkeypatch):
    asked = []

    def user_license_token(client):
        asked.append(client)
        return "dummy-fresh-token"
    monkeypatch.setattr(web_deezer, "user_license_token", user_license_token)
    client, _page, token = dashboard(ctx)
    answer = client.post("/deezer/settings/arl", data={"csrf": token, "arl": f"  {ARL}  "}, headers=EN)
    assert answer.status_code == 200
    shown = answer.get_data(as_text=True)
    assert "Deezer accepts this arl" in shown and "set here, in place of DEEZER_ARL" in shown
    assert ARL not in shown
    assert kept.arl(ctx.state_dir) == ARL and kept.token(ctx.state_dir, ARL) == "dummy-fresh-token"
    assert (ctx.state_dir / kept.ARL).stat().st_mode & 0o777 == 0o600


@pytest.mark.usefixtures("configured")
@pytest.mark.parametrize("value, error, status, message", [
    ("not an arl", None, 400, "This is not an arl"),
    (ARL, ArlRefused("refused"), 400, "Deezer refused this arl"),
    (ARL, DeezerError("down"), 502, "Deezer could not be reached"),
])
def test_an_arl_refused_is_not_kept(ctx, monkeypatch, value, error, status, message):
    def user_license_token(_client):
        raise error
    monkeypatch.setattr(web_deezer, "user_license_token", user_license_token)
    client, _page, token = dashboard(ctx)
    answer = client.post("/deezer/settings/arl", data={"csrf": token, "arl": value}, headers=EN)
    assert answer.status_code == status and message in answer.get_data(as_text=True)
    assert kept.arl(ctx.state_dir) == ""
    assert client.post("/deezer/settings/arl", data={"arl": ARL}).status_code == 403   # the page's token


@pytest.mark.usefixtures("configured")
def test_a_refused_arl_shows_on_the_overview(ctx, cta):
    client, page, _token = dashboard(ctx)
    assert "Deezer arl refused" not in page
    kept.mark_refused(ctx.state_dir, "dummy-arl-value")
    tiles = client.get("/tiles", headers=EN).get_data(as_text=True)
    assert "Deezer arl refused" in tiles and cta(tiles, "deezer_arl") == (None, "/deezer/settings")
    assert "Deezer refused this arl on" in client.get("/deezer/settings", headers=EN).get_data(as_text=True)
    kept.save_arl(ctx.state_dir, ARL)
    assert "Deezer arl refused" not in client.get("/tiles", headers=EN).get_data(as_text=True)


@pytest.mark.usefixtures("configured")
def test_a_key_for_the_extension_is_made_on_the_settings(ctx):
    client, _page, token = dashboard(ctx)
    page = client.get("/deezer/settings", headers=EN).get_data(as_text=True)
    assert "Make a key" in page and "readonly" not in page
    assert ext(client, "GET", "/deezer/ext/health").status_code == 404      # no key yet
    made = client.post("/deezer/settings/key", data={"csrf": token}, headers=EN).get_data(as_text=True)
    key = kept.extension_key(ctx.state_dir)
    assert len(key) == 64 and f'value="{key}"' in made and "Make a new key" in made
    assert (ctx.state_dir / kept.KEY).stat().st_mode & 0o777 == 0o600
    assert ext(client, "GET", "/deezer/ext/health", key=key).status_code == 200
    other = ext(client, "GET", "/deezer/ext/health", key=key, origin="chrome-extension://other")
    assert other.status_code == 200
    assert ext(client, "GET", "/deezer/ext/health", key=key, origin="chrome-extension://").status_code == 403
    client.post("/deezer/settings/key", data={"csrf": token})
    assert ext(client, "GET", "/deezer/ext/health", key=key).status_code == 401    # the old key stops



@pytest.mark.usefixtures("configured")
def test_a_malformed_key_does_not_break_the_overview(ctx, monkeypatch):
    monkeypatch.setenv("DEEZER_IV", "short")
    client, _page, _token = dashboard(ctx)
    kept.mark_refused(ctx.state_dir, "dummy-arl-value")
    assert client.get("/tiles", headers=EN).status_code == 200
    assert client.get("/deezer/settings", headers=EN).status_code == 200


@pytest.mark.usefixtures("configured")
def test_the_environment_tells_the_deezer_state(ctx):
    client, page, _token = dashboard(ctx)
    environment = page[page.index('class="environment"'):]
    assert "arl from DEEZER_ARL" in environment and "no extension key" in environment
    assert 'href="/deezer/settings"' in environment
    inbox = page[page.index('<div class="section-actions">'):page.index('class="environment"')]
    assert "/deezer/settings" not in inbox
    kept.new_extension_key(ctx.state_dir)
    kept.mark_refused(ctx.state_dir, "dummy-arl-value")
    page = client.get("/", headers=EN).get_data(as_text=True)
    assert "refused by Deezer" in page and "extension key made" in page


def test_a_missing_arl_asks_for_one(ctx, monkeypatch, cta):
    monkeypatch.setenv("DEEZER_PRE_KEY", "AAAAAAAAAAAAAAAA")
    monkeypatch.setenv("DEEZER_IV", "0001020304050607")
    monkeypatch.delenv("DEEZER_ARL", raising=False)
    client, page, _token = dashboard(ctx)
    assert "data-opens-dialog disabled" in page and "no arl" in page
    tiles = client.get("/tiles", headers=EN).get_data(as_text=True)
    assert "Deezer arl to set" in tiles and cta(tiles, "deezer_arl") == (None, "/deezer/settings")


def test_the_environment_without_deezer(ctx):
    page = dashboard(ctx)[1]
    assert "<dt>Deezer</dt><dd>off</dd>" in page
