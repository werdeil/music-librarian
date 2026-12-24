"""The dashboard (web/): its pages, read from a state folder of synthetic runs."""
# pylint: disable=redefined-outer-name  # pytest fixtures
from functools import partial
import gzip
import html
import os
import re
import socket
import sqlite3
import threading
from datetime import datetime, time
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import render_template_string, template_rendered

from music_librarian import scan, watch
from music_librarian.core import runs
from music_librarian.core.log import Log
from music_librarian.integrations import lyrion
from music_librarian.web import app as web
from music_librarian.web import history, library
from music_librarian.web.i18n import TRANSLATIONS
from music_librarian.web.passes import Requests

EN, FR = {"Accept-Language": "en"}, {"Accept-Language": "fr-FR,fr;q=0.9"}
JPEG = b"\xff\xd8\xff\xe0" + b"cover" * 10 + b"\xff\xd9"


@pytest.fixture
def ctx(tmp_path):
    inbox = tmp_path / "Inbox"
    inbox.mkdir()
    return web.Context(root=tmp_path / "Music", inbox=inbox, state_dir=tmp_path / "state",
                       organize_at=time(2, 0), enrich_at=(6, time(3, 0)))


@pytest.fixture
def client(ctx):
    return web.create_app(ctx).test_client()


def record(ctx, command, code=0, lines=("MOVE     a\n         → b",), summary=(("to move", 1),),
           apply=True):
    log = Log()

    def fn():
        for line in lines:
            log(line)
        log("\n--- Summary ---")
        for key, value in summary:
            log(f"{key:>20}: {value}")
        return code

    runs.recorded(fn, log, ctx.state_dir, command, apply)
    return runs.recent(ctx.state_dir, 1)[0]["id"]


def unfinished(ctx, command, pid, host=None):
    db = runs.connect(ctx.state_dir)
    with db:
        run_id = db.execute("INSERT INTO runs (command, origin, apply, started, host, pid) "
                            "VALUES (?, 'watch', 1, ?, ?, ?)",
                            (command, datetime.now().timestamp() - 90, host or socket.gethostname(),
                             pid)).lastrowid
    db.close()
    runs.log_path(ctx.state_dir, run_id).parent.mkdir(parents=True, exist_ok=True)
    runs.log_path(ctx.state_dir, run_id).write_text("ENRICH   (lyrics)\nNONE     A/B/01", encoding="utf-8")
    return run_id


def dead_pid():
    pid = 2 ** 22 - 1
    while True:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return pid
        except PermissionError:
            pass
        pid -= 1


def test_translations_have_the_same_keys():
    assert TRANSLATIONS["fr"].keys() == TRANSLATIONS["en"].keys()
    assert len(TRANSLATIONS["fr"]["days"]) == len(TRANSLATIONS["en"]["days"]) == 7


def test_home_without_history(client):
    page = client.get("/", headers=EN).get_data(as_text=True)
    assert "Never" in page
    assert '<details class="activity">' in page and 'title="History"' in page
    assert "No pass running" in page and 'class="button activity-history" href="/runs"' in page
    assert "spinner" not in page.split("</details>")[0]
    assert "Every day at 02:00" in page and "Every Sunday at 03:00" in page
    assert "Read-only" not in page and "Every Sunday at 04:00" not in page


def test_home_schedules_the_weekly_physical(client, ctx):
    ctx.physical_at = (6, time(4, 0))
    page = client.get("/", headers=EN).get_data(as_text=True)
    assert "Every Sunday at 04:00" in page



def test_home_in_french(client, ctx):
    record(ctx, "organize")
    page = client.get("/", headers=FR).get_data(as_text=True)
    assert '<html lang="fr">' in page
    assert "Tous les jours à 02:00" in page and "Chaque dimanche à 03:00" in page
    assert "Opérations</h2>" in page and "Bibliothèque</h2>" in page


def test_home_shows_latest_runs_problems_and_inbox(client, ctx):
    first = record(ctx, "organize", code=2)
    last = record(ctx, "organize")
    (ctx.inbox / "New Album").mkdir()
    (ctx.inbox / "_failed" / "Broken").mkdir(parents=True)
    page = client.get("/", headers=EN).get_data(as_text=True).split("<main>")[1]
    assert f"/runs/{last}" in page and f"/runs/{first}" not in page        # the latest of each command
    row = page[page.index(f"/runs/{last}") - 200:page.index(f"/runs/{last}")]
    assert '<tr class="row-link">' in row
    assert 'Unchecked runs with problems over the last 7 days: 1 · <a href="/runs?problems=1">see</a>' in page
    assert "New Album" not in page and "Operations</h2>" in page
    assert 'data-check="failed" href="/inbox/failed">' in page
    assert "<b>1</b> failed import in the Inbox" in page


