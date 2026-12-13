"""The tag fields the library reads and rewrites, in each format it holds (MP4, MP3, FLAC).

read() gives {field: [values]}, numbers as text ("3"); write() replaces one field's values,
[] removing it. A track or disc number and its total share one tag in MP4 (trkn, disk) and
MP3 (TRCK, TPOS "3/12"): writing one keeps the other. The lyrics and the ReplayGain are fields
too, read apart (lyrics(), replaygain(), read_field()) as read() leaves them out: the lyrics one
text, its lines joined by "\n"; the ReplayGain one "NAME=value" per REPLAYGAIN_* tag, written
back only as read, so that removing them can be undone. The dates other than the year (DATES) are
read and written back the same way, as tags.other_dates() names them, and so are the tags other tools
leave (FOREIGN), as tags.foreign_tags() names them.
"""
from mutagen import File as MFile
from mutagen.flac import FLAC
from mutagen.id3 import COMM, TXXX, Frames
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, MP4FreeForm

from music_librarian.core.log import count
from music_librarian.media import tags as media_tags

FIELDS = ("title", "artist", "albumartist", "album", "track", "tracktotal", "disc", "disctotal",
          "discsubtitle", "grouping", "year", "genre", "composer", "compilation", "releasetype", "comment",
          "discogs_release", "albumartist_mbid", "artist_mbid")
LYRICS = "lyrics"
REPLAYGAIN = "replaygain"
DATES = "dates"
FOREIGN = "foreign"
LENGTH = "length"
NUMBERS = ("track", "tracktotal", "disc", "disctotal")
PAIRS = {"track": ("track", 0), "tracktotal": ("track", 1), "disc": ("disc", 0), "disctotal": ("disc", 1)}

MB = "----:com.apple.iTunes:MusicBrainz "
MP4_KEYS = {"title": "\xa9nam", "artist": "\xa9ART", "albumartist": "aART", "album": "\xa9alb",
            "year": "\xa9day", "genre": "\xa9gen", "composer": "\xa9wrt",
            "discsubtitle": "----:com.apple.iTunes:DISCSUBTITLE", "grouping": "\xa9grp",
            "comment": "\xa9cmt", "releasetype": "----:com.apple.iTunes:RELEASETYPE",
            "discogs_release": "----:com.apple.iTunes:DISCOGS_RELEASE_ID",
            "albumartist_mbid": MB + "Album Artist Id", "artist_mbid": MB + "Artist Id"}
MP4_PAIRS = {"track": "trkn", "disc": "disk"}
MP3_KEYS = {"title": "TIT2", "artist": "TPE1", "albumartist": "TPE2", "album": "TALB",
            "year": "TDRC", "genre": "TCON", "composer": "TCOM", "compilation": "TCMP",
            "discsubtitle": "TSST", "grouping": "GRP1", "comment": "COMM", "releasetype": "TXXX:RELEASETYPE",
            "discogs_release": "TXXX:DISCOGS_RELEASE_ID",
            "albumartist_mbid": "TXXX:MusicBrainz Album Artist Id",
            "artist_mbid": "TXXX:MusicBrainz Artist Id"}
MP3_PAIRS = {"track": "TRCK", "disc": "TPOS"}
# the first name is the one written; the others are read, and removed on a write
FLAC_KEYS = {"title": ("title",), "artist": ("artist",), "albumartist": ("albumartist", "album artist"),
             "album": ("album",), "track": ("tracknumber",), "tracktotal": ("tracktotal", "totaltracks"),
             "disc": ("discnumber",), "disctotal": ("disctotal", "totaldiscs"),
             "discsubtitle": ("discsubtitle", "setsubtitle"), "grouping": ("grouping",),
             "year": ("date", "year"),
             "genre": ("genre",), "composer": ("composer",), "compilation": ("compilation",),
             "comment": ("comment",), "releasetype": ("releasetype",),
             "discogs_release": ("discogs_release_id",),
             "albumartist_mbid": ("musicbrainz_albumartistid",),
             "artist_mbid": ("musicbrainz_artistid",)}


