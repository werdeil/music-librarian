"""media.metadata_cache: snapshots kept between passes, re-read when a file changes."""
# pylint: disable=redefined-outer-name,unused-argument  # pytest fixtures
import json
import os
import re

import pytest
from mutagen.flac import FLAC
from mutagen.id3 import APIC, COMM, ID3, POPM, PRIV, TDOR, TPE1, TRDA, TXXX, TYER, UFID, WOAR
from mutagen.mp4 import MP4, MP4FreeForm

from music_librarian.media import credit_tags, metadata_cache, tags
from music_librarian.media.metadata_cache import MetadataCache

COVER = b"\xff\xd8\xff\xe0 not really a jpeg"


@pytest.fixture
def reads(monkeypatch):
    """The paths read from disk, in order."""
    calls = []
    real = tags.read

    def counting(path):
        calls.append(os.path.basename(os.fsdecode(path)))
        return real(path)

    monkeypatch.setattr(tags, "read", counting)
    return calls


@pytest.mark.parametrize("ext", [".m4a", ".mp3", ".flac"])
def test_snapshot(tmp_path, make_track, ext):
    p = str(make_track(tmp_path / f"01 Titre{ext}", title="Titre", artist="Artiste", album="Album"))
    tags.write_genre(p, "Rock")
    tags.write_lyrics(p, "la la la")
    tags.write_replaygain(p, -3.5, 0.5)
    tags.write_cover(p, COVER)
    snap = tags.read_snapshot(p)
    assert metadata_cache.genres(snap) == ["Rock"]
    assert metadata_cache.metadata(snap)["artist"] == "Artiste"
    assert snap["duration"] == pytest.approx(0.1, abs=0.05)
    assert snap["lyrics"] and snap["replaygain"] and snap["cover"] == tags.cover_hash(COVER)
    assert "lyrics" not in snap["tags"]


def test_snapshot_of_freeform_atoms(tmp_path, make_track):
    p = str(make_track(tmp_path / "01.m4a", artist="Artiste"))
    f = MP4(p)
    for name, value in (("ORIGINALDATE", "1973-03-01"), ("MusicBrainz Album Id", "abc"),
                        ("ARTIST", "Autre"), ("RECORDINGDATE", "")):
        f["----:com.apple.iTunes:" + name] = [MP4FreeForm(value.encode())]
    f["----:com.apple.iTunes:BINARY"] = [MP4FreeForm(b"\xff\xfe")]
    f.save()
    found = tags.read_snapshot(p)["tags"]
    assert found["originaldate"] == ["1973-03-01"] and found["musicbrainz_albumid"] == ["abc"]
    assert found["artist"] == ["Artiste"]
    assert not {"musicbrainz album id", "recordingdate", "binary"} & set(found)


@pytest.mark.parametrize("version", [3, 4])
def test_snapshot_of_txxx_frames(tmp_path, make_track, version):
    p = str(make_track(tmp_path / "01.mp3", artist="Artiste"))
    t = ID3(p)
    for frame in (TDOR(encoding=3, text="1973"), TYER(encoding=3, text="2011"),
                  TRDA(encoding=3, text="1972-06-10"),
                  TXXX(encoding=3, desc="ORIGINALDATE", text="1973-03-01"),
                  TXXX(encoding=3, desc="MusicBrainz Album Id", text="abc"),
                  TXXX(encoding=3, desc="ARTIST", text="Autre"), TPE1(encoding=3, text="Artiste")):
        t.add(frame)
    t.save(p, v2_version=version)
    found = tags.read_snapshot(p)["tags"]
    assert found["originaldate"] == ["1973", "1973-03-01"] and found["musicbrainz_albumid"] == ["abc"]
    assert found["artist"] == ["Artiste"] and "musicbrainz album id" not in found
    assert found.get("trda") == (["1972-06-10"] if version == 3 else None)


def test_bare_and_unreadable(tmp_path, make_track):
    bare = tags.read_snapshot(str(make_track(tmp_path / "01.flac")))
    assert "genre" not in bare["tags"] and bare["cover"] is None
    assert not bare["lyrics"] and not bare["replaygain"]
    junk = tmp_path / "02.m4a"
    junk.write_bytes(b"not audio")
    assert tags.read_snapshot(str(junk)) is None
    assert metadata_cache.genres(None) == [] and metadata_cache.metadata(None) is None