def test_library_section_never_scanned(client, ctx, cta):
    for name in ("One", "Two"):
        (ctx.inbox / "_failed" / name).mkdir(parents=True)
    page = client.get("/tiles", headers=EN).get_data(as_text=True)
    assert "Library</h2>" in page and "The library has not been read yet" in page
    assert cta(page, "failed") == (2, "/inbox/failed") and "<b>2</b> failed imports in the Inbox" in page
    assert '<article class="stat' not in page and cta(page, "scan") is None
    assert "Read it from the container to see it here." in page


def test_library_section_never_scanned_offers_the_scan_pass(ctx, cta):
    ctx.requests = Requests({}, watch.safe)
    page = web.create_app(ctx).test_client().get("/", headers=EN).get_data(as_text=True)
    assert cta(page, "scan") == (None, None) and "Read it from the container" not in page
    assert re.search(r'<button class="cta-btn" data-check="scan" type="button" data-runs-pass="scan">\s*'
                     r'<span class="what">Read the library</span>', page)
    assert 'name="command" value="scan"' in page                       # the pass card it opens


def test_header_searches_the_library_and_follows_the_overview(client):
    page = client.get("/", headers=EN).get_data(as_text=True)
    nav = page[page.index("<nav>"):page.index("</nav>")]
    assert [nav.index(name) for name in ("Overview", "Reviews", "Library", "History")] == sorted(
        nav.index(name) for name in ("Overview", "Reviews", "Library", "History"))
    assert '<form class="top-search search-pill" method="get" action="/library"' in page
    library = client.get("/library?q=daft", headers=EN).get_data(as_text=True)
    assert '<form class="top-search' not in library
    assert '<div class="search-pill" data-header-search>' in library
    assert 'data-search-slot aria-hidden="true">' in library and 'value="daft" placeholder' in library
    assert 'name="q" form="library-search" value="daft"' in library and 'id="library-search"' in library


def test_missing_inbox(client, ctx):
    ctx.inbox.rmdir()
    assert "Inbox not found" in client.get("/", headers=EN).get_data(as_text=True)


def test_history_in_pages_of_fifty(client, ctx):
    for _ in range(history.HISTORY_PAGE + 5):
        record(ctx, "scan", code=2)
    page = client.get("/runs?problems=1", headers=EN).get_data(as_text=True)
    assert page.count('<td>Library read</td>') == history.HISTORY_PAGE
    assert 'href="/runs?page=2&amp;problems=1"' in page
    pager = page[page.index('<form class="actions pager"'):]
    pager = pager[:pager.index("</form>")]
    assert '<input type="hidden" name="problems" value="1">' in pager and 'name="command"' not in pager
    assert 'name="page"\n        value="1" min="1" max="2"' in pager and "/ 2</span>" in pager
    page = client.get("/runs?problems=1&page=2", headers=EN).get_data(as_text=True)
    assert page.count('<td>Library read</td>') == 5 and "Previous" in page
    assert '<h1 class="visually-hidden">History</h1>' in page


def test_environment_at_the_bottom_of_the_overview(client, ctx, monkeypatch):
    monkeypatch.setenv("LYRICS_PROVIDERS", "netease,nowhere")
    page = client.get("/", headers=EN).get_data(as_text=True)
    env = page[page.index("<summary>Environment</summary>"):page.index("<footer>")]
    assert str(ctx.root) in env and str(ctx.inbox) in env and str(ctx.state_dir) in env
    assert "<dt>Mode</dt>" not in env and "<dt>Lyrion</dt><dd>none</dd>" in env
    assert "<dd>netease</dd>" in env and "<dd>no list yet</dd>" in env
    assert str(ctx.state_dir) not in client.get("/runs", headers=EN).get_data(as_text=True)


def test_environment_names_lyrion_without_its_login(tmp_path, lyrion_db):
    inbox = tmp_path / "Inbox"
    inbox.mkdir()
    db = lyrion.Lyrion(lyrion_db, "/music", tmp_path / "Music", tmp_path / "backups",
                       scan=lyrion.Scan("http://me:secret@lms.local:9000/"), rescans=True)
    ctx = web.Context(root=tmp_path / "Music", inbox=inbox, state_dir=tmp_path / "state", lyrion=db)
    page = web.create_app(ctx).test_client().get("/", headers=EN).get_data(as_text=True)
    env = page[page.index("<summary>Environment</summary>"):]
    shown = re.findall(r'<code class="path">([^<]*)</code>', env)
    assert shown[-2:] == [str(lyrion_db), "http://lms.local:9000"] and "scan after each pass" in env
    assert "secret" not in page