class FieldError(Exception):
    """A format the fields are not handled in, or a value that does not fit the field."""


def _text(values):
    out = [v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v) for v in values]
    return [v for v in (s.strip() for s in out) if v]


def _number(value):
    return [str(value)] if value else []


def _split_pair(text):
    """'3/12' -> ('3', '12'); '3' -> ('3', '')."""
    first, _, second = (text or "").partition("/")
    return first.strip(), second.strip()


def _open(path):
    f = MFile(path)
    if not isinstance(f, (MP4, MP3, FLAC)):
        raise FieldError("format not handled")
    return f


def read(path):
    """{field: [values]} for every field of FIELDS. Raises FieldError for a format not handled."""
    return _values(_open(path))


def read_all(path):
    """read() with LYRICS and REPLAYGAIN as lyrics() and replaygain() give them, [] when they
    cannot be read, and LENGTH the audio's length in seconds or None, the file opened once.
    Raises FieldError for a format not handled."""
    f = _open(path)
    out = _values(f)
    out[LENGTH] = getattr(getattr(f, "info", None), "length", None)
    for name, value in ((LYRICS, lambda: [media_tags.lyrics_of(f) or ""]),
                        (REPLAYGAIN, lambda: [f"{k}={v}" for k, v in media_tags.replaygain_of(f)])):
        try:
            out[name] = check(name, value())
        except Exception:
            out[name] = []
    return out


def _values(f):
    t = f.tags
    if t is None:
        return {name: [] for name in FIELDS}
    if isinstance(f, MP4):
        out = {name: _text(v for k in _mp4_keys(t, key) for v in t[k]) for name, key in MP4_KEYS.items()}
        for name, (pair, index) in PAIRS.items():
            out[name] = _number((t.get(MP4_PAIRS[pair]) or [(0, 0)])[0][index])
        cpil = t.get("cpil")
        out["compilation"] = ["1"] if (cpil[0] if isinstance(cpil, list) and cpil else cpil) else []
    elif isinstance(f, MP3):
        out = {}
        for name, key in MP3_KEYS.items():
            if key == "COMM":
                out[name] = _text(v for frame in _comments(t) for v in frame.text)
                continue
            frames = _txxx(t, key) if key.startswith("TXXX:") else [t[key]] if key in t else []
            out[name] = _text(v for frame in frames for v in (frame.genres if key == "TCON" else frame.text))
        out["compilation"] = ["1"] if out["compilation"] == ["1"] else []
        for name, (pair, index) in PAIRS.items():
            frame = t.get(MP3_PAIRS[pair])
            out[name] = _number(_split_pair(str(frame.text[0]) if frame else "")[index])
    else:
        out = {name: _text(v for key in keys for v in t.get(key, [])) for name, keys in FLAC_KEYS.items()}
        for name, total in (("track", "tracktotal"), ("disc", "disctotal")):
            number, embedded = _split_pair(out[name][0] if out[name] else "")
            out[name] = _number(number)
            out[total] = out[total] or _number(embedded)
        out["compilation"] = ["1"] if out["compilation"] == ["1"] else []
    return out


def _mp4_keys(t, key):
    """The keys of `t` standing for `key`: a freeform atom's name in any case, as Lyrion reads it."""
    if not key.startswith("----:"):
        return [key] if key in t else []
    return [k for k in t.keys() if k.lower() == key.lower()]


def _txxx(t, key):
    """The TXXX frames of `t` standing for `key` (TXXX:<desc>), the description in any case."""
    desc = key[len("TXXX:"):].lower()
    return [frame for frame in t.getall("TXXX") if frame.desc.lower() == desc]


def _comments(t):
    return [frame for frame in t.getall("COMM") if not frame.desc]