def test_read_once_until_changed(tmp_path, make_track, reads):
    p = make_track(tmp_path / "Album" / "01.m4a", title="Titre")
    for _ in range(2):
        with MetadataCache(tmp_path / "state") as cache:
            assert metadata_cache.metadata(cache.snapshot(p))["title"] == "Titre"
    assert reads == ["01.m4a"]
    tags.write_genre(str(p), "Rock")
    with MetadataCache(tmp_path / "state") as cache:
        assert metadata_cache.genres(cache.snapshot(p)) == ["Rock"]
    assert reads == ["01.m4a", "01.m4a"]


def test_restored_mtime_still_re_read(tmp_path, make_track, reads):
    p = make_track(tmp_path / "01.flac", title="Titre")
    st = os.stat(p)
    with MetadataCache(tmp_path / "state") as cache:
        cache.snapshot(p)
        tags.write_genre(str(p), "Rock")
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
        assert os.stat(p).st_size == st.st_size
        assert metadata_cache.genres(cache.snapshot(p)) == ["Rock"]


def test_version_bump_re_reads(tmp_path, make_track, reads, monkeypatch):
    p = make_track(tmp_path / "01.m4a")
    with MetadataCache(tmp_path / "state") as cache:
        cache.snapshot(p)
    monkeypatch.setattr(metadata_cache, "VERSION", metadata_cache.VERSION + 1)
    with MetadataCache(tmp_path / "state") as cache:
        cache.snapshot(p)
    assert len(reads) == 2


def test_non_utf8_name(tmp_path, make_track, reads):
    p = make_track(os.fsencode(tmp_path) + b"/Caf\xe9.m4a", title="Titre")
    for _ in range(2):
        with MetadataCache(tmp_path / "state") as cache:
            assert metadata_cache.metadata(cache.snapshot(p))["title"] == "Titre"
    assert len(reads) == 1


def test_prune(tmp_path, make_track, reads):
    root = tmp_path / "Musique"
    kept, gone = make_track(root / "A" / "01.m4a"), make_track(root / "B" / "01.m4a")
    outside = make_track(tmp_path / "Other" / "01.m4a")
    with MetadataCache(tmp_path / "state") as cache:
        for p in (kept, gone, outside):
            cache.snapshot(p)
        assert cache.prune(root, [kept]) == 1
    with MetadataCache(tmp_path / "state") as cache:
        for p in (kept, gone, outside):
            cache.snapshot(p)
    assert len(reads) == 4


def test_credits_of_a_snapshot(make_track, tmp_path):
    for ext in (".m4a", ".mp3", ".flac"):
        p = make_track(tmp_path / f"t{ext}", title="T", artist="A", albumartist="AA", composer="C")
        assert credit_tags.from_snapshot(tags.read_snapshot(p)) == credit_tags.read(p)


def test_snapshot_measures_the_embedded_cover(tmp_path, make_track, image):
    p = make_track(tmp_path / "01.flac", cover=image("c.jpg", 640, 480))
    measured = tags.read_snapshot(str(p))["artwork"]
    assert (measured["format"], measured["width"], measured["height"]) == ("jpeg", 640, 480)
    assert measured["bytes"] == len(tags.read_cover(str(p)))
    assert tags.read_snapshot(str(make_track(tmp_path / "02.flac")))["artwork"] is None


def test_snapshot_of_an_older_version_read_again(tmp_path, make_track, reads):
    state = tmp_path / "state"
    p = make_track(tmp_path / "01.flac", cover=COVER)
    with MetadataCache(state) as cache:
        old = {**cache.snapshot(p)}
        del old["artwork"]
        cache.db.execute("UPDATE files SET version = ?, snapshot = ?",
                         (metadata_cache.VERSION - 1, json.dumps(old)))
    with MetadataCache(state) as cache:
        assert [snap.get("artwork") for _, snap in cache.cached(tmp_path)] == [None]
        assert cache.snapshot(p)["artwork"]["bytes"] == len(COVER)
    assert reads == ["01.flac", "01.flac"]


def test_read_back(tmp_path, make_track, reads):
    root, state = tmp_path / "Musique", tmp_path / "state"
    written, kept, edited, out = (make_track(root / f"A/0{i}.m4a", title="T") for i in range(1, 5))
    with MetadataCache(state) as cache:
        for p in (written, kept, edited, out):
            cache.snapshot(p)
    tags.write_genre(str(written), "Rock")
    moves = [(kept, root / "B/02.m4a"), (edited, root / "B/03.m4a"), (out, tmp_path / "Inbox/04.m4a")]
    for src, dst in moves:
        dst.parent.mkdir(exist_ok=True)
        src.rename(dst)
    tags.write_genre(str(root / "B/03.m4a"), "Jazz")
    (root / "B/folder.jpg").write_bytes(b"jpg")
    reads.clear()
    metadata_cache.read_back(state, [written, root / "B/folder.jpg"],
                             [*moves, (root / "A/folder.jpg", root / "B/folder.jpg")], root)
    assert reads == ["03.m4a", "01.m4a"]
    with MetadataCache(state) as cache:
        held = {os.path.relpath(p, root): metadata_cache.genres(snap) for p, snap in cache.cached(tmp_path)}
        assert held == {"A/01.m4a": ["Rock"], "B/02.m4a": [], "B/03.m4a": ["Jazz"]}
        cache.snapshot(root / "B/02.m4a")
        assert "\xa9nam" in cache.tag_names(root / "B/02.m4a") and cache.tag_names(kept) is None
    assert reads == ["03.m4a", "01.m4a"]