def test_header_shows_the_lyrion_scan_followed_without_asking_lyrion(tmp_path, lyrion_db):
    inbox = tmp_path / "Inbox"
    inbox.mkdir()
    scan = lyrion.Scan("http://127.0.0.1:9")                 # nothing answers there
    db = lyrion.Lyrion(lyrion_db, "/music", tmp_path / "Music", tmp_path / "backups", scan=scan)
    ctx = web.Context(root=tmp_path / "Music", inbox=inbox, state_dir=tmp_path / "state", lyrion=db)
    client = web.create_app(ctx).test_client()
    assert "Lyrion&#39;s scan" not in client.get("/activity", headers=EN).get_data(as_text=True)
    scan.shown = dict(step="New files", done=42, total=100, since=datetime.now().timestamp() - 90, ours=True)
    header = client.get("/activity", headers=EN).get_data(as_text=True)
    assert '<details class="activity busy">' in header and '<span class="num">1</span>' in header
    assert 'title="Lyrion&#39;s scan running"' in header and 'href="/lyrion"' in header
    assert "New files · 42\u00a0% · 1 min 30 s" in header and "Asked for by music-librarian" in header
    scan.shown = dict(step=None, done=None, total=None, since=datetime.now().timestamp(), ours=False)
    header = client.get("/activity", headers=FR).get_data(as_text=True)
    assert "Démarrage · 0 s" in header and "Une passe attend sa fin" in header


def test_history_filters(client, ctx):
    ok = record(ctx, "organize")
    issues = record(ctx, "enrich", code=2)
    page = client.get("/runs?command=enrich", headers=EN).get_data(as_text=True)
    assert f"/runs/{issues}?command=enrich\"" in page and f"/runs/{ok}?" not in page
    page = client.get("/runs?problems=1", headers=EN).get_data(as_text=True)
    assert f"/runs/{issues}?problems=1\"" in page and f"/runs/{ok}?" not in page and "To check" in page
    assert 'name="problems" value="1" data-autosubmit checked' in page
    page = client.get("/runs?command=enrich", headers=EN).get_data(as_text=True)
    assert 'name="command" value="enrich"' in page and "data-autosubmit>" in page
    page = client.get("/runs?command=scan&problems=1", headers=EN).get_data(as_text=True)
    assert "No run matches" in page
    record(ctx, "organize")
    page = client.get("/runs", headers=EN).get_data(as_text=True)
    assert 'All <span class="muted">(3)</span>' in page
    assert 'Reorganization <span class="muted">(2)</span>' in page
    page = client.get("/runs?problems=1", headers=EN).get_data(as_text=True)          # counts follow it
    assert 'All <span class="muted">(1)</span>' in page
    assert 'Reorganization <span class="muted">(0)</span>' in page


def test_run_page(client, ctx):
    run_id = record(ctx, "organize", lines=("[APPLY] root: /music", "ERROR    broken.m4a",
                                            "CONFLICT /music/x\n         → /music/y", "MOVE     z"),
                    summary=(("scanned", 3), ("journal", "/state/journal/1.jsonl")))
    page = client.get(f"/runs/{run_id}", headers=EN).get_data(as_text=True)
    assert '<span class="line error">ERROR    broken.m4a</span>' in page
    assert '<span class="line error">         → /music/y</span>' in page
    assert '<span class="line">MOVE     z</span>' in page
    assert '<span class="line section">--- Summary ---</span>' in page
    assert "<dt>journal</dt><dd>/state/journal/1.jsonl</dd>" in page
    assert "data-live" not in page


STATIC = Path(web.__file__).parent / "static"
BACK = ('<svg class="icon" aria-hidden="true" focusable="false">'
        f'<use href="/static/icons.svg?v={web.static_stamp(STATIC, "icons.svg")}#back"></use></svg>')


TITLES = {"scan": "Library read", "split": "Credit split"}


@pytest.mark.parametrize("command, back", [
    ("scan", f'<a class="button" href="/runs">{BACK}Back to the history</a>'),
    ("split", f'<a class="button" href="/reviews">{BACK}Back to the reviews</a>')])
def test_ended_run_leads_with_the_way_back_then_its_outcome(client, ctx, command, back):
    run_id = record(ctx, command, code=2, apply=False)
    page = client.get(f"/runs/{run_id}", headers=EN).get_data(as_text=True)
    assert back in page and "Ended with problems</h2>" in page
    title = page.index(f"<h2 class=\"title\">{TITLES[command]}")
    assert page.index(back) < title < page.index("Ended with problems")
    assert page.index("Ended with problems") < page.index("<dt>Mode</dt>") < page.index('id="log"')
    assert '<details class="output">' in page


def test_running_run_output_open(client, ctx):
    run_id = unfinished(ctx, "enrich", os.getpid())
    page = client.get(f"/runs/{run_id}", headers=EN).get_data(as_text=True)
    assert '<details class="output" open>' in page
    assert f'<a class="button" href="/runs">{BACK}Back to the history</a>' in page
    assert "Mark checked" not in page


