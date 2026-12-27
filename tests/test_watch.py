"""Inbox watching (watch.py): when the import runs, and stopping."""
# pylint: disable=redefined-outer-name,unused-argument  # pytest fixtures
import re
import urllib.request
from types import SimpleNamespace
from datetime import date, datetime, timedelta
from datetime import time as dtime

import pytest

from music_librarian import enrich, importer, organize, watch
from music_librarian.organize import Report
from music_librarian.core import runs
from music_librarian.core.lock import EXIT_LOCKED, EXIT_STOPPED, STOP, stop_pass
from music_librarian.core.log import Log
from music_librarian.core.state import state_path
from music_librarian.integrations import lyrion


@pytest.fixture
def inbox_dir(tmp_path):
    d = tmp_path / "Inbox"
    d.mkdir()
    return d


class Calls(list):
    codes = None  # exit codes to return, in order (0 afterwards)


@pytest.fixture
def calls(monkeypatch):
    """Stands in for the import: records the calls."""
    out = Calls()
    out.codes = []

    def fake(opts, log):
        out.append(opts)
        return out.codes.pop(0) if out.codes else 0

    monkeypatch.setattr(importer, "run", fake)
    return out


def nothing():
    pass


def test_empty_inbox_runs_once_per_day(inbox_dir, calls, ticks, monkeypatch):
    days = iter([date(2026, 10, 17)] * 3 + [date(2026, 10, 18)] * 10)

    class FakeDate(date):
        @classmethod
        def today(cls):
            return next(days)

    monkeypatch.setattr(watch, "date", FakeDate)
    assert ticks(inbox_dir, [nothing, nothing, nothing]) == 0
    # at startup (purge), then when the day changes
    assert len(calls) == 2
    assert [r["trigger"] for r in runs.recent(state_path())] == ["daily", "start"]


@pytest.mark.parametrize("value", ["set", ""])
def test_former_genre_variables_warned(inbox_dir, calls, ticks, monkeypatch, capsys, value):
    monkeypatch.setenv("MUSIC_LIBRARIAN_GENRES", value and "/music/genres.txt")
    monkeypatch.setenv("GENRE_LOOKUP", value and "itunes")
    assert ticks(inbox_dir, [nothing]) == 0
    out = capsys.readouterr().out
    warned = "WARNING  $MUSIC_LIBRARIAN_GENRES is no longer read: the genre list is "
    assert (f"{warned}{state_path()}/genres.txt" in out) == bool(value)
    assert ("WARNING  $GENRE_LOOKUP is no longer read" in out) == bool(value)


def test_passes_recorded_as_started_by_watch(inbox_dir, calls, ticks):
    assert ticks(inbox_dir, [nothing]) == 0
    [record] = runs.recent(state_path())
    assert (record["command"], record["origin"], record["apply"]) == ("import", "watch", True)


def test_dashboard_served_while_watching(inbox_dir, calls, ticks, capsys):
    pages = {}

    def fetch():
        url = re.search(r"WEB      dashboard on (http://\S+)", capsys.readouterr().out)[1]
        for path in ("/health", "/", "/runs"):
            with urllib.request.urlopen(url + path, timeout=10) as response:
                pages[path] = response.read().decode()

    assert ticks(inbox_dir, [fetch], "--listen", "127.0.0.1:0") == 0
    assert '"status":"ok"' in pages["/health"].replace(" ", "")
    assert "<td>Import</td>" in pages["/runs"]


def test_lyrion_scans_followed_for_the_dashboard(tmp_path, monkeypatch):
    from music_librarian.web import server  # pylint: disable=import-outside-toplevel  # as watch does
    monkeypatch.setattr(server, "serve", lambda ctx, listen, log: None)
    scan = lyrion.Scan("http://lms.local:9000")
    assert scan.follows is False
    opts = SimpleNamespace(root=tmp_path, inbox=tmp_path, state_dir=tmp_path,
                           lyrion=SimpleNamespace(scan=scan))
    args = SimpleNamespace(interval=30, organize_at=None, enrich_at=None, web_hosts=[], listen=None)
    watch.start_dashboard(args, None, opts, None, print)
    assert scan.follows is True


def test_listen_format(inbox_dir):
    with pytest.raises(SystemExit):
        watch.main(["--inbox", str(inbox_dir), "--root", "lib", "--listen", "localhost:http"])


def test_waits_until_content_is_stable(inbox_dir, calls, ticks):
    album = inbox_dir / "Album"

    def start_copy():
        album.mkdir()
        (album / "1.flac").write_bytes(b"x")

    def copy_more():
        (album / "2.flac").write_bytes(b"y")

    ticks(inbox_dir, [start_copy, copy_more, nothing, nothing, nothing])
    # 1 at startup, 1 once the copy is stable, no rerun afterwards
    assert len(calls) == 2
    assert [r["trigger"] for r in runs.recent(state_path())] == ["inbox", "start"]


