"""Import from the Inbox, on real files created by ffmpeg."""
# pylint: disable=redefined-outer-name,unused-argument  # pytest fixtures
# pylint: disable=attribute-defined-outside-init  # fixture environment objects
import struct
import subprocess
import sys
from datetime import date

import pytest
from mutagen.mp4 import MP4, MP4FreeForm

from music_librarian import enrich, importer, releasetypes, scan
from music_librarian.split import decisions
from music_librarian.core import runs
from music_librarian.media import convert, fields

FROZEN = date.today()
TODAY = FROZEN.isoformat()
JPEG = b"\xff\xd8\xff\xe0" + b"pochette" * 10 + b"\xff\xd9"


class Frozen(date):
    @classmethod
    def today(cls):
        return FROZEN


@pytest.fixture(autouse=True)
def frozen_day(monkeypatch):
    """The day of the _done/ folders, the same for the whole run, across midnight too."""
    monkeypatch.setattr(importer, "date", Frozen)


@pytest.fixture
def env(tmp_path, monkeypatch):
    inbox_dir, lib, state = tmp_path / "Inbox_Musique", tmp_path / "Musique", tmp_path / "state"
    inbox_dir.mkdir()
    lib.mkdir()
    calls = tmp_path / "enrich.log"
    script = f"import sys; open({str(calls)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')"
    monkeypatch.setattr(enrich, "enrichers",
                        lambda: [("fake", [sys.executable, "-c", script])])

    class Env:
        pass

    e = Env()
    e.inbox, e.lib, e.calls, e.state = inbox_dir, lib, calls, state
    e.run = lambda *a: importer.main(["--inbox", str(inbox_dir), "--root", str(lib),
                                          "--state-dir", str(state), "--settle", "0", *a])
    return e