def test_pass_cards_say_a_preview_comes_first(client, ctx):
    ctx.requests = SimpleNamespace(pending=lambda: [])
    page = html.unescape(client.get("/", headers=FR).get_data(as_text=True))
    assert "<code>organize</code>" not in page
    assert "<span class=\"pass-sub\">aperçu d'abord, rien n'est modifié" in page
    assert "<span class=\"pass-sub\">ne modifie aucun fichier" in page


def test_trigger_shown_with_the_origin(client, ctx):
    runs.recorded(lambda: 0, Log(), ctx.state_dir, "import", True, origin="watch", trigger="start")
    run_id = runs.recent(ctx.state_dir, 1)[0]["id"]
    assert "schedule · at startup" in client.get("/runs", headers=EN).get_data(as_text=True)
    assert "planning · au démarrage" in client.get(f"/runs/{run_id}", headers=FR).get_data(as_text=True)


def test_run_summary_in_french(client, ctx):
    run_id = record(ctx, "organize", summary=(("to move", 1), ("Lyrion renamed", 1), ("new key", 2)))
    page = client.get(f"/runs/{run_id}", headers=FR).get_data(as_text=True)
    assert "<dt>à déplacer</dt>" in page and "<dt>Lyrion renommés</dt>" in page
    assert "<dt>new key</dt>" in page and "<dd>appliqué</dd>" in page


def test_plain_text_log(client, ctx):
    run_id = record(ctx, "scan")
    response = client.get(f"/runs/{run_id}/log.txt")
    assert response.mimetype == "text/plain"
    assert response.get_data(as_text=True) == runs.log_path(ctx.state_dir, run_id).read_text(encoding="utf-8")


def test_unknown_run(client):
    assert client.get("/runs/42", headers=EN).status_code == 404
    assert client.get("/runs/42/log.json").status_code == 404
    assert "No such run" in client.get("/runs/42", headers=EN).get_data(as_text=True)


def test_last_run_shown_while_nothing_runs(client, ctx):
    run_id = record(ctx, "organize", apply=False)
    header = client.get("/activity", headers=EN).get_data(as_text=True)
    assert "Last run" in header and f'href="/runs/{run_id}"' in header and "dry run" in header
    unfinished(ctx, "enrich", os.getpid())
    header = client.get("/activity", headers=EN).get_data(as_text=True)
    assert "Last run" not in header and f'href="/runs/{run_id}"' not in header


def test_running_run_followed_live(client, ctx):
    run_id = unfinished(ctx, "enrich", os.getpid())
    page = client.get(f"/runs/{run_id}", headers=EN).get_data(as_text=True)
    assert "Running" in page and f'data-live="/runs/{run_id}/log.json"' in page
    assert "NONE     A/B/01" not in page                     # its line is still being written
    header = client.get("/library", headers=EN).get_data(as_text=True)
    assert "Tag update running" in header and f'href="/runs/{run_id}"' in header
    assert '<details class="activity busy">' in header and '<span class="num">1</span>' in header
    assert "Tag update running" in client.get("/activity", headers=EN).get_data(as_text=True)
    with open(runs.log_path(ctx.state_dir, run_id), "a", encoding="utf-8") as f:
        f.write(" (no lyrics)\nERROR    lrclib\n")
    first = client.get(f"/runs/{run_id}/log.json?from=0").get_json()
    assert [line["text"] for line in first["lines"]] == ["ENRICH   (lyrics)", "NONE     A/B/01 (no lyrics)",
                                                         "ERROR    lrclib"]
    assert first["status"] == "running" and first["lines"][2]["kind"] == "error"
    assert first["duration"].endswith(" s") and 'id="run-duration"' in page
    with open(runs.log_path(ctx.state_dir, run_id), "a", encoding="utf-8") as f:
        f.write("         unreachable\n")
    more = client.get(f"/runs/{run_id}/log.json?from={first['next']}&kind=error").get_json()
    assert more["lines"] == [{"text": "         unreachable", "kind": "error"}]


def test_killed_run_shown_interrupted(client, ctx):
    run_id = unfinished(ctx, "enrich", dead_pid())
    assert runs.status(runs.get(ctx.state_dir, run_id)) == runs.INTERRUPTED
    assert "Interrupted" in client.get(f"/runs/{run_id}", headers=EN).get_data(as_text=True)


def test_run_of_another_host_taken_as_running(ctx):
    run_id = unfinished(ctx, "scan", dead_pid(), host="another-container")
    assert runs.status(runs.get(ctx.state_dir, run_id)) == runs.RUNNING


def token_of(page):
    return html.unescape(page.split('name="csrf" value="', 1)[1].split('"', 1)[0])


