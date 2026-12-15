"""Passes asked for from the dashboard (web/passes.py and its routes): queued, then run by watch."""
# pylint: disable=redefined-outer-name  # pytest fixtures
import re
from datetime import time

import pytest

from music_librarian import enrich, importer, organize, scan, watch
from music_librarian.core import runs
from music_librarian.core.lock import EXIT_LOCKED, EXIT_STOPPED, STOP, resume
from music_librarian.core.log import Log
from music_librarian.web import app as web
from music_librarian.web.passes import DONE, OPTION_GROUPS, OPTIONS, QUEUED, Request, Requests, passes

EN = {"Accept-Language": "en"}


class Fake:
    """Stands in for the passes: records each request, returns the codes given in order."""

    def __init__(self):
        self.calls, self.codes = [], []

    def __call__(self, request, log):
        self.calls.append((request.command, request.options, request.apply))
        return self.codes.pop(0) if self.codes else 0


@pytest.fixture
def fake():
    return Fake()


@pytest.fixture
def requests(fake):
    return Requests({command: fake for command in ("import", "organize", "enrich", "scan", "split",
                                                   "dedupe", "undo")}, watch.safe)


def dashboard(tmp_path, requests):
    inbox = tmp_path / "Inbox"
    inbox.mkdir(exist_ok=True)
    ctx = web.Context(root=tmp_path / "Music", inbox=inbox, state_dir=tmp_path / "state",
                      organize_at=time(2, 0), requests=requests)
    client = web.create_app(ctx).test_client()
    token = re.search(r'name="csrf" value="([^"]+)"', client.get("/", headers=EN).get_data(as_text=True))[1]
    return ctx, client, token


def test_queue_runs_in_order(requests, fake):
    requests.submit("scan", {"force": True}, False)
    requests.submit("organize", {}, True)
    assert requests.wake.is_set() and [r.state for r in requests.pending()] == [QUEUED, QUEUED]
    requests.tick(Log())
    assert fake.calls == [("scan", {"force": True}, False), ("organize", {}, True)]
    assert requests.pending() == [] and not requests.wake.is_set()
    assert [r.state for r in requests.known.values()] == [DONE, DONE]


def test_stop_leaves_the_rest_queued(requests):
    first = requests.submit("scan", {}, False)

    def stop(_request, _log):
        STOP.set()
        return 0

    requests.runners["scan"] = stop
    requests.submit("import", {}, False)
    requests.tick(Log())
    assert first.state == DONE and [r.command for r in requests.pending()] == ["import"]


def test_crash_logged_not_raised(requests, capsys):
    def boom(request, log):
        raise RuntimeError("oups")

    requests.runners["scan"] = boom
    request = requests.submit("scan", {}, False)
    requests.tick(Log())
    assert request.code == 2 and "ERROR    scan interrupted" in capsys.readouterr().out


def test_pause_cut_short_by_a_request(monkeypatch):
    waits = []
    monkeypatch.setattr(STOP, "wait", waits.append)
    requests = Requests({}, watch.safe)
    requests.wake.set()
    watch.pause(30, requests.wake)
    assert waits == [watch.WAKE_CHECK]


def test_forms_need_the_page_token(tmp_path, requests):
    _, client, token = dashboard(tmp_path, requests)
    assert client.post("/passes", data={"command": "scan"}).status_code == 403
    assert client.post("/passes", data={"command": "scan", "csrf": "forged"}).status_code == 403
    assert requests.pending() == []
    response = client.post("/passes", data={"command": "scan", "force": "1", "csrf": token})
    assert response.status_code == 302 and response.location.endswith("/requests/1")
    assert [(r.command, r.options, r.apply) for r in requests.pending()] == [("scan", {"force": True}, False)]


def test_options_taken_from_the_form(tmp_path, requests):
    _, client, token = dashboard(tmp_path, requests)
    client.post("/passes", data={"command": "enrich", "rescan": "1", "genres": "1", "replaygain": "1",
                                 "repeats": "1", "split": "1", "since": "1", "retry": "1", "csrf": token})
    client.post("/passes", data={"command": "rm", "csrf": token})
    assert [(r.command, r.options) for r in requests.pending()] == \
        [("enrich", {"rescan": True, "no_covers": True, "no_lyrics": True,
                     "no_dates": True, "no_releasetypes": True, "no_foreign": True, "no_dedupe": True})]


def test_enrich_options_shown_ticked(tmp_path, requests):
    _, client, _ = dashboard(tmp_path, requests)
    page = client.get("/", headers=EN).get_data(as_text=True)
    for box in ("genres", "replaygain", "covers", "lyrics", "dates", "repeats", "split",
                "dedupe"):
        assert f'name="{box}" value="1" checked' in page
    assert 'name="rescan" value="1">' in page and "no_" not in page
    assert "retry" not in page
    assert page.count('<dialog class="pass-dialog">') == 3 and "data-opens-dialog" in page
    assert 'data-long="rescan" data-long-when="checked" hidden>First reads even the unchanged files' in page
    assert 'data-long="lyrics"' not in page
    assert 'data-long="since" data-long-when="unchecked"' in page


