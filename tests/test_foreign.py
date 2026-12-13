"""foreign: the tags other tools leave, removed."""
# pylint: disable=redefined-outer-name  # pytest fixtures
import pytest
from mutagen.flac import FLAC
from mutagen.id3 import COMM, ID3, TSOP, TXXX, UFID
from mutagen.mp4 import MP4, AtomDataType, MP4FreeForm

from music_librarian import foreign, scan
from music_librarian.core.lock import EXIT_STOPPED, STOP
from music_librarian.core.log import Log
from music_librarian.media import credit_tags, fields, tags
from music_librarian.media.metadata_cache import MetadataCache
from music_librarian.organize.undo import undo
from music_librarian.split.library import CreditOptions

FREEFORM = "----:com.apple.iTunes:"
ENCODING_PARAMS = b"vers\x00\x00\x00\x01acbf\x00\x00\x00\x01brat\x00\x01\xf4\x00"


@pytest.mark.parametrize("name, removed", [
    (FREEFORM + "MusicBrainz Album Id", True), (FREEFORM + "MUSICBRAINZ_ALBUMID", True),
    ("TXXX:MusicBrainz Artist Id", True), ("musicbrainz_albumid", True),
    ("UFID:http://musicbrainz.org", True),
    (FREEFORM + "Acoustid Id", True), ("acoustid_fingerprint", True), (FREEFORM + "MusicIP PUID", True),
    (FREEFORM + "iTunes_CDDB_1", True), ("COMM:iTunNORM:eng", True), (FREEFORM + "Encoding Params", True),
    ("apID", True), ("cnID", True),
    ("soar", True), ("soaa", True), ("soal", True), ("sonm", True), ("soco", True), ("TSOP", True),
    ("TSO2", True), ("TSOA", True), ("TSOT", True), ("TSOC", True), ("artistsort", True),
    ("albumartistsort", True), ("TXXX:ALBUMARTISTSORT", True), (FREEFORM + "ARTISTSORT", True),
    ("\xa9ART", False), ("TPE1", False), ("artist", False),
    (FREEFORM + "iTunSMPB", False), ("COMM:iTunPGAP:eng", False), ("pgap", False), ("cpil", False),
    (FREEFORM + "DISCOGS_RELEASE_ID", False), (FREEFORM + "BARCODE", False), ("TXXX:ASIN", False),
    (FREEFORM + "replaygain_track_gain", False), ("COMM::eng", False), ("\xa9too", False), ("apid", False),
    ("UFID:http://www.cddb.com/id3/taginfo1.html", False),
])
def test_is_foreign(name, removed):
    assert tags.is_foreign(name) is removed


@pytest.fixture
def lib(tmp_path, make_track):
    root = tmp_path / "Music"
    m4a = make_track(root / "A/B/01 Un.m4a", title="Un", artist="A", album="B", track=1)
    f = MP4(m4a)
    f[FREEFORM + "MusicBrainz Album Id"] = [MP4FreeForm(b"r1")]
    f[FREEFORM + "iTunNORM"] = [MP4FreeForm(b" 0000081A 00000880 ")]
    f[FREEFORM + "Encoding Params"] = [MP4FreeForm(ENCODING_PARAMS, dataformat=AtomDataType.IMPLICIT)]
    f[FREEFORM + "iTunSMPB"] = [MP4FreeForm(b" 00000000 00000840")]
    f[FREEFORM + "BARCODE"] = [MP4FreeForm(b"123")]
    f["apID"], f["cnID"] = ["someone@example.com"], [123456]
    f["soar"] = ["Chedid, Matthieu"]
    f.save()
    mp3 = make_track(root / "A/B/02 Deux.mp3", title="Deux", artist="A", album="B", track=2)
    t = ID3(mp3)
    for frame in (TXXX(encoding=3, desc="MusicBrainz Album Id", text="r1"),
                  TXXX(encoding=3, desc="DISCOGS_RELEASE_ID", text="42"),
                  UFID(owner="http://musicbrainz.org", data=b"t2"),
                  COMM(encoding=3, lang="eng", desc="iTunNORM", text=" 00000100"),
                  COMM(encoding=3, lang="eng", desc="iTunPGAP", text="0"),
                  TSOP(encoding=3, text="A, The")):
        t.add(frame)
    t.save(mp3)
    make_track(root / "A/B/03 Trois.flac", title="Trois", artist="A", album="B", track=3,
               extra={"musicbrainz_albumid": "r1", "acoustid_id": "a3", "barcode": "123",
                      "artistsort": "A"})
    make_track(root / "A/C/01 Rien.m4a", title="Rien", artist="A", album="C", track=1)
    scan.run(root, tmp_path / "state", Log())
    return root