def test_problems_marked_checked_from_their_page(client, ctx):
    first = record(ctx, "enrich", code=2)
    second = record(ctx, "scan", code=1)
    page = client.get("/runs?problems=1&command=enrich", headers=EN).get_data(as_text=True)
    assert "Mark checked" not in page and f'href="/runs/{first}?command=enrich&amp;problems=1"' in page
    page = client.get(f"/runs/{first}?command=enrich&problems=1", headers=EN).get_data(as_text=True)
    history = f'<a class="button" href="/runs?command=enrich&amp;problems=1">{BACK}Back to the history</a>'
    assert history in page
    response = client.post(f"/runs/{first}/checked", data={"csrf": token_of(page), "command": "enrich",
                                                            "problems": "1"})
    assert response.location.endswith(f"/runs/{first}?command=enrich&problems=1")
    page = client.get("/runs?problems=1", headers=EN).get_data(as_text=True)
    assert f"/runs/{first}?problems=1\"" not in page and f"/runs/{second}?problems=1\"" in page
    assert "Unchecked runs with problems over the last 7 days: 1" in client.get("/", headers=EN).get_data(
        as_text=True)
    page = client.get("/runs", headers=EN).get_data(as_text=True).split("<main>")[1]
    assert page.count('class="status status-checked"') == 1
    assert page.count('class="status status-issues"') == 0 and page.count('class="status status-failed"') == 1
    page = client.get(f"/runs/{first}", headers=EN).get_data(as_text=True)
    assert "Mark unchecked" in page
    client.post(f"/runs/{first}/checked", data={"csrf": token_of(page), "checked": "0"})
    assert runs.get(ctx.state_dir, first)["checked"] is None


def test_running_run_not_marked_checked(client, ctx):
    run_id = unfinished(ctx, "scan", os.getpid())
    assert runs.check(ctx.state_dir, [run_id]) == 0
    token = token_of(client.get(f"/runs/{record(ctx, 'scan', code=2)}", headers=EN).get_data(as_text=True))
    assert client.post(f"/runs/{run_id}/checked", data={"csrf": token}).status_code == 404


def test_stale_runs_closed_at_start(ctx):
    mine = unfinished(ctx, "enrich", os.getpid())                   # the watch killed before this one
    dead = unfinished(ctx, "organize", dead_pid())
    elsewhere = unfinished(ctx, "scan", dead_pid(), host="another-container")
    runs.close_stale(ctx.state_dir)
    assert [runs.status(runs.get(ctx.state_dir, i)) for i in (mine, dead, elsewhere)] == \
        [runs.INTERRUPTED, runs.INTERRUPTED, runs.RUNNING]


def test_history_of_version_0_1_read(ctx):
    ctx.state_dir.mkdir()
    db = sqlite3.connect(ctx.state_dir / runs.FILE)
    db.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY AUTOINCREMENT, command TEXT, origin TEXT, "
               "apply INTEGER, started REAL, ended REAL, code INTEGER, summary TEXT)")
    db.execute("INSERT INTO runs (command, origin, apply, started, ended, code, summary) "
               "VALUES ('scan', 'cli', 0, 1, 2, 0, 'files: 3')")
    db.commit()
    db.close()
    record(ctx, "organize")
    old, new = runs.recent(ctx.state_dir)[::-1]
    assert (old["summary"], old["host"], new["host"]) == (["files: 3"], None, socket.gethostname())


def test_security_headers_and_health(client):
    response = client.get("/health")
    assert response.get_json()["status"] == "ok"
    assert response.headers["Content-Security-Policy"] == "default-src 'self'; img-src 'self' blob:"
    assert response.headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1:8080", "[::1]:8080", "192.168.1.20", "nas:8080",
                                  "nas.local", "NAS.Lan.", "music.home.arpa:8080", "box.internal"])
def test_local_names_answered(client, host):
    assert client.get("/", headers={"Host": host}).status_code == 200


@pytest.mark.parametrize("host", ["attacker.example", "attacker.example:8080", "192.168.1.20.nip.io",
                                  "localhost.attacker.example"])
def test_other_names_refused(client, host):
    response = client.get("/", headers={"Host": host, **EN})
    assert response.status_code == 403 and response.mimetype == "text/plain"
    assert "does not answer to the name" in response.get_data(as_text=True)


def test_other_names_refused_before_any_form_or_token(tmp_path):
    dashboard = web.create_app(web.Context(root=tmp_path, inbox=tmp_path, state_dir=tmp_path / "state",
                                           requests=object())).test_client()
    response = dashboard.post("/passes", data={"command": "organize"}, headers={"Host": "attacker.example"})
    assert response.status_code == 403 and "csrf" not in response.get_data(as_text=True)


def test_names_given_answered(ctx):
    ctx.hosts = frozenset({"music.example.org"})
    client = web.create_app(ctx).test_client()
    assert client.get("/", headers={"Host": "Music.Example.org:8080"}).status_code == 200
    assert client.get("/", headers={"Host": "other.example.org"}).status_code == 403