def test_a_pass_queued_applied(tmp_path):
    _, client, token = dashboard(tmp_path, Requests({}, watch.safe))
    assert client.post("/passes", data={"command": "import", "apply": "1", "csrf": token}).status_code == 302


def test_no_form_without_a_queue(tmp_path):
    ctx = web.Context(root=tmp_path, inbox=tmp_path, state_dir=tmp_path / "state")
    client = web.create_app(ctx).test_client()
    assert "Run a pass" not in client.get("/", headers=EN).get_data(as_text=True)


def test_request_page_follows_the_request(tmp_path, requests):
    ctx, client, token = dashboard(tmp_path, requests)
    client.post("/passes", data={"command": "scan", "csrf": token})
    page = client.get("/requests/1", headers=EN).get_data(as_text=True)
    assert "Waiting for the current pass to end" in page and 'http-equiv="refresh"' in page
    assert "<span>Library read</span>" in client.get("/activity", headers=EN).get_data(as_text=True)

    def recorded(request, log):
        return runs.recorded(lambda: 0, log, ctx.state_dir, "scan", False, "web", request)

    requests.runners["scan"] = recorded
    requests.tick(Log())
    assert client.get("/requests/1").location.endswith("/runs/1")
    assert client.get("/requests/9").status_code == 404


def test_request_that_found_the_lock_taken(tmp_path, requests, fake):
    _, client, token = dashboard(tmp_path, requests)
    fake.codes.append(EXIT_LOCKED)
    client.post("/passes", data={"command": "organize", "csrf": token})
    requests.tick(Log())
    assert "Another pass held the lock" in client.get("/requests/1", headers=EN).get_data(as_text=True)


@pytest.fixture
def library(tmp_path, make_track, serve):
    lib = tmp_path / "Music"
    make_track(lib / "vrac/1.m4a", title="Un", artist="A", album="B", track=1)
    d = serve(lib, tmp_path / "state", tmp_path / "Inbox")
    return lib, d.state, d.requests, d.client, d.token


def test_dry_run_then_apply_then_undo(library):
    lib, state, requests, client, token = library
    client.post("/passes", data={"command": "organize", "csrf": token})       # a full pass
    requests.tick(Log())
    [dry] = runs.recent(state)
    assert (dry["origin"], dry["apply"], dry["options"]) == ("web", False, {})
    assert (lib / "vrac/1.m4a").exists()
    page = client.get(f"/runs/{dry['id']}", headers=EN).get_data(as_text=True)
    assert "Apply this pass" in page and "Undo this pass" not in page
    assert "<dt>Options</dt><dd>none</dd>" in page

    assert client.post(f"/runs/{dry['id']}/apply", data={"csrf": token}).status_code == 302
    requests.tick(Log())
    applied = runs.recent(state)[0]
    assert applied["apply"] and (lib / "A/B/01 Un.m4a").exists()
    page = client.get(f"/runs/{applied['id']}", headers=EN).get_data(as_text=True)
    assert "Apply this pass" not in page
    journal = re.search(r'name="journal" value="([^"]+)"', page)[1]

    client.post("/passes", data={"command": "undo", "journal": journal, "csrf": token})
    requests.tick(Log())
    undo_dry = runs.recent(state)[0]
    assert (undo_dry["command"], undo_dry["apply"]) == ("undo", False) and (lib / "A/B/01 Un.m4a").exists()
    client.post(f"/runs/{undo_dry['id']}/apply", data={"csrf": token})
    requests.tick(Log())
    assert (lib / "vrac/1.m4a").exists() and not (lib / "A/B/01 Un.m4a").exists()


def test_undo_of_a_journal_outside_the_state_folder_refused(library, tmp_path):
    _, _, requests, client, token = library
    (tmp_path / "elsewhere.jsonl").write_text("", encoding="utf-8")
    for name in ("../elsewhere.jsonl", "missing.jsonl"):
        response = client.post("/passes", data={"command": "undo", "journal": name, "csrf": token})
        assert response.status_code == 404
    assert requests.pending() == []


def test_apply_refused_for_a_run_started_elsewhere(library):
    lib, state, _, client, token = library
    assert organize.main(["--root", str(lib), "--state-dir", str(state)]) == 0
    [cli] = runs.recent(state)
    page = client.get(f"/runs/{cli['id']}", headers=EN).get_data(as_text=True)
    assert "Apply this pass" not in page and "<dt>Options</dt>" not in page
    assert client.post(f"/runs/{cli['id']}/apply", data={"csrf": token}).status_code == 404