def run(lib, tmp_path, log, apply=False):
    return foreign.foreign_pass(CreditOptions(root=lib, apply=apply, state_dir=tmp_path / "state"), log)


def held(lib):
    return {p.name: fields.read_field(p, fields.FOREIGN) for p in sorted(lib.rglob("*.*"))}


def test_dry_run_reads_the_cache_only(lib, tmp_path, monkeypatch):
    before = held(lib)
    monkeypatch.setattr(tags, "read", lambda path: pytest.fail(f"{path} read"))
    lines = []
    assert run(lib, tmp_path, lines.append) == 0
    out = "\n".join(lines)
    assert ("FOREIGN  3 tracks: acoustid_id, apID, artistsort, cnID, Encoding Params, iTunNORM, "
            "MusicBrainz Album Id, musicbrainz_albumid, soar, TSOP, UFID:http://musicbrainz.org  A/B") in out
    assert "A/C" not in out
    assert "tracks to clean: 3" in out and "tags to remove: 13" in out
    assert held(lib) == before
    assert not (tmp_path / "state/journal").exists()


def test_apply_then_undo(lib, tmp_path):
    before = held(lib)
    assert before["01 Un.m4a"] == [
        FREEFORM + "Encoding Params@0=" + ENCODING_PARAMS.hex(), FREEFORM + "MusicBrainz Album Id=r1",
        FREEFORM + "iTunNORM= 0000081A 00000880 ", "apID=someone@example.com", "cnID=123456",
        "soar=Chedid, Matthieu"]
    assert before["02 Deux.mp3"] == ["COMM:iTunNORM:eng= 00000100", "TSOP=A, The",
                                     "TXXX:MusicBrainz Album Id=r1", "UFID:http://musicbrainz.org=t2"]
    assert run(lib, tmp_path, lambda _line: None, apply=True) == 0
    assert all(values == [] for values in held(lib).values())
    m4a = MP4(lib / "A/B/01 Un.m4a").tags
    assert FREEFORM + "iTunSMPB" in m4a and FREEFORM + "BARCODE" in m4a
    assert {"TXXX:DISCOGS_RELEASE_ID", "COMM:iTunPGAP:eng"} <= set(ID3(lib / "A/B/02 Deux.mp3").keys())
    assert FLAC(lib / "A/B/03 Trois.flac")["barcode"] == ["123"]
    assert MP4(lib / "A/B/01 Un.m4a")["\xa9ART"] == ["A"]
    assert ID3(lib / "A/B/02 Deux.mp3")["TPE1"].text == ["A"]
    with MetadataCache(tmp_path / "state") as cache:
        assert not [n for p in lib.rglob("*.*") for n in cache.tag_names(p) if tags.is_foreign(n)]
    lines = []
    assert run(lib, tmp_path, lines.append) == 0
    assert "FOREIGN " not in "\n".join(lines)

    [journal] = (tmp_path / "state/journal").iterdir()
    args = type("Args", (), {"undo": str(journal), "apply": True})()
    undo(args, lib, tmp_path / "state", Log())
    assert held(lib) == before
    assert MP4(lib / "A/B/01 Un.m4a")[FREEFORM + "Encoding Params"][0].dataformat == AtomDataType.IMPLICIT


def test_a_tag_that_is_not_foreign_refused(lib):
    with pytest.raises(fields.FieldError, match="not a foreign tag"):
        fields.write(lib / "A/B/01 Un.m4a", fields.FOREIGN, [FREEFORM + "BARCODE=1"])


def foreign_in_cache(lib, tmp_path):
    with MetadataCache(tmp_path / "state") as cache:
        return {p.name: any(map(tags.is_foreign, cache.tag_names(p))) for p in sorted(lib.rglob("*.*"))}


def test_progress_while_rewriting(lib, tmp_path, monkeypatch):
    monkeypatch.setattr(credit_tags, "PROGRESS_EVERY", 2)
    lines = []
    assert run(lib, tmp_path, lines.append, apply=True) == 0
    assert [line for line in lines if line.startswith("PROGRESS")] == \
        ["PROGRESS 2/3 tags rewritten, under a minute spent, under a minute left"]


def test_a_stop_reads_back_what_was_written(lib, tmp_path, monkeypatch):
    real = fields.write
    monkeypatch.setattr(fields, "write", lambda *args: real(*args) or STOP.set())
    assert run(lib, tmp_path, Log(), apply=True) == EXIT_STOPPED
    assert sum(bool(values) for values in held(lib).values()) == 2
    assert foreign_in_cache(lib, tmp_path) == {name: bool(values) for name, values in held(lib).items()}