def test_item_left_in_place_not_retried_until_changed(inbox_dir, calls, ticks):
    item = inbox_dir / "1.flac"

    def deposit():
        item.write_bytes(b"x")

    def change():
        item.write_bytes(b"xy")

    ticks(inbox_dir, [deposit, nothing, nothing, nothing, change, nothing, nothing])
    assert len(calls) == 3


def test_retried_while_locked(inbox_dir, calls, ticks):
    (inbox_dir / "1.flac").write_bytes(b"x")
    calls.codes += [EXIT_LOCKED, EXIT_LOCKED, 0]
    ticks(inbox_dir, [nothing, nothing, nothing, nothing])
    assert len(calls) == 3


def test_import_crash_logged_and_loop_goes_on(inbox_dir, ticks, monkeypatch, capsys):
    n = []

    def boom(opts, log):
        n.append(opts)
        raise RuntimeError("oups")

    monkeypatch.setattr(importer, "run", boom)
    (inbox_dir / "1.flac").write_bytes(b"x")
    assert ticks(inbox_dir, [nothing, nothing]) == 0
    assert len(n) == 1
    out = capsys.readouterr().out
    assert "ERROR" in out and "RuntimeError: oups" in out


def test_options_passed_to_import(inbox_dir, calls, ticks):
    ticks(inbox_dir, [], "--settle", "5", "--apply")
    [opts] = calls
    assert (opts.inbox, opts.settle, opts.apply) == (inbox_dir.resolve(), 5, True)
    calls.clear()
    STOP.clear()
    ticks(inbox_dir, [])
    assert calls[0].apply                                  # watch applies with or without --apply


def test_missing_inbox(tmp_path, calls, ticks):
    assert ticks(tmp_path / "absente", [nothing]) == 0
    assert len(calls) == 1


def test_stop_during_import_ends_loop(inbox_dir, ticks, monkeypatch):
    def stopping(opts, log):
        STOP.set()
        return EXIT_STOPPED

    monkeypatch.setattr(importer, "run", stopping)
    waits = []
    monkeypatch.setattr(STOP, "wait", lambda timeout=None: waits.append(1) or True)
    assert watch.main(["--inbox", str(inbox_dir), "--root", "lib", "--interval", "0"]) == 0
    assert len(waits) == 1


def test_real_import(tmp_path, ticks, make_track, monkeypatch):
    lib, inbox_dir, state = tmp_path / "Musique", tmp_path / "Inbox", tmp_path / "state"
    lib.mkdir()
    inbox_dir.mkdir()
    monkeypatch.setattr(enrich, "enrichers", lambda: [])

    def deposit():
        make_track(inbox_dir / "Album/1.flac", title="Un", artist="A", album="B", track=1)

    ticks(inbox_dir, [deposit, nothing, nothing], "--root", str(lib), "--state-dir", str(state),
          "--settle", "0", "--apply")
    assert [str(p.relative_to(lib)) for p in lib.rglob("*.m4a")] == ["A/B/01 Un.m4a"]
    assert not (inbox_dir / "Album").exists()
    assert list((inbox_dir / importer.DONE).glob("*/Album/1.flac"))


def test_import_asks_lyrion_for_a_scan(tmp_path, ticks, make_track, monkeypatch, lyrion_db, server):
    lib, inbox_dir, state = tmp_path / "Musique", tmp_path / "Inbox", tmp_path / "state"
    lib.mkdir()
    inbox_dir.mkdir()
    monkeypatch.setattr(enrich, "enrichers", lambda: [])

    def deposit():
        make_track(inbox_dir / "Album/1.flac", title="Un", artist="A", album="B", track=1)

    ticks(inbox_dir, [deposit, nothing, nothing, nothing], "--root", str(lib), "--state-dir", str(state),
          "--settle", "0", "--apply", "--lyrion-db", str(lyrion_db), "--lyrion-root", "/music",
          "--lyrion-url", server.url, "--lyrion-rescan")
    assert list(lib.rglob("*.m4a")) and server.started == 1


# ---------- nightly organize (--organize-at) ----------

@pytest.fixture
def nightly(tmp_path, inbox_dir, calls, ticks, monkeypatch):
    """Simulated clock, organize replaced by a recorder."""
    state = tmp_path / "state"
    state.mkdir()

    class N:
        clock = [datetime(2026, 10, 18, 1, 0)]
        passes = Calls()

        def last_run(self, t):
            (state / organize.LAST_RUN).write_text(f"{t.timestamp()}\n")

        def run(self, actions, *argv):
            return ticks(inbox_dir, actions, "--organize-at", "02:00", "--state-dir", str(state),
                         *argv)

        def at(self, *hm):
            return lambda: self.clock.__setitem__(0, datetime(2026, 10, 18, *hm))

    n = N()
    n.passes.codes = []

    def fake_organize(opts, log):
        n.passes.append(opts)
        return Report(n.passes.codes.pop(0) if n.passes.codes else 0)

    monkeypatch.setattr(organize, "run", fake_organize)
    monkeypatch.setattr(watch, "now", lambda: n.clock[0])
    return n