def files(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def top_atoms(p):
    names, data = [], p.read_bytes()
    pos = 0
    while pos < len(data):
        size, kind = struct.unpack(">I4s", data[pos:pos + 8])
        names.append(kind.decode())
        pos += size
    return names


def flac_album(env, make_track, name="Album", **kw):
    d = env.inbox / name
    base = dict(artist="A", albumartist="A", album="B")
    base.update(kw)
    make_track(d / "x1.flac", title="Un", track=1, cover=JPEG,
               extra={"tracktotal": "2", "genre": "Rock", "lyrics": "la la",
                      "musicbrainz_trackid": "abc", "barcode": "123", "replaygain_track_gain": "-3 dB",
                      "artistsort": "A, The"},
               **base)
    make_track(d / "x2.flac", title="Deux", track=2, cover=JPEG, **base)
    (d / "folder.jpg").write_bytes(JPEG)
    return d


def test_dry_run_changes_nothing(env, make_track, capsys):
    flac_album(env, make_track)
    before = files(env.inbox)
    assert env.run() == 0
    out = capsys.readouterr().out
    assert files(env.inbox) == before and files(env.lib) == []
    assert "CONVERT  x1.flac" in out
    assert "A/B/01 Un.m4a" in out
    assert not env.calls.exists()


def test_filing_in_the_import_run_log(env, make_track):
    flac_album(env, make_track)
    assert env.run("--apply") == 0
    [record] = runs.recent(env.state)
    text = runs.log_path(env.state, record["id"]).read_text(encoding="utf-8")
    assert "MOVE     " in text and "DONE     Album" in text
    assert record["command"] == "import" and "imported: 1" in record["summary"]


def test_flac_album_imported(env, make_track):
    flac_album(env, make_track)
    assert env.run("--apply") == 0

    assert files(env.lib) == ["A/B/01 Un.m4a", "A/B/02 Deux.m4a", "A/B/folder.jpg"]
    t = MP4(env.lib / "A/B/01 Un.m4a").tags
    assert t["\xa9nam"] == ["Un"] and t["aART"] == ["A"] and t["trkn"] == [(1, 2)]
    assert t["\xa9gen"] == ["Rock"] and t["\xa9lyr"] == ["la la"]
    assert bytes(t["covr"][0]) == JPEG
    assert bytes(t["----:com.apple.iTunes:BARCODE"][0]) == b"123"
    assert not {"soar", "----:com.apple.iTunes:ARTISTSORT"} & set(t.keys())
    assert not any("MUSICBRAINZ" in k.upper() for k in t.keys())
    assert not any("REPLAYGAIN" in k.upper() for k in t.keys())
    assert importer.probe(env.lib / "A/B/01 Un.m4a")[0] == "alac"
    atoms = top_atoms(env.lib / "A/B/01 Un.m4a")
    assert atoms.index("moov") < atoms.index("mdat")

    # the original, FLAC included, is kept in _done/; the Inbox stays
    assert files(env.inbox) == [f"_done/{TODAY}/Album/folder.jpg",
                                f"_done/{TODAY}/Album/x1.flac",
                                f"_done/{TODAY}/Album/x2.flac"]
    assert env.calls.read_text().split() == [str(env.lib / "A/B")]


def test_dates_imported_as_the_year_alone(env, make_track):
    d = env.inbox / "Album"
    make_track(d / "x1.flac", title="Un", track=1, artist="A", albumartist="A", album="B",
               extra={"date": "2011-05-02", "year": "1973", "originaldate": "1973-03-01"})
    make_track(d / "x2.flac", title="Deux", track=2, artist="A", albumartist="A", album="B",
               extra={"year": "2011"})
    assert env.run("--apply") == 0
    for name in ("01 Un.m4a", "02 Deux.m4a"):
        t = MP4(env.lib / "A/B" / name).tags
        assert t["\xa9day"] == ["2011"] and not [k for k in t.keys() if "DATE" in k or "YEAR" in k]


def test_release_type_filled_once_filed(env, make_track, monkeypatch):
    monkeypatch.setattr(releasetypes, "lookup", lambda snaps: ("ep", "found"))
    make_track(env.inbox / "Album/1.m4a", title="Un", artist="A", album="B", track=1)
    fields.write(make_track(env.inbox / "Single/1.m4a", title="Deux", artist="A", album="C", track=1),
                 "releasetype", ["single"])
    make_track(env.inbox / "Single/2.m4a", title="Trois", artist="A", album="C", track=2)
    assert env.run("--apply") == 0
    assert fields.read(env.lib / "A/B/01 Un.m4a")["releasetype"] == ["ep"]
    assert fields.read(env.lib / "A/C/02 Trois.m4a")["releasetype"] == ["single"]


def test_foreign_tags_removed_once_filed(env, make_track):
    p = make_track(env.inbox / "Album/1.m4a", title="Un", artist="A", album="B", track=1)
    f = MP4(p)
    f["apID"] = ["someone@example.com"]
    f["----:com.apple.iTunes:iTunNORM"] = [MP4FreeForm(b" 0000081A")]
    f.save()
    assert env.run("--apply") == 0
    assert fields.read_field(env.lib / "A/B/01 Un.m4a", fields.FOREIGN) == []


def test_cover_renamed_and_useless_annexes_left(env, make_track, capsys):
    # real case: Salut C'est Cool - Mon premier EP
    d = flac_album(env, make_track)
    (d / "folder.jpg").rename(d / "cover.jpg")
    (d / "info.txt").write_text("source")
    (d / "Booklet.pdf").write_bytes(b"pdf")
    (d / "1.lrc").write_text("[00:01]la")

    assert env.run() == 0                           # dry run: same result announced
    out = capsys.readouterr().out
    assert "COVER    cover.jpg → folder.jpg" in out and "KEPT     info.txt" in out
    assert "A/B/folder.jpg" in out and "A/B/info.txt" not in out

    assert env.run("--apply") == 0
    assert files(env.lib) == ["A/B/01 Un.m4a", "A/B/02 Deux.m4a", "A/B/1.lrc",
                              "A/B/Booklet.pdf", "A/B/folder.jpg"]
    assert (env.lib / "A/B/folder.jpg").read_bytes() == JPEG
    # the original stays whole in _done/, info.txt included
    assert f"_done/{TODAY}/Album/info.txt" in files(env.inbox)
    assert f"_done/{TODAY}/Album/cover.jpg" in files(env.inbox)


def test_existing_folder_jpg_wins_over_cover(env, make_track):
    d = flac_album(env, make_track)
    (d / "cover.jpg").write_bytes(b"autre")
    assert env.run("--apply") == 0
    assert (env.lib / "A/B/folder.jpg").read_bytes() == JPEG
    assert (env.lib / "A/B/cover.jpg").read_bytes() == b"autre"


def test_24bit_flac_stays_24bit(env, tmp_path):
    src = env.inbox / "hd.flac"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:r=96000",
                    "-t", "0.2", "-sample_fmt", "s32", "-c:a", "flac",
                    "-metadata", "title=HD", "-metadata", "artist=A", str(src)], check=True)
    assert env.run("--apply") == 0
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "stream=sample_rate,bits_per_raw_sample", "-of", "csv=p=0",
                          str(env.lib / "A/Unknown Album/HD.m4a")],
                         capture_output=True, text=True, check=True).stdout.strip()
    assert out == "96000,24"