@pytest.mark.parametrize("now, slot", [
    (datetime(2026, 10, 18, 2, 0), datetime(2026, 10, 18, 3, 0)),   # Sunday, before the slot
    (datetime(2026, 10, 18, 3, 0), datetime(2026, 10, 25, 3, 0)),   # on it: the next one
    (datetime(2026, 10, 21, 12, 0), datetime(2026, 10, 25, 3, 0)),  # the Wednesday after
])
def test_next_weekly(now, slot):
    assert web.next_weekly(now, 6, time(3, 0)) == slot


def test_next_daily():
    assert web.next_daily(datetime(2026, 10, 18, 1, 0), time(2, 0)) == datetime(2026, 10, 18, 2, 0)
    assert web.next_daily(datetime(2026, 10, 18, 2, 0), time(2, 0)) == datetime(2026, 10, 19, 2, 0)


@pytest.mark.parametrize("seconds, text", [(5, "5 s"), (125, "2 min 05 s"), (3725, "1 h 02 min")])
def test_duration(seconds, text):
    assert history.duration(seconds) == text


@pytest.mark.parametrize("build_now, started", [(False, 0), (True, 4)])   # albums, credits, genres, types
def test_lists_built_at_startup_only_when_asked(ctx, monkeypatch, build_now, started):
    calls = []
    monkeypatch.setattr(library.Refreshed, "start", lambda self: calls.append(self) or (None, 0))
    stopped = threading.Event()
    web.create_app(ctx, build_now=build_now, stopped=stopped)
    stopped.set()
    assert len(calls) == started


def test_every_response_says_how_long_the_app_took(client):
    timing = client.get("/").headers["Server-Timing"]
    assert "reviews;dur=" in timing and timing.split(", ")[-1].startswith("total;dur=")


def test_progress_of_a_running_pass(ctx):
    run_id = unfinished(ctx, "tag", os.getpid())
    runs.log_path(ctx.state_dir, run_id).write_text(
        "TAG      A/B/01 T.m4a\nMOVE     A/B/01 T.m4a\n         → C/B/01 T.m4a\n", encoding="utf-8")
    with web.create_app(ctx).test_request_context():
        shown = history.progress(ctx.state_dir, runs.get(ctx.state_dir, run_id))
        assert (shown["step"], shown["url"]) == ("MOVE     A/B/01 T.m4a", f"/runs/{run_id}")
        assert shown["duration"].startswith("1 min")                      # started 90 s ago
        assert history.progress(ctx.state_dir, None) is None


def rendered(client, url):
    seen = []
    with template_rendered.connected_to(lambda _app, template, context, **_: seen.append(context)):
        client.get(url, headers=EN)
    return seen[0]


def test_library_section_before_any_scan(client):
    shown = rendered(client, "/tiles")
    assert not shown["scanned"] and shown["stats"].tracks == 0 and not shown["building"]


def test_library_section_figures_and_their_rebuild(dashboard, settled, monkeypatch):
    shown = settled(lambda: rendered(dashboard.client, "/tiles"))
    assert shown["scanned"] and shown["stats"].albums == 2 and shown["stats"].tracks == 4
    assert not shown["building"] and shown["percent"] == 100
    monkeypatch.setattr(library.Refreshed, "ready", lambda _self: False)
    assert rendered(dashboard.client, "/tiles")["building"]


@pytest.fixture
def figures(tmp_path, make_track, image):
    """A scanned library of 3 albums over the 1970s to the 1990s, with a track of each check."""
    make_track = partial(make_track, disc=1, disctotal=1)   # every album holds its number of discs
    root = tmp_path / "Music"
    gain = {"REPLAYGAIN_TRACK_GAIN": "-6.00 dB"}
    for n in (1, 2):
        make_track(root / f"A/One/0{n} T.flac", title="T", artist="A", albumartist="A", album="One",
                   track=n, cover=JPEG, extra={"GENRE": "Rock", "DATE": "1975", **gain})
    make_track(root / "A/Two/01 T.flac", title="T", artist="A", albumartist="A", album="Two", track=1,
               cover=image("small.jpg", 300, 300), extra={"GENRE": "Jazz", "DATE": "1992"})
    make_track(root / "B/Three/01 T.flac", title="T", artist="B; C", albumartist="B", album="Three", track=1,
               composer="D", extra={"DATE": "1999", **gain})
    scan.run(root, tmp_path / "state", Log())
    return root


def card(page, name):
    return page[page.index(f'data-card="{name}"'):].split("</article>")[0]