def test_run_page_shows_the_boxes_ticked(library):
    _, state, requests, client, token = library
    client.post("/passes", data={"command": "enrich", "rescan": "1", "genres": "1", "lyrics": "1",
                                 "csrf": token})
    [request] = requests.pending()
    runs.recorded(lambda: 0, Log(), state, "enrich", False, "web", request)
    page = client.get(f"/runs/{runs.recent(state)[0]['id']}", headers=EN).get_data(as_text=True)
    assert "<dt>Options</dt><dd>read every file again, genres, lyrics</dd>" in page


def test_every_option_shown_in_one_group():
    for command, groups in OPTION_GROUPS.items():
        grouped = [name for _, names in groups for name in names]
        assert sorted(grouped) == sorted(OPTIONS[command])


def test_cancel_a_queued_request(tmp_path, requests):
    _ctx, client, token = dashboard(tmp_path, requests)
    client.post("/passes", data={"command": "scan", "csrf": token})
    assert ">Cancel</button>" in client.get("/runs", headers=EN).get_data(as_text=True)
    response = client.post("/requests/1/cancel", data={"csrf": token})
    assert response.location.endswith("/requests/1")
    page = client.get("/requests/1", headers=EN).get_data(as_text=True)
    assert "Request cancelled" in page and 'http-equiv="refresh"' not in page
    requests.runners["scan"] = lambda r, log: pytest.fail("a cancelled request ran")
    requests.tick(Log())
    assert requests.pending() == [] and "status-queued" not in client.get("/runs").get_data(as_text=True)
    assert client.post("/requests/1/cancel", data={"csrf": token}).status_code == 404


def test_stop_the_running_pass(tmp_path, requests):
    ctx, client, token = dashboard(tmp_path, requests)
    seen = {}

    def running():
        run_id = runs.recent(ctx.state_dir, 1)[0]["id"]
        seen["page"] = client.get(f"/runs/{run_id}", headers=EN).get_data(as_text=True)
        seen["stop"] = client.post(f"/runs/{run_id}/stop", data={"csrf": token}).status_code
        seen["stopped"] = STOP.is_set()
        return EXIT_STOPPED

    runs.recorded(running, Log(), ctx.state_dir, "enrich", True, "watch")
    assert ">Stop</button>" in seen["page"] and seen["stop"] == 302 and seen["stopped"]
    resume()
    assert not STOP.is_set()
    run_id = runs.recent(ctx.state_dir, 1)[0]["id"]
    assert client.post(f"/runs/{run_id}/stop", data={"csrf": token}).status_code == 404   # ended
    assert not STOP.is_set()


def test_enrich_left_without_dates(tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(enrich, "run", lambda opts, _log: ran.append(opts) or 0)
    runners = passes(importer.Options(inbox=tmp_path, root=tmp_path, state_dir=tmp_path / "state"),
                     organize.Options(root=tmp_path, state_dir=tmp_path / "state"),
                     enrich.Options(root=tmp_path, state_dir=tmp_path / "state"), Log())
    runners["enrich"](Request(1, "enrich", {"no_dates": True}), Log())
    runners["enrich"](Request(2, "enrich", {}), Log())
    assert [(o.dates, o.repeats) for o in ran] == [(False, True), (True, True)]


def test_scan_lists_the_tag_names_when_ticked(tmp_path, requests, monkeypatch):
    _, client, token = dashboard(tmp_path, requests)
    client.post("/passes", data={"command": "scan", "tags": "1", "csrf": token})
    assert [(r.command, r.options) for r in requests.pending()] == [("scan", {"tags": True})]
    ran = []
    monkeypatch.setattr(scan, "run", lambda *args: ran.append(args[3:]) or 0)
    runners = passes(importer.Options(inbox=tmp_path, root=tmp_path, state_dir=tmp_path / "state"),
                     organize.Options(root=tmp_path, state_dir=tmp_path / "state"),
                     enrich.Options(root=tmp_path, state_dir=tmp_path / "state"), Log())
    runners["scan"](Request(1, "scan", {"tags": True}), Log())
    runners["scan"](Request(2, "scan", {"force": True}), Log())
    assert ran == [(False, True), (True, False)]


def test_a_library_read_has_nothing_to_apply(library):
    _, state, requests, client, token = library
    client.post("/passes", data={"command": "scan", "csrf": token})
    requests.tick(Log())
    [read] = runs.recent(state)
    page = client.get(f"/runs/{read['id']}", headers=EN).get_data(as_text=True)
    assert "Done</h2>" in page and "<dd>read only</dd>" in page and "Apply this pass" not in page
    assert client.post(f"/runs/{read['id']}/apply", data={"csrf": token}).status_code == 404
    assert "<td>read only</td>" in client.get("/runs", headers=EN).get_data(as_text=True)