def test_alac_and_loose_mp3_moved(env, make_track):
    make_track(env.inbox / "Album/1.m4a", title="Un", artist="A", album="B", track=1)
    make_track(env.inbox / "chanson.mp3", title="Seule", artist="C", album="D", track=3)
    (env.inbox / ".DS_Store").write_bytes(b"x")
    assert env.run("--apply") == 0
    assert files(env.lib) == ["A/B/01 Un.m4a", "C/D/03 Seule.mp3"]
    assert files(env.inbox) == [f"_done/{TODAY}/Album/1.m4a", f"_done/{TODAY}/chanson.mp3"]


@pytest.mark.parametrize("name, maker", [
    ("aac", lambda env, mk: subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc", "-t", "0.1", "-c:a", "aac",
         str(env.inbox / "aac/1.m4a")], check=True)),
    ("wav", lambda env, mk: (env.inbox / "wav/1.wav").write_bytes(b"RIFF")),
    ("sans titre", lambda env, mk: mk(env.inbox / "sans titre/1.flac", artist="A", album="B")),
    ("cpil", lambda env, mk: (
        mk(env.inbox / "cpil/1.flac", title="Un", artist="A", album="B", compilation=True),
        mk(env.inbox / "cpil/2.flac", title="Deux", artist="C", album="B"))),
])
def test_rejected_whole_to_errors(env, make_track, name, maker):
    (env.inbox / name).mkdir()
    maker(env, make_track)
    make_track(env.inbox / name / "bon.flac", title="Bon", artist="Z", album="Y", track=9)
    before = sorted(p.name for p in (env.inbox / name).iterdir())
    assert env.run("--apply") == 2
    assert files(env.lib) == []
    assert sorted(p.name for p in (env.inbox / "_failed" / name).iterdir()) == before
    assert not (env.inbox / "_processing").exists()


def test_no_audio_rejected(env):
    (env.inbox / "notes").mkdir()
    (env.inbox / "notes/lisez-moi.txt").write_text("x")
    (env.inbox / "cover.jpg").write_bytes(JPEG)
    assert env.run("--apply") == 2
    assert files(env.inbox) == ["_failed/cover.jpg", "_failed/notes/lisez-moi.txt"]


def test_already_in_library_rejected(env, make_track):
    make_track(env.lib / "A/B/01 Un.m4a", title="Un", artist="A", album="B", track=1)
    make_track(env.inbox / "Album/1.flac", title="Un", artist="A", album="B", track=1)
    assert env.run("--apply") == 2
    assert files(env.lib) == ["A/B/01 Un.m4a"]
    assert (env.inbox / "_failed/Album/1.flac").exists()


def test_duration_mismatch_rejected(env, make_track, monkeypatch):
    make_track(env.inbox / "Album/1.flac", title="Un", artist="A", album="B", track=1)
    real = convert.probe
    monkeypatch.setattr(convert, "probe", lambda p: (
        real(p)[0], 1.0 if p.suffix == ".flac" else 2.0))
    assert env.run("--apply") == 2
    assert files(env.lib) == []
    assert (env.inbox / "_failed/Album/1.flac").exists()


def test_errors_name_collision(env, make_track):
    (env.inbox / "_failed/Album").mkdir(parents=True)
    (env.inbox / "Album").mkdir()
    (env.inbox / "Album/1.wav").write_bytes(b"x")
    assert env.run("--apply") == 2
    assert (env.inbox / "_failed/Album (2)/1.wav").exists()


def test_busy_item_waits(env, make_track, monkeypatch):
    p = make_track(env.inbox / "Album/1.flac", title="Un", artist="A", album="B", track=1)
    # the copy goes on during the wait
    monkeypatch.setattr(importer.time, "sleep", lambda s: p.open("ab").write(b"x"))
    assert env.run("--settle", "1", "--apply") == 0
    assert p.exists() and files(env.lib) == []


def test_purge_old_done(env, capsys):
    old = env.inbox / "_done/2020-01-01/Album"
    old.mkdir(parents=True)
    (env.inbox / f"_done/{TODAY}").mkdir()
    assert env.run() == 0
    assert old.exists()
    assert env.run("--apply") == 0
    assert not (env.inbox / "_done/2020-01-01").exists()
    assert (env.inbox / f"_done/{TODAY}").exists()


