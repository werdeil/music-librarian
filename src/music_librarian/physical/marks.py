"""The PHYSICAL word of a comment, and the dashboard's answers about the doubtful releases, kept
in physical.json in the state folder: {"answers": {pair key: true or false}} whether a release
only close to an album is that album, {"links": {release id: folder, or "" for none}} the album a
release no album matched is."""
import json
import os
import re
import threading
from pathlib import Path

from music_librarian.physical.matching import album_key, pair_key

FILE = "physical.json"
MARKER = "PHYSICAL"
WORD = re.compile(rf"(?<!\S){MARKER}(?!\S)")
KINDS = {"answers": bool, "links": str}
LOCK = threading.Lock()


def marked(values):
    """Whether the comment values hold the marker."""
    return any(WORD.search(v) for v in values)


def with_marker(values):
    if marked(values):
        return list(values)
    return [f"{values[0]} {MARKER}", *values[1:]] if values else [MARKER]


def without_marker(values):
    out = (re.sub(rf"[ \t]?{WORD.pattern}", "", v).strip() for v in values)
    return [v for v in out if v]


def load(state_dir: Path):
    """{name of KINDS: {key: value}}, each empty without a file."""
    try:
        found = json.loads((Path(state_dir) / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        found = {}
    found = found if isinstance(found, dict) else {}
    return {name: {k: v for k, v in (found.get(name) or {}).items() if isinstance(v, kind)}
            for name, kind in KINDS.items()}


def update(state_dir: Path, name, changes):
    """Write {key: value} into the part `name` of the file, a value None taking its key out."""
    path = Path(state_dir) / FILE
    with LOCK:
        held = load(state_dir)
        for key, value in changes.items():
            if value is None:
                held[name].pop(key, None)
            else:
                held[name][key] = value
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(stored(held), encoding="utf-8")
        os.replace(temp, path)


def stored(held):
    """The text of the file holding `held`, {name of KINDS: {key: value}}."""
    return json.dumps(held, ensure_ascii=False, indent=1, sort_keys=True)


HEADER = """\
# Answers about the Discogs releases, one per line:
#   RELEASE = ARTIST — TITLE     the release is this album
#   RELEASE != ARTIST — TITLE    the release is not this album
#   RELEASE -> FOLDER            the release is the album of this folder
#   RELEASE ->                   the release is no album of the library
"""
SEPARATOR = " — "
LINE = re.compile(r"^(\d+)\s*(!=|=|->)\s*(.*)$")


def as_text(held, names):
    """The answers of `held` (as load() reads them) as lines of text, each release's under a
    comment naming it when `names` ({release id: what names it}) has it."""
    lines = {}
    for k, same in held["answers"].items():
        release, artist, title = (k.split("\t") + ["", ""])[:3]
        lines.setdefault(release, []).append(f"{release} {'=' if same else '!='} {artist}{SEPARATOR}{title}")
    for release, folder in held["links"].items():
        lines.setdefault(release, []).append(f"{release} -> {folder}".rstrip())
    out = HEADER.splitlines()
    for release in sorted(lines, key=lambda r: (names.get(r, "").casefold(), int(r) if r.isdigit() else 0)):
        out += ["", f"# {names[release]}"] if release in names else [""]
        out += sorted(lines[release])
    return "\n".join(out) + "\n"


def _entries(text):
    """(line number, the line, its key or None when it cannot be read, its kind, its value)."""
    lines = enumerate(map(str.strip, text.splitlines()), 1)
    for n, line, m in ((n, line, LINE.match(line)) for n, line in lines if line and line[0] != "#"):
        if m and m[2] == "->":
            yield n, line, m[1], "links", m[3].strip()
        else:
            artist, sep, title = m[3].partition(SEPARATOR.strip()) if m else ("", "", "")
            known = m and sep and (artist.strip() or title.strip())
            yield (n, line, pair_key(m[1], album_key(artist, title)) if known else None, "answers",
                   bool(m) and m[2] == "=")


def from_text(text):
    """{name of KINDS: {key: value}} of the lines of as_text(), the last line of a key kept."""
    held = {name: {} for name in KINDS}
    for _, _, k, kind, value in _entries(text):
        if k is not None:
            held[kind][k] = value
    return held


def check(text, folders=None):
    """[(line number, problem, {values})] of the lines of as_text(): "unreadable" for a line that
    is none of the forms of HEADER, "twice" for a release an earlier line answers otherwise,
    "folder" for a folder not in `folders`, unless None."""
    out, seen = [], {}
    for n, line, k, kind, value in _entries(text):
        if k is None:
            out.append((n, "unreadable", {}))
        elif (kind, k) in seen and seen[kind, k][1] != value:
            out.append((n, "twice", dict(name=line.partition(" ")[0], line=seen[kind, k][0],
                                         other=seen[kind, k][2])))
        elif kind == "links" and value and folders is not None and value not in folders:
            out.append((n, "folder", dict(value=value)))
        seen.setdefault((kind, k), (n, value, line))
    return out