def test_organize_once_after_slot(nightly):
    nightly.last_run(datetime(2026, 10, 17, 2, 0))
    nightly.run([nothing, nightly.at(2, 0), nothing, nightly.at(3, 0), nothing], "--apply")
    # not before 02:00, then only once
    assert [(p.since, p.apply, p.paths) for p in nightly.passes] == [(True, True, [])]


def test_organize_catches_up_at_startup(nightly):
    nightly.clock[0] = datetime(2026, 10, 18, 10, 0)  # container restarted in the morning
    nightly.last_run(datetime(2026, 10, 17, 2, 0))
    nightly.run([nothing])
    assert len(nightly.passes) == 1


def test_organize_skipped_after_manual_full_run(nightly):
    nightly.clock[0] = datetime(2026, 10, 18, 10, 0)
    nightly.last_run(datetime(2026, 10, 18, 9, 0))    # full pass run by hand this morning
    nightly.run([nothing, nothing])
    assert nightly.passes == []


def test_organize_never_without_last_run(nightly, capsys):
    nightly.clock[0] = datetime(2026, 10, 18, 3, 0)
    nightly.run([nothing, nothing, nothing])
    assert nightly.passes == []
    assert capsys.readouterr().out.count("nightly organize skipped") == 1


def test_organize_retried_while_locked(nightly):
    nightly.clock[0] = datetime(2026, 10, 18, 3, 0)
    nightly.last_run(datetime(2026, 10, 17, 2, 0))
    nightly.passes.codes += [EXIT_LOCKED]
    nightly.run([nothing, nothing, nothing])
    assert len(nightly.passes) == 2


def test_organize_once_a_day_whatever_its_last_run(nightly):
    nightly.clock[0] = datetime(2026, 10, 18, 3, 0)
    nightly.last_run(datetime(2026, 10, 17, 2, 0))    # the stub's pass leaves last_run where it was
    nightly.run([nothing, nothing, nothing])
    assert [(p.since, p.apply) for p in nightly.passes] == [(True, True)]


def test_organize_crash_logged(nightly, monkeypatch, capsys):
    nightly.clock[0] = datetime(2026, 10, 18, 3, 0)
    nightly.last_run(datetime(2026, 10, 17, 2, 0))

    def boom(opts, log):
        raise RuntimeError("oups")

    monkeypatch.setattr(organize, "run", boom)
    assert nightly.run([nothing, nothing]) == 0
    assert "ERROR    organize interrupted" in capsys.readouterr().out


def test_organize_at_format():
    with pytest.raises(SystemExit):
        watch.main(["--inbox", "inbox", "--root", "lib", "--organize-at", "2h"])


def test_real_nightly_organize(tmp_path, ticks, make_track, monkeypatch):
    lib, inbox_dir, state = tmp_path / "Musique", tmp_path / "Inbox", tmp_path / "state"
    inbox_dir.mkdir()
    make_track(lib / "C/D/01 Rien.m4a", title="Rien", artist="C", album="D", track=1)
    assert organize.main(["--root", str(lib), "--state-dir", str(state), "--apply"]) == 0
    before = float((state / organize.LAST_RUN).read_text())
    # tag edited from the Mac during the day
    make_track(lib / "vrac/1.m4a", title="Un", artist="A", album="B", track=1)
    # the next day at 03:00 (whatever time the test runs at)
    next_day = datetime.fromtimestamp(before).date() + timedelta(days=1)
    monkeypatch.setattr(watch, "now", lambda: datetime.combine(next_day, dtime(3, 0)))
    monkeypatch.setattr(importer, "run", lambda opts, log: 0)
    ticks(inbox_dir, [nothing], "--root", str(lib), "--state-dir", str(state), "--apply",
          "--organize-at", "02:00")
    assert (lib / "A/B/01 Un.m4a").exists() and not (lib / "vrac").exists()
    assert float((state / organize.LAST_RUN).read_text()) > before
    assert runs.latest(state)["organize"]["trigger"] == "schedule"


def test_watch_goes_on_after_a_pass_stopped_alone(inbox_dir, calls, ticks):
    went_on = []
    assert ticks(inbox_dir, [stop_pass, lambda: went_on.append(True)]) == 0
    assert went_on == [True]


def test_web_hosts():
    names = watch.host_names(" NAS.example.org., music.example.org ,")
    assert names == {"nas.example.org", "music.example.org"}
    assert watch.host_names("") == set()


def test_apply_accepted_but_hidden():
    ap = importer.parser("watch", "Watch the Inbox.", dry_run=False)
    assert "--apply" not in ap.format_help()
    assert ap.parse_args(["--inbox", "i", "--root", "r", "--apply"]).apply


def test_trash_emptied_once_a_day(tmp_path, monkeypatch):
    done, answers = [], [False, True]
    monkeypatch.setattr(watch.delete, "empty_trash", lambda state, _log: done.append(state) or answers.pop(0))
    trash = watch.Trash(tmp_path)
    for _ in range(3):   # tried again after a lock, then left for the day
        trash.tick(Log())
    assert done == [tmp_path, tmp_path]
