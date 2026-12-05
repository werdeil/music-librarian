"""Count the "feat." credits of the library, from the metadata cache, read only.

  docker compose exec -T music-librarian python - < scripts/feat_report.py
  docker compose exec -T music-librarian python - --all < scripts/feat_report.py
"""
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import PurePath

DB = "/state/metadata.db"
FEAT = re.compile(r"[\(\[]?\s*\b(feat\.?|ft\.|featuring)\s", re.IGNORECASE)
TOP = 40


def first(tags, key):
    values = tags.get(key) or []
    return values[0].strip() if values and values[0] else ""


def names(tags):
    """The artist tag's names: its values, each cut on ";"."""
    return [n.strip() for v in tags.get("artist") or [] for n in (v or "").split(";") if n.strip()]


def featured(title):
    """The text after feat. in the title, up to its closing bracket."""
    found = FEAT.search(title)
    return re.split(r"[\)\]]", title[found.end():])[0].strip().casefold() if found else ""


def main():
    show_all = "--all" in sys.argv
    db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    total = 0
    credits = Counter()
    in_title = Counter()
    example = {}
    albumartists = defaultdict(set)
    titles_only = Counter()
    title_examples = defaultdict(list)
    several = 0
    for key, snap in db.execute("SELECT path, snapshot FROM files"):
        snap = json.loads(snap) if snap else None
        if not snap:
            continue
        total += 1
        tags = snap.get("tags", {})
        artist, title, albumartist = first(tags, "artist"), first(tags, "title"), first(tags, "albumartist")
        folder = PurePath(key.decode("utf-8", "replace")).parent
        if FEAT.search(albumartist):
            albumartists[albumartist].add(folder)
        if FEAT.search(artist):
            credits[artist] += 1
            in_title[artist] += bool(FEAT.search(title))
            example.setdefault(artist, f"{folder.parent.name}/{folder.name}")
        elif FEAT.search(title):
            credited = names(tags)
            guests = featured(title)
            if len(credited) < 2:
                kind = "main artist only"
            elif any(n.casefold() in guests for n in credited[1:]):
                kind = "guests too"
            else:
                kind = "other names"
            titles_only[kind] += 1
            if len(title_examples[kind]) < 5:
                title_examples[kind].append(f"{' ; '.join(credited)}  —  {title}")
        elif len(names(tags)) > 1:
            several += 1

    tracks = sum(credits.values())
    print("--- Feat. report ---")
    print(f"{'tracks in the cache':>34}: {total}")
    print(f"{'tracks with feat. in the artist':>34}: {tracks}  ({len(credits)} distinct credits)")
    print(f"{'  of which feat. also in title':>34}: {sum(in_title.values())}")
    print(f"{'tracks with feat. in title only':>34}: {sum(titles_only.values())}")
    for kind, n in titles_only.most_common():
        print(f"{'  artist: ' + kind:>34}: {n}")
    print(f"{'several artists, no feat.':>34}: {several}  (artist cut on ;, no feat. anywhere)")
    print(f"{'album artists with feat.':>34}: {len(albumartists)}  "
          f"({sum(len(f) for f in albumartists.values())} folders)")

    print(f"\n--- Artist credits, most tracks first{'' if show_all else f' (top {TOP}, --all for every one)'} ---")
    for credit, n in credits.most_common(None if show_all else TOP):
        notes = []
        if in_title[credit]:
            notes.append(f"{in_title[credit]} with feat. in title")
        print(f"{n:>5}  {credit}" + (f"  [{', '.join(notes)}]" if notes else ""))
        print(f"       e.g. {example[credit]}")

    for kind, lines in title_examples.items():
        print(f"\n--- Feat. in title only, artist: {kind} (examples) ---")
        for line in lines:
            print(f"       {line}")

    if albumartists:
        print("\n--- Album artists with feat. ---")
        for name, folders in sorted(albumartists.items(), key=lambda i: -len(i[1])):
            print(f"{len(folders):>5}  {name}  e.g. {sorted(folders)[0].name}")


if __name__ == "__main__":
    main()