def test_tag_names_of_each_format(tmp_path, make_track):
    m4a, mp3, flac = (make_track(tmp_path / f"01{ext}", title="T") for ext in (".m4a", ".mp3", ".flac"))
    f = MP4(m4a)
    for name in ("MusicBrainz Album Id", "MUSICBRAINZ_ALBUMID"):
        f["----:com.apple.iTunes:" + name] = [MP4FreeForm(b"abc")]
    f["apID"] = ["someone@example.com"]
    f.save()
    t = ID3(mp3)
    for frame in (TXXX(encoding=3, desc="MusicBrainz Album Id", text="abc"),
                  UFID(owner="http://musicbrainz.org", data=b"abc"),
                  COMM(encoding=3, lang="eng", desc="iTunNORM", text=" 0000"),
                  PRIV(owner="AverageLevel", data=b"{\x1e\x00\x00"),
                  POPM(email="rater@example.com", rating=196),
                  WOAR(url="https://example.com/artist"), APIC(encoding=3, desc="", data=b"jpeg")):
        t.add(frame)
    t.save(mp3)
    f = FLAC(flac)
    f["MUSICBRAINZ_ALBUMID"] = "abc"
    f.save()
    with MetadataCache(tmp_path / "state") as cache:
        snaps = {p: cache.snapshot(p) for p in (m4a, mp3, flac)}
        names = {p: cache.tag_names(p) for p in (m4a, mp3, flac)}
    assert {"\xa9nam", "apID", "----:com.apple.iTunes:MusicBrainz Album Id",
            "----:com.apple.iTunes:MUSICBRAINZ_ALBUMID"} <= set(names[m4a])
    assert {"TIT2", "TXXX:MusicBrainz Album Id", "UFID:http://musicbrainz.org", "COMM:iTunNORM:eng",
            "PRIV:AverageLevel", "POPM", "WOAR", "APIC:"} <= set(names[mp3])
    assert {"title", "musicbrainz_albumid"} <= set(names[flac])
    assert all(n == sorted(set(n)) for n in names.values())
    assert not re.search(r"example\.com|\\u001e", json.dumps(list(names.values())))
    assert "apID" not in json.dumps(list(snaps.values()))


def test_names_read_again_with_their_snapshot(tmp_path, make_track, reads):
    state, p = tmp_path / "state", make_track(tmp_path / "01.m4a", title="T")
    junk = tmp_path / "02.m4a"
    junk.write_bytes(b"not audio")
    for _ in range(2):
        with MetadataCache(state) as cache:
            cache.snapshot(p)
            assert cache.snapshot(junk) is None and cache.tag_names(junk) is None
    assert reads == ["01.m4a", "02.m4a"]
    with MetadataCache(state) as cache:
        cache.db.execute("DELETE FROM tag_names")
        assert cache.tag_names(p) is None
        cache.snapshot(p)
        assert "\xa9nam" in cache.tag_names(p)
    assert reads == ["01.m4a", "02.m4a", "01.m4a"]


def test_an_older_version_still_writes_its_rows(tmp_path, make_track, reads):
    state, p = tmp_path / "state", make_track(tmp_path / "01.m4a", title="T")
    with MetadataCache(state) as cache:
        cache.snapshot(p)
    tags.write_genre(str(p), "Rock")
    st = os.stat(p)
    with MetadataCache(state) as cache:   # as a version without tag_names writes what it read
        cache.db.execute("INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?, ?, ?)",
                         (os.fsencode(os.path.abspath(p)), st.st_mtime_ns, st.st_ctime_ns, st.st_size,
                          metadata_cache.VERSION, json.dumps(tags.read_snapshot(str(p)))))
        assert cache.tag_names(p) is None
        assert metadata_cache.genres(cache.snapshot(p)) == ["Rock"]
        assert "\xa9gen" in cache.tag_names(p)
    assert reads == ["01.m4a", "01.m4a", "01.m4a"]