def test_library_cards(figures, tmp_path, serve, settled, cta):
    client = serve(figures, tmp_path / "state", tmp_path / "Inbox").client
    page = settled(lambda: client.get("/tiles", headers=EN)).get_data(as_text=True)
    albums = card(page, "albums")
    assert '<a class="stat-big" href="/library">3</a>' in albums
    assert "<b>0</b> physical · <b>0</b> compilations" in albums
    assert re.findall(r"<title>([^<]+)</title>", albums) == ["1970s: 1", "1980s: 0", "1990s: 2"]
    assert 'aria-label="Albums by decade: 1970s 1, 1980s 0, 1990s 2"' in albums
    assert '<div class="mini-axis"><span>1970</span><span>1990</span></div>' in albums
    assert cta(albums, "cover") == (1, "/library?only=cover") and "<b>1</b> without cover" in albums
    assert cta(albums, "smallcover") == (1, "/reviews/covers/questions")
    assert "<b>1</b> with a cover too small" in albums
    assert '<span class="score" title="2 of 5 checks with nothing left"' in albums and ">2/5</span>" in albums
    tracks = card(page, "tracks")
    assert '<a class="stat-big" href="/library?view=tracks">4</a>' in tracks
    assert "<b>0 h</b>" in tracks and "<b>0 min 00</b> per track" in tracks
    assert "<title>Under 2 min: 4</title>" in tracks and "<span>10\u2032+</span>" in tracks
    assert cta(tracks, "replaygain") == (1, "/library?only=replaygain&view=tracks")
    assert cta(tracks, "lyrics") == (4, "/library/lyrics")
    assert cta(tracks, "repeats") is None and cta(tracks, "orphans") is None
    genres = card(page, "genres")
    assert '<a class="stat-big" href="/library">2</a>' in genres
    assert "top 2: <b>75\u00a0%</b> of the tracks" in genres
    assert re.findall(r'<span class="n">([^<]+)</span><span class="v">(\d+)</span>', genres) == \
        [("Rock", "2"), ("Jazz", "1")]
    assert cta(genres, "genres") is None                         # the scan wrote the library's genres
    assert cta(genres, "genre") == (1, "/library?only=genre&view=tracks")
    assert ">1/2</span>" in genres
    artists = card(page, "artists")
    assert '<a class="stat-big" href="/library">4</a>' in artists
    assert re.findall(r"<li><b>(\d+)</b><span>([^<]+)</span></li>", artists) == \
        [("2", "album artists"), ("3", "track artists"), ("1", "composer")]
    assert 'title="A name can count in several columns"' in artists
    assert re.findall(r'<span class="n">([^<]+)</span><span class="v">(\d+)</span>', artists) == \
        [("A", "3"), ("B", "1"), ("C", "1")]
    assert '<span class="score full" title="2 of 2 checks with nothing left"' in artists
    assert ">✓ 2/2</span>" in artists and 'class="ctas"' not in artists


def test_feat_titles_counted_and_listed(figures, tmp_path, make_track, serve, settled, cta):
    make_track(figures / "A/One/03 Song (feat. E).flac", title="Song (feat. E)", artist="A", albumartist="A",
               album="One", track=3, disc=1, disctotal=1)
    make_track(figures / "A/One/04 Duet (feat. B).flac", title="Duet (feat. B)", artist="A; B",
               albumartist="A", album="One", track=4, disc=1, disctotal=1)
    scan.run(figures, tmp_path / "state", Log())
    client = serve(figures, tmp_path / "state", tmp_path / "Inbox").client
    tracks = card(settled(lambda: client.get("/tiles", headers=EN)).get_data(as_text=True), "tracks")
    assert cta(tracks, "feat") == (2, "/library/feat")
    listed = settled(lambda: client.get("/library?only=feat&view=tracks", headers=EN)).get_data(as_text=True)
    assert "Song (feat. E)" in listed and "Duet (feat. B)" in listed
    albums = client.get("/library/feat", headers=EN).get_data(as_text=True)
    assert "tracks to fix, across 1 albums" in albums and "2 / 4" in albums
    assert 'href="/library?only=feat&amp;view=tracks">See the tracks</a>' in albums
    reviews = client.get("/reviews", headers=EN).get_data(as_text=True)
    assert "Feat. in the title</h2>" in reviews
    assert 'href="/library/feat">See the list</a>' in reviews


def test_library_cards_with_a_genre_list(figures, tmp_path, serve, settled, cta):
    (tmp_path / "state" / "genres.txt").write_text("Rock\n", encoding="utf-8")
    client = serve(figures, tmp_path / "state", tmp_path / "Inbox").client
    genres = card(settled(lambda: client.get("/tiles", headers=EN)).get_data(as_text=True), "genres")
    assert cta(genres, "genres") == (1, "/reviews/genres/questions")
    assert "<b>1</b> genre outside the list" in genres
    assert genres.index('data-check="genres"') < genres.index('data-check="genre"')
    assert ">0/2</span>" in genres and "No genre list yet" not in genres


def test_library_cards_before_the_genre_list(figures, tmp_path, serve, settled, cta):
    (tmp_path / "state" / "genres.txt").unlink()
    client = serve(figures, tmp_path / "state", tmp_path / "Inbox").client
    genres = card(settled(lambda: client.get("/tiles", headers=EN)).get_data(as_text=True), "genres")
    assert cta(genres, "genres") == (None, "/reviews/genres/questions") and "No genre list yet" in genres
    assert ">0/1</span>" in genres                              # the genre list missing leaves the count