def lyrics(path):
    """The lyrics of the file at `path` as check() gives them: [text] or []."""
    return check(LYRICS, [media_tags.read_lyrics(path) or ""])


def replaygain(path):
    """The REPLAYGAIN_* tags of the file at `path` as check() gives them: ["NAME=value"], by name."""
    _open(path)
    return check(REPLAYGAIN, [f"{name}={value}" for name, value in media_tags.read_replaygain(path)])


def read_field(path, field):
    """The values of one field of the file at `path`, the lyrics and the ReplayGain included."""
    if field == LYRICS:
        return lyrics(path)
    if field == DATES:
        return other_dates(path)
    if field == FOREIGN:
        return foreign(path)
    return replaygain(path) if field == REPLAYGAIN else read(path)[field]


def other_dates(path):
    """The dates of the file at `path` other than the year, as tags.other_dates() gives them."""
    _open(path)
    try:
        return media_tags.other_dates(path)
    except media_tags.DateTagError as e:
        raise FieldError(str(e)) from None


def foreign(path):
    """The tags of the file at `path` that other tools leave, as tags.foreign_tags() gives them."""
    _open(path)
    try:
        return media_tags.foreign_tags(path)
    except media_tags.ForeignTagError as e:
        raise FieldError(str(e)) from None


def track_gain(values):
    """The track gain among replaygain() values ("-7.12 dB"), or None."""
    return next((v.partition("=")[2] for v in values
                 if v.partition("=")[0].lower() == "replaygain_track_gain"), None)


def brief(field, values):
    """The values as a log line shows them: the lyrics by their number of lines, the ReplayGain
    by its track gain."""
    if field == LYRICS and values:
        return count(len(values[0].split("\n")), "line")
    if field == REPLAYGAIN and values:
        gain = track_gain(values)
        return f"track gain {gain}" if gain else count(len(values), "tag")
    if field == FOREIGN and values:
        return count(len(values), "tag")
    return "; ".join(values) or "(none)"


def _lyrics_text(text):
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(line.rstrip() for line in lines).strip()


def check(field, values):
    """The values as they are written: a number field takes one integer of 1 or more, the
    compilation flag ["1"] or [], the release type lower-case values, the lyrics one text, the
    ReplayGain only the "NAME=value" tags replaygain() reads. Raises FieldError."""
    if field == LYRICS:
        text = _lyrics_text("\n".join(values))
        return [text] if text else []
    if field == REPLAYGAIN:
        return _replaygain_tags(values)
    if field == DATES:
        return _named_values(field, values)
    if field == FOREIGN:   # kept as read, spaces included: undo writes them back as they were
        values = [v for v in values if v.strip()]
        for v in values:
            _check_named(field, v)
        return values
    if field not in FIELDS:
        raise FieldError(f"unknown field {field!r}")
    values = [v.strip() for v in values if v.strip()]
    if field in NUMBERS:
        if len(values) > 1 or (values and not (values[0].isdigit() and int(values[0]) >= 1)):
            raise FieldError(f"{field} takes a number of 1 or more: {values[0]!r}")
        return [str(int(values[0]))] if values else []
    if field == "compilation":
        flag = values[0].lower() if values else ""
        if flag not in ("", "0", "1", "yes", "no", "true", "false"):
            raise FieldError(f"compilation takes 1 or 0: {values[0]!r}")
        return ["1"] if flag in ("1", "yes", "true") else []
    if field == "releasetype":
        return [v.lower() for v in values]
    return values


def _named_values(field, values):
    values = [v.strip() for v in values if v.strip()]
    for v in values:
        _check_named(field, v)
    return sorted(values, key=str.lower)


def _check_named(field, value):
    if not value.partition("=")[1]:
        raise FieldError(f"{field} takes NAME=value: {value!r}")


def _replaygain_tags(values):
    values = [v.strip() for v in values if v.strip()]
    for v in values:
        name, sep, _ = v.partition("=")
        if not sep or not name.lower().startswith("replaygain_"):
            raise FieldError(f"replaygain can only be removed: {v!r}")
    return sorted(values, key=str.lower)