def test_enrich_failure_reported(env, make_track, monkeypatch):
    monkeypatch.setattr(enrich, "enrichers",
                        lambda: [("broken", [sys.executable, "-c", "raise SystemExit(1)"])])
    make_track(env.inbox / "Album/1.flac", title="Un", artist="A", album="B", track=1)
    assert env.run("--apply") == 2
    assert files(env.lib) == ["A/B/01 Un.m4a"]


def test_enrich_stopped_not_a_failure(env, make_track, monkeypatch, capsys):
    monkeypatch.setattr(enrich, "enrichers",
                        lambda: [("stopped", [sys.executable, "-c", "raise SystemExit(4)"])])
    make_track(env.inbox / "Album/1.flac", title="Un", artist="A", album="B", track=1)
    assert env.run("--apply") == 0
    out = capsys.readouterr().out
    assert "STOP     enrichment stopped" in out and "FAILED" not in out


def test_empty_inbox_kept(env):
    assert env.run("--apply") == 0
    assert env.inbox.is_dir()
    assert sorted(p.name for p in env.inbox.iterdir()) == ["_done", "_failed"]


def test_refused_by_organize_shows_why(env, make_track, capsys):
    make_track(env.lib / "A/B/01 Un.m4a", title="Un", artist="A", album="B", track=1)
    make_track(env.inbox / "Album/1.m4a", title="Un", artist="A", album="B", track=1)
    assert env.run() == 2
    out = capsys.readouterr().out
    assert "CONFLICT" in out and "would go to _failed/" in out
    assert env.run("--apply") == 2
    out = capsys.readouterr().out
    assert "CONFLICT" in out and "refused by organize" in out
    assert files(env.inbox) == ["_failed/Album/1.m4a"]
    assert files(env.lib) == ["A/B/01 Un.m4a"]


def test_credits_split_after_filing(env, make_track, capsys):
    base = dict(artist="A", albumartist="A", album="B")
    make_track(env.inbox / "Album/1.flac", title="Un", track=1, composer="Jean/Paul", **base)
    make_track(env.inbox / "Album/2.flac", title="Deux", track=2, composer="Jean; Paul", **base)
    make_track(env.inbox / "Album/3.flac", title="Trois", track=3, composer="Jean, Pierre", **base)
    decisions.record(env.state / decisions.FILE, "Jean/Paul", "split")
    assert env.run("--apply") == 0
    assert MP4(env.lib / "A/B/01 Un.m4a").tags["\xa9wrt"] == ["Jean; Paul"]
    assert MP4(env.lib / "A/B/03 Trois.m4a").tags["\xa9wrt"] == ["Jean, Pierre"]
    assert "REVIEW   Jean, Pierre" in capsys.readouterr().out


def test_names_known_from_earlier_imports(env, make_track):
    make_track(env.lib / "Earth, Wind & Fire/All 'n All/01 T.m4a", title="T", artist="Earth, Wind & Fire",
               albumartist="Earth, Wind & Fire")
    scan.run(env.lib, env.state, print)
    make_track(env.inbox / "Single/1.flac", title="X", artist="Earth, Wind & Fire",
               albumartist="Various Artists", album="X", track=1)
    assert env.run("--apply") == 0
    assert MP4(env.lib / "Various Artists/X/01 X.m4a").tags["\xa9ART"] == ["Earth, Wind & Fire"]
    assert not (env.state / decisions.FILE).exists()


def test_repeated_values_after_filing(env, make_track, capsys):
    make_track(env.inbox / "Album/1.flac", title=["Un", "Un"], artist=["A", "A"], albumartist="A",
               album="B", track=1)
    assert env.run("--apply") == 0
    tags = MP4(env.lib / "A/B/01 Un.m4a").tags
    assert tags["\xa9ART"] == ["A"] and tags["\xa9nam"] == ["Un"]
    assert "REPEAT   artist: 'A; A' → 'A'  A/B/01 Un.m4a" in capsys.readouterr().out


@pytest.mark.parametrize("title", [["Un", "Un (Remix)"], ["Un; Deux"]])
def test_several_titles_refused(env, make_track, capsys, title):
    make_track(env.inbox / "Album/1.flac", title=title, artist="A", albumartist="A", album="B", track=1)
    assert env.run("--apply") == 2
    assert files(env.inbox) == ["_failed/Album/1.flac"] and files(env.lib) == []
    assert 'SKIPPED  (title takes one value, without ";": ' in capsys.readouterr().out


