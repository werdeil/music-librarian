"""A track converted to MP3 for a download."""
import subprocess

import pytest
from mutagen.id3 import ID3

from music_librarian.media import export, fields, tags

JPEG = b"\xff\xd8\xff\xe0" + b"cover" * 10 + b"\xff\xd9"


def probed(path, entry):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
                          f"stream={entry}", "-of", "default=nk=1:nw=1", str(path)],
                         check=True, capture_output=True, text=True)
    return out.stdout.strip()


@pytest.mark.parametrize("ext", [".m4a", ".flac"])
def test_tags_cover_and_lyrics_kept(make_track, tmp_path, ext):
    src, dst = tmp_path / f"a{ext}", tmp_path / "a.mp3"
    make_track(src, title="Été", artist="A; B", album="C", albumartist="A", track=3, disc=1, disctotal=2)
    fields.write(src, "lyrics", ["la\nla"])
    fields.write(src, "genre", ["Pop", "Rock"])
    fields.write(src, "year", ["2021"])
    tags.write_replaygain(src, -7.1, 0.9)
    before = src.read_bytes()
    export.to_mp3(src, dst, JPEG)
    held = fields.read(dst)
    assert held["title"] == ["Été"] and held["artist"] == ["A; B"]
    assert held["track"] == ["3"] and held["disctotal"] == ["2"]
    assert held["genre"] == ["Pop; Rock"] and held["year"] == ["2021"]
    assert fields.lyrics(dst) == ["la\nla"] and tags.has_replaygain(dst) and tags.read_cover(dst) == JPEG
    assert ID3(dst, translate=False).version == (2, 3, 0) and probed(dst, "bit_rate") == "320000"
    assert src.read_bytes() == before


def test_surround_high_rate_track_converted(tmp_path):
    src = tmp_path / "a.flac"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=96000:cl=5.1", "-t", "1",
                    str(src)], check=True)
    export.to_mp3(src, tmp_path / "a.mp3")
    assert probed(tmp_path / "a.mp3", "channels") == "2"


def test_only_lossless_tracks_are_converted(make_track, tmp_path):
    for ext in (".m4a", ".flac", ".mp3"):
        make_track(tmp_path / f"a{ext}", title="A")
    aac = tmp_path / "aac.m4a"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(tmp_path / "a.flac"), "-c:a", "aac", str(aac)],
                   check=True)
    paths = [tmp_path / "a.m4a", tmp_path / "a.flac", tmp_path / "a.mp3", aac]
    assert [export.is_lossless(p) for p in paths] == [True, True, False, False]


def test_unreadable_track_refused(tmp_path):
    (tmp_path / "a.flac").write_bytes(b"no audio")
    with pytest.raises(export.ExportError):
        export.to_mp3(tmp_path / "a.flac", tmp_path / "a.mp3")