def write(path, field, values):
    """Replace the values of `field` in the file at `path`; [] removes it. Raises FieldError."""
    values = check(field, values)
    if field == LYRICS:
        if values:
            media_tags.write_lyrics(path, values[0])
        else:
            media_tags.clear_lyrics(path)
        return
    if field == REPLAYGAIN:
        _open(path)
        try:
            media_tags.replace_replaygain(path, [tuple(v.split("=", 1)) for v in values])
        except media_tags.ReplayGainTagError as e:
            raise FieldError(str(e)) from None
        return
    if field == DATES:
        _open(path)
        try:
            media_tags.replace_other_dates(path, [tuple(v.split("=", 1)) for v in values])
        except media_tags.DateTagError as e:
            raise FieldError(str(e)) from None
        return
    if field == FOREIGN:
        _open(path)
        try:
            media_tags.replace_foreign(path, [tuple(v.split("=", 1)) for v in values])
        except media_tags.ForeignTagError as e:
            raise FieldError(str(e)) from None
        return
    f = _open(path)
    if f.tags is None:
        f.add_tags()
    t = f.tags
    if isinstance(f, MP4):
        _write_mp4(t, field, values)
    elif isinstance(f, MP3):
        _write_mp3(t, field, values)
    else:
        _write_flac(t, field, values)
    f.save()


def _write_mp4(t, field, values):
    if field in PAIRS:
        pair, index = PAIRS[field]
        key = MP4_PAIRS[pair]
        current = list((t.get(key) or [(0, 0)])[0])
        current[index] = int(values[0]) if values else 0
        if any(current):
            t[key] = [tuple(current)]
        else:
            t.pop(key, None)
        return
    if field == "compilation":
        if values:
            t["cpil"] = True
        else:
            t.pop("cpil", None)
        return
    key = MP4_KEYS[field]
    if field == "genre":
        t.pop("gnre", None)
    for k in _mp4_keys(t, key):
        del t[k]
    if not values:
        return
    if key.startswith("----:"):
        t[key] = [MP4FreeForm(v.encode()) for v in values]
    else:
        t[key] = values


def _write_mp3(t, field, values):
    if field in PAIRS:
        pair, index = PAIRS[field]
        key = MP3_PAIRS[pair]
        frame = t.get(key)
        current = list(_split_pair(str(frame.text[0]) if frame else ""))
        current[index] = values[0] if values else ""
        t.delall(key)
        if current[0] or current[1]:
            text = f"{current[0]}/{current[1]}" if current[1] else current[0]
            t.add(Frames[key](encoding=3, text=[text]))
        return
    key = MP3_KEYS[field]
    if key == "COMM":
        for frame in _comments(t):
            del t[frame.HashKey]
        if values:
            t.add(COMM(encoding=3, lang="eng", desc="", text=values))
        return
    t.delall(key)
    for frame in _txxx(t, key) if key.startswith("TXXX:") else ():
        del t[frame.HashKey]
    if not values:
        return
    if key.startswith("TXXX:"):
        t.add(TXXX(encoding=3, desc=key[len("TXXX:"):], text=values))
    else:
        t.add(Frames[key](encoding=3, text=values))


def _write_flac(t, field, values):
    if field in PAIRS:
        number_key = FLAC_KEYS[PAIRS[field][0]][0]
        total_keys = FLAC_KEYS[f"{PAIRS[field][0]}total"]
        number, embedded = _split_pair((t.get(number_key) or [""])[0])
        if embedded:   # a "3/12" total moves to its own tag, so the two never disagree
            if not any(t.get(k) for k in total_keys):
                t[total_keys[0]] = [embedded]
            t[number_key] = [number]
    keys = FLAC_KEYS[field]
    for key in keys:
        if key in t:
            del t[key]
    if values:
        t[keys[0]] = values