def test_replaygain_opens_the_enrich_pass(figures, tmp_path, serve, settled):
    client = serve(figures, tmp_path / "state", tmp_path / "Inbox").client
    page = settled(lambda: client.get("/", headers=EN)).get_data(as_text=True)
    assert re.search(r'data-check="replaygain" href="/library\?only=replaygain&amp;view=tracks" '
                     r'data-runs-pass="enrich" data-ticks-only="replaygain">', page)
    assert 'name="command" value="enrich"' in page and 'name="replaygain" value="1"' in page
    without = web.create_app(web.Context(root=figures, inbox=tmp_path / "Inbox",
                                         state_dir=tmp_path / "state"))
    page = settled(lambda: without.test_client().get("/tiles", headers=EN)).get_data(as_text=True)
    assert 'data-check="replaygain" href="/library?only=replaygain&amp;view=tracks">' in page
    assert "data-runs-pass" not in page


def test_library_section_rebuilding_keeps_its_figures(figures, tmp_path, serve, settled, monkeypatch):
    client = serve(figures, tmp_path / "state", tmp_path / "Inbox").client
    page = settled(lambda: client.get("/tiles", headers=EN)).get_data(as_text=True)
    assert 'class="aside updating"' not in page
    monkeypatch.setattr(library.Refreshed, "ready", lambda _self: False)
    page = client.get("/tiles", headers=EN).get_data(as_text=True)
    assert re.search(r'<span class="aside updating"><span class="spinner" aria-hidden="true"></span>'
                     r'updating · \d+\u00a0%</span></h2>', page)
    assert '<a class="stat-big" href="/library">3</a>' in page


def test_numbers_grouped_as_the_language_writes_them(client):
    for headers, shown in ((EN, "12,345,678"), (FR, "12\u202f345\u202f678")):
        with client.application.test_request_context(headers=headers):
            assert render_template_string("{{ num(12345678) }}") == shown


def test_every_page_asks_before_a_pull_drops_what_is_not_saved(client):
    page = client.get("/", headers={"Accept-Language": "en"}).get_data(as_text=True)
    assert 'data-pull-refresh="Some changes are not saved. Refresh the page anyway?"' in page


def test_manifest_makes_the_dashboard_installable(client):
    page = client.get("/", headers=EN).get_data(as_text=True)
    assert '<link rel="manifest" href="/manifest.webmanifest">' in page
    touch_icon = f'/static/apple-touch-icon.png?v={web.static_stamp(STATIC, "apple-touch-icon.png")}'
    assert f'rel="apple-touch-icon" href="{touch_icon}"' in page
    response = client.get("/manifest.webmanifest", headers={"Accept-Language": "fr"})
    assert response.mimetype == "application/manifest+json"
    manifest = response.get_json()
    assert (manifest["display"], manifest["start_url"], manifest["lang"]) == ("standalone", "/", "fr")
    assert manifest["description"].startswith("Range la bibliothèque")
    assert {"any", "maskable"} == {icon["purpose"] for icon in manifest["icons"]}
    assert manifest["share_target"] == {"action": "/deezer/share", "method": "GET",
                                        "params": {"title": "title", "text": "text", "url": "url"}}
    for icon in manifest["icons"]:
        assert client.get(icon["src"]).status_code == 200


def test_static_files_kept_by_the_browser_while_they_stay(client):
    url = re.search(r'src="(/static/app\.js\?v=\d+)"', client.get("/").get_data(as_text=True))[1]
    assert client.get(url).headers["Cache-Control"] == "max-age=31536000, immutable"
    assert client.get("/static/app.js?v=1").headers["Cache-Control"] == "no-cache"


def test_text_gzipped_for_a_browser_that_takes_it(client):
    plain = client.get("/static/app.js")
    packed = client.get("/static/app.js", headers={"Accept-Encoding": "gzip, br"})
    assert packed.headers["Content-Encoding"] == "gzip" and gzip.decompress(packed.data) == plain.data
    assert "Accept-Encoding" in packed.headers["Vary"] and "Content-Encoding" not in plain.headers
    again = {"Accept-Encoding": "gzip", "If-None-Match": packed.headers["ETag"]}
    assert client.get("/static/app.js", headers=again).status_code == 304
    assert "Content-Encoding" not in client.get("/health", headers={"Accept-Encoding": "gzip"}).headers


def test_pages_name_the_links_to_fetch_ahead(client):
    rules = client.get("/", headers=EN).headers["Speculation-Rules"]
    response = client.get(rules.strip('"'))
    assert response.mimetype == "application/speculationrules+json"
    assert response.get_json()["prefetch"][0]["eagerness"] == "moderate"
    assert "Speculation-Rules" not in client.get("/health").headers