def test_the_title_the_file_is_named_after_kept(env, make_track, capsys):
    make_track(env.inbox / "Album/14 - Voir voler un éléphant.flac", artist="A", albumartist="A",
               album="B", track=14, title=["Les Corbeaux", "Voir voler un éléphant"])
    make_track(env.inbox / "Album/15 - Toujours.flac", title=["Toujours", "Toujours"], artist="A",
               albumartist="A", album="B", track=15)
    assert env.run() == 0
    out = capsys.readouterr().out
    assert ("TITLE    14 - Voir voler un éléphant.flac: 'Les Corbeaux; Voir voler un éléphant'"
            " → 'Voir voler un éléphant', as the file is named") in out
    assert "A/B/14 Voir voler un éléphant.m4a" in out and "TITLE    15" not in out

    assert env.run("--apply") == 0
    assert files(env.lib) == ["A/B/14 Voir voler un éléphant.m4a", "A/B/15 Toujours.m4a"]
    assert MP4(env.lib / "A/B/14 Voir voler un éléphant.m4a").tags["\xa9nam"] == ["Voir voler un éléphant"]


def test_a_linked_track_retitled_leaves_the_original(env, make_track):
    make_track(env.inbox / "Album/01 Un.mp3", title=["Un (Live)", "Un"], artist="A", album="B", track=1)
    assert env.run("--apply") == 0
    assert files(env.lib) == ["A/B/01 Un.mp3"]
    assert fields.read(env.lib / "A/B/01 Un.mp3")["title"] == ["Un"]
    assert fields.read(env.inbox / f"_done/{TODAY}/Album/01 Un.mp3")["title"] == ["Un (Live)", "Un"]


@pytest.mark.parametrize("name, title", [("01 - Trois", ["Un", "Deux"]), ("01 - A_B", ["A/B", "A_B"])])
def test_several_titles_none_or_two_named_refused(env, make_track, name, title):
    make_track(env.inbox / f"Album/{name}.flac", title=title, artist="A", albumartist="A", album="B",
               track=1)
    assert env.run("--apply") == 2
    assert files(env.inbox) == [f"_failed/Album/{name}.flac"]


def test_flac_converted_side_by_side_and_logged_in_order(env, make_track, monkeypatch, capsys):
    d = env.inbox / "Album"
    for i in range(1, 6):
        make_track(d / f"x{i}.flac", artist="A", albumartist="A", album="B", title=f"T{i}", track=i)
    running, most = set(), []
    real = importer.convert

    def slow(src, dst):
        running.add(src)
        most.append(len(running))
        real(src, dst)
        importer.time.sleep(0.05)
        running.discard(src)

    monkeypatch.setattr(importer, "convert", slow)
    monkeypatch.setattr(importer, "cpus", lambda: 3)
    assert env.run("--apply") == 0
    out = capsys.readouterr().out
    assert max(most) > 1
    assert [line.split()[1] for line in out.splitlines() if line.startswith("CONVERT")] == \
        [f"x{i}.flac" for i in range(1, 6)]
    assert files(env.lib) == [f"A/B/0{i} T{i}.m4a" for i in range(1, 6)]


def test_a_failed_conversion_fails_the_item(env, make_track, monkeypatch, capsys):
    flac_album(env, make_track)

    def broken(src, dst):
        raise convert.ConversionError(f"ffmpeg failed on {src.name}")

    monkeypatch.setattr(importer, "convert", broken)
    assert env.run("--apply") == 2
    assert "ERROR    Album: ffmpeg failed on x1.flac" in capsys.readouterr().out
    assert files(env.lib) == [] and not (env.inbox / importer.WORK).exists()
    assert (env.inbox / importer.ERRORS / "Album" / "x1.flac").exists()


def test_a_stop_during_the_conversions_leaves_the_item(env, make_track, monkeypatch, capsys):
    flac_album(env, make_track)
    real = importer.convert

    def then_stop(src, dst):
        real(src, dst)
        importer.STOP.set()

    monkeypatch.setattr(importer, "convert", then_stop)
    monkeypatch.setattr(importer, "cpus", lambda: 1)
    assert env.run("--apply") == 4
    assert "STOP     Album: left in the Inbox for the next pass" in capsys.readouterr().out
    assert files(env.lib) == [] and (env.inbox / "Album" / "x1.flac").exists()
    assert not (env.inbox / importer.WORK).exists()
