"""split --review and dedupe --review on the dashboard: the queues of the terminal reviews, one
question per page, each answer written at once to the decisions or the aliases file. And the
genres the validated list does not know, each added to it as a name of a validated genre or as a
genre of its own.

A question put off with Later goes after those never put off, the longest put off first, kept in
review-later.json in the state folder.

The queues are built from the metadata cache in the background, again whenever it changes, and
count as None until first built; whether an item still needs an answer is checked against the
files on each page, as the terminal review does, so an answer that settles other items skips
them. Like the terminal review, it takes no lock.
"""
import json
import os
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

from flask import abort, g, jsonify, redirect, render_template, request, url_for

from music_librarian import dedupe, releasetypes, split
from music_librarian.dedupe import aliases as aliases_file
from music_librarian.dedupe.aliases import canonical
from music_librarian.dedupe.review import pending, suggestion
from music_librarian.dedupe.similar import find_groups
from music_librarian.enrich import genres
from music_librarian.lyrics import awaited
from music_librarian.media import credit_tags, metadata_cache
from music_librarian.physical import marks
from music_librarian.split import decisions, guests
from music_librarian.split.rules import (KEEP, ORDER, PENDING, PROTECTED, SPLIT, awaits_answer, decided_names,
                                         fragments, grouped, grouped_names, key, names_of, resolve, suggest)
from music_librarian.web import artists, covers, editor, physical
from music_librarian.web.common import ByBuild, asked_at, kept_collection, question_list, read_kept, timed
from music_librarian.web.albums import with_wrong_type
from music_librarian.web.library import (PAGE, Refreshed, cache_stamp, cached_files, part, with_feat,
                                         without_lyrics)


LATER = "review-later.json"
SWITCHED_OFF = "reviews-off.json"
REVIEWS = ("split", "dedupe", "genres", "releasetypes", "physical", "covers")
KINDS = (*REVIEWS, "lyrics", "mixed", "dates", "feat", "repeats", "orphans")


def quiet(_msg):
    pass


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def decided_of(path):
    """The decisions file's (decisions.load(), decided_names() of them)."""
    decided = decisions.load(path, quiet)
    return decided, decided_names(decided)


def aliases_of(path):
    return aliases_file.load(path, quiet)


def decision_lines(path):
    return len(decisions.entries(path))


def alias_lines(path):
    return len(aliases_file.entries(path))


def genre_lines(path):
    return len(genres.entries(path))


def type_lines(path):
    return len(releasetypes.entries(path))


def awaited_lines(path):
    return len(awaited.entries(path.parent))


def guest_lines(path):
    return len(guests.entries(path.parent))


def mapping_of(path):
    """The validated list as genres.load reads it, or None without a readable one."""
    try:
        return genres.load(path) if path.exists() else None
    except genres.GenreListError:
        return None


class Postponed:
    """The questions put off with Later: {review: {question's key: when}}, and under "rounds"
    {review: when the round under way started}."""

    def __init__(self, state_dir: Path):
        self.path = state_dir / LATER
        self.lock = threading.Lock()

    def _read(self):
        return read_json(self.path)

    def times(self, review):
        """{question's key: when it was put off} of the review, never to be changed."""
        return read_kept(self.path, read_json).get(review, {})

    def _write(self, data):
        temp = self.path.with_name(self.path.name + ".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, self.path)

    def put(self, review, asked):
        with self.lock:
            data = self._read()
            data.setdefault(review, {})[asked] = time.time()
            self._write(data)

    def reset(self, review):
        """Forget what the review put off, and its round: once everything it asks was put off, it asks
        again in its own order."""
        with self.lock:
            data = self._read()
            data.pop(review, None)
            data.get("rounds", {}).pop(review, None)
            self._write(data)

    def seen(self, review, keys):
        """How many of `keys`, ordered as pick orders them, were put off in the round under way;
        a round ends once the first of them was put off in it, and the next one starts."""
        if not keys:
            return 0
        with self.lock:
            data = read_kept(self.path, read_json)
            times, started = data.get(review, {}), data.get("rounds", {}).get(review, 0.0)
            if times.get(keys[0], 0.0) > started:
                started = max(times.get(k, 0.0) for k in keys)
                data = self._read()
                data.setdefault("rounds", {})[review] = started
                self._write(data)
        return sum(1 for k in keys if times.get(k, 0.0) > started)

    def order(self, review, left, key_of):
        """`left`, the positions still awaiting an answer, those put off moved to the end, the
        longest put off first: the order the review's list shows and pick() counts in."""
        times = self.times(review)
        return sorted(left, key=lambda i: times.get(key_of(i), 0.0))

    def pick(self, review, left, key_of, start, total):
        """Of `left`, the positions still awaiting an answer, the one `start` places after the first
        once those put off are moved to the end, and its number among `total` questions, counted
        from the first not put off in the round under way; None, None past the end."""
        ordered = self.order(review, left, key_of)
        if start >= len(ordered):
            return None, None
        seen = self.seen(review, [key_of(i) for i in ordered])
        return ordered[start], total - len(left) + (seen + start) % len(ordered) + 1


def fields_of(tracks, splittable):
    """{credit's key: the fields it is read from, in split's order}, `splittable` being
    split.splittable(tracks)."""
    found, tags_of = defaultdict(set), dict(tracks)
    for p, fields in splittable.items():
        for field in fields:
            for credit in names_of(tags_of[p][field][0]):
                found[key(credit)].add(field)
    return {k: [f for f in split.FIELDS if f in fields] for k, fields in found.items()}


def dedupe_key(names):
    return json.dumps(sorted(names), ensure_ascii=False)


def album_tally(albums):
    """{"lyrics", "mixed", "dates", "feat", "repeats": albums (tracks for the lyrics, the
    guests and the repeated values) to sort out}, each None until `albums` is first built."""
    if albums is None:
        return dict.fromkeys(("lyrics", "mixed", "dates", "feat", "repeats"))
    return dict(lyrics=sum(a.without_lyrics for a in albums), mixed=sum(bool(a.mixed) for a in albums),
                dates=sum(bool(a.dates) for a in albums),
                feat=sum(a.feat for a in albums),
                repeats=sum(a.repeated for a in albums))


class Reviews:
    def __init__(self, root: Path, state_dir: Path, later: Postponed):
        self.root, self.state_dir, self.later = root, state_dir, later
        self.decisions = state_dir / decisions.FILE
        self.aliases = state_dir / aliases_file.FILE
        self.lock = threading.Lock()
        self.edits = 0
        self.queues = Refreshed(lambda: (cache_stamp(state_dir), self.edits), self._build)
        self.read = {}   # {path: (its snapshot, credit_tags.from_snapshot())}, kept between builds

    def edited(self):
        """Have the queues built again: an answer may be gone from the files."""
        with self.lock:
            self.edits += 1

    def _build(self):
        with part(0, 0.3):
            read = {path: (snap, held[1] if (held := self.read.get(path)) and held[0] is snap
                                 else credit_tags.from_snapshot(snap))
                    for path, snap in cached_files(self.root, self.state_dir)}
            self.read = read
            tracks = [(path, found) for path, (_, found) in read.items() if found]
        with part(0.3, 0.45):
            known = split.known_from([c for _, c in tracks])
            decided = decisions.load(self.decisions, quiet)
            splittable = split.splittable(tracks)
            _, left_whole = split.plan(tracks, known | decided_names(decided), decided, splittable)
            asked = [(credit, n, os.path.relpath(p, self.root), status, proposal)
                     for status in (PENDING, ORDER, PROTECTED)
                     for credit, n, p, status, proposal in split.by_frequency(left_whole, status)]
        with part(0.45, 0.55):
            aliases, different = aliases_file.load(self.aliases, quiet)
            counts, mbids = dedupe.names_in(tracks, aliases)
            examples = {}
            for path, found in tracks:
                names = {canonical(n, aliases) for f in dedupe.FIELDS for v in found[f] for n in names_of(v)}
                if not names <= examples.keys():
                    folder = os.path.relpath(path.parent, self.root)
                    for name in names:
                        examples.setdefault(name, folder)
        return SimpleNamespace(known=known, credits=asked, fields=fields_of(tracks, splittable),
                               groups=find_groups(counts, mbids, different),
                               names={name: (n, examples.get(name)) for name, n in counts.items()})

    def _credits_left(self, queues):
        """(the positions of the credits still awaiting an answer, the decisions, the names known)."""
        decided, names = read_kept(self.decisions, decided_of)
        current = queues.known | names
        return [i for i, item in enumerate(queues.credits)
                if awaits_answer(item[0], item[3], current, decided)], decided, current

    def credits_left(self):
        """The count of the credits still awaiting an answer, None until the queue is first built."""
        queues = self.queues.get()
        if queues is None:
            return None
        with self.lock:
            return len(self._credits_left(queues)[0])

    def credit(self, start=0):
        """The credit `start` places after the first still awaiting an answer, as a dict for the
        page, or None; and the count of those left, None until the queue is first built."""
        queues = self.queues.get()
        if queues is None:
            return None, None
        with self.lock:
            left, decided, current = self._credits_left(queues)
            start = start if start < len(left) else 0
            nxt, number = self.later.pick("split", left, lambda i: key(queues.credits[i][0]), start,
                                          len(queues.credits))
            if nxt is None:
                return None, len(left)
            credit, tracks, example, status, proposal = queues.credits[nxt]
            shown = dict(number=number, total=len(queues.credits), start=start, later=key(credit),
                         credit=credit, tracks=tracks, example=example, folder=str(Path(example).parent))
            if status == ORDER:
                return dict(shown, order=True, parts=names_of(proposal), kept=names_of(credit),
                            fields=["artist"],
                            suggested="order"), len(left)
            status = resolve(credit, current, decided)[1]
            parts = grouped_names(credit, current)
            return dict(shown, protected=status == PROTECTED, parts=parts, pieces=grouped(credit, current),
                        joined=parts != fragments(credit),
                        fields=queues.fields.get(key(credit), []),
                        known=[p for p in parts if key(p) in current],
                        suggested=suggest(credit, current, status == PROTECTED)), len(left)

    def credits_listed(self):
        """[{credit, fields, tracks, postponed}] of the credits still awaiting an answer, in the order
        the review asks them; None until the queue is first built."""
        queues = self.queues.get()
        if queues is None:
            return None
        with self.lock:
            left = self._credits_left(queues)[0]
            ordered = self.later.order("split", left, lambda i: key(queues.credits[i][0]))
            put_off = self.later.times("split")
        return [dict(credit=credit, tracks=tracks, postponed=key(credit) in put_off,
                     fields=["artist"] if status == ORDER else queues.fields.get(key(credit), []))
                for credit, tracks, _, status, _ in (queues.credits[i] for i in ordered)]

    def known(self, names):
        """Those of `names` the library or a decision already holds, as the split's choice marks
        them; none until the queue is first built."""
        queues = self.queues.get()
        if queues is None:
            return []
        with self.lock:
            current = queues.known | read_kept(self.decisions, decided_of)[1]
        return [n for n in names if key(n) in current]

    def decide(self, credit, decision):
        """Write the decision; return the one it replaced, for an undo."""
        with self.lock:
            before = decisions.load(self.decisions, quiet).get(key(credit))
            decisions.record(self.decisions, credit, decision)
            return before

    def _groups_left(self, queues):
        """{position: the names of the group still to settle} of the groups the aliases file does not
        settle yet."""
        aliases, different = read_kept(self.aliases, aliases_of)
        return {i: names for i, (group, _) in enumerate(queues.groups)
                if len(names := pending(group, aliases, different)) >= 2}

    def groups_listed(self):
        """[{names, reasons, tags, postponed}] of the groups still awaiting an answer, in the order the
        review asks them; None until the queue is first built."""
        queues = self.queues.get()
        if queues is None:
            return None
        with self.lock:
            left = self._groups_left(queues)
            ordered = self.later.order("dedupe", list(left), lambda i: dedupe_key(left[i]))
            put_off = self.later.times("dedupe")
        return [dict(names=left[i], reasons=sorted(queues.groups[i][1]),
                     postponed=dedupe_key(left[i]) in put_off,
                     tags=sum(queues.names.get(n, (0, None))[0] for n in left[i])) for i in ordered]

    def group(self, start=0):
        """The group of likely duplicates `start` places after the first the aliases file does not
        settle yet, as a dict for the page, or None; and the count of those left, None until the
        queue is first built."""
        queues = self.queues.get()
        if queues is None:
            return None, None
        with self.lock:
            left = self._groups_left(queues)
            start = start if start < len(left) else 0
            i, number = self.later.pick("dedupe", list(left), lambda i: dedupe_key(left[i]), start,
                                        len(queues.groups))
            if i is None:
                return None, len(left)
            names = left[i]
            reasons = queues.groups[i][1]
            return dict(number=number, total=len(queues.groups), start=start, later=dedupe_key(names),
                        names=names, reasons=sorted(reasons),
                        counts={n: queues.names.get(n, (0, None))[0] for n in names},
                        examples={n: queues.names.get(n, (0, None))[1] for n in names},
                        suggested=suggestion(names, reasons)), len(left)

    def write_aliases(self, add=(), drop=()):
        with self.lock:
            aliases_file.update(self.aliases, add=add, drop=drop)

    def loop_of(self, old, new):
        """The names of the loop OLD => NEW would close in the aliases file, None if none."""
        aliases, _ = aliases_file.load(self.aliases, quiet)
        aliases.pop(key(old), None)
        chain = [old, new]
        while key(old) != key(new) and key(chain[-1]) in aliases and len(chain) <= aliases_file.MAX_CHAIN:
            following = aliases[key(chain[-1])]
            if key(following) == key(chain[-1]):
                break
            chain.append(following)
            if key(following) == key(old):
                return chain
        return None

    def rename(self, old, new):
        """Write OLD => NEW, dropping a line keeping the two apart."""
        self.write_aliases(add=[(old, "=>", new)], drop=[aliases_file.identity((old, "!=", new))])


class GenreReview:
    """The genres of the library the validated list does not know, the most tracks first."""

    name = "genres"   # the review's name, the key Later keeps its questions under

    def __init__(self, root: Path, state_dir: Path, later: Postponed):
        self.root, self.state_dir, self.later = root, state_dir, later
        self.path = self.list_path(state_dir)
        self.lock = threading.Lock()
        self.edits = 0
        self.queue = Refreshed(lambda: (cache_stamp(state_dir), self.mapping() is not None, self.edits),
                               self._build)

    @staticmethod
    def list_path(state_dir):
        return genres.list_path(state_dir)

    @staticmethod
    def values_of(snap):
        return metadata_cache.genres(snap)

    @staticmethod
    def read_mapping(path):
        return mapping_of(path)

    @staticmethod
    def resolve(values, mapping):
        return genres.resolve(values, mapping)

    def validated(self, mapping):
        """The validated values the review offers to attach to, in their order."""
        return sorted(set(mapping.values()), key=str.casefold)

    def edited(self):
        """Have the queue built again: a value may be gone from the list."""
        with self.lock:
            self.edits += 1

    def _build(self):
        mapping = self.mapping()
        found = defaultdict(lambda: dict(tracks=0, example=None))
        with part(0, 0.9):
            files = cached_files(self.root, self.state_dir)
        for path, snap in files:
            values = self.values_of(snap)
            if values:
                entry = found["; ".join(values)]
                entry["tracks"] += 1
                entry["values"] = values
                entry["example"] = entry["example"] or str(path.relative_to(self.root))
        unknown = [kv for kv in found.items() if self.resolve(kv[1]["values"], mapping or {}) is None]
        return SimpleNamespace(unknown=sorted(unknown, key=lambda kv: (-kv[1]["tracks"], kv[0])),
                               tags=[(entry["values"], entry["tracks"]) for entry in found.values()])

    def tracks_per_genre(self, mapping):
        """{validated value: tracks whose value the list aligns to it}, None until first built."""
        built = self.queue.get()
        if built is None:
            return None
        out = Counter()
        for values, tracks in built.tags:
            validated = self.resolve(values, mapping)
            if validated:
                out[validated] += tracks
        return out

    def mapping(self):
        """The validated list read, shared by every caller and never to be changed; None without one."""
        return read_kept(self.path, self.read_mapping)

    def item(self, start=0):
        """The value `start` places after the first the list still does not know, as a dict for the
        page, or None; and the count of those left, None until the queue is first built. None, 0
        without a list."""
        built = self.queue.get()
        items = None if built is None else built.unknown
        with self.lock:
            mapping = self.mapping()
            if mapping is None:
                return None, 0
            if items is None:
                return None, None
            left = [i for i, (_, entry) in enumerate(items)
                    if self.resolve(entry["values"], mapping) is None]
            start = start if start < len(left) else 0
            nxt, number = self.later.pick(self.name, left, lambda i: items[i][0], start, len(items))
            if nxt is None:
                return None, len(left)
            shown, entry = items[nxt]
            return dict(number=number, total=len(items), start=start, later=shown, genre=shown,
                        tracks=entry["tracks"], example=entry["example"],
                        folder=str(Path(entry["example"]).parent),
                        validated=self.validated(mapping)), len(left)

    def listed(self):
        """[{genre, tracks, folder, postponed}] of the values the list still does not know, in the
        order the review asks them; None until the queue is first built or without a list."""
        built = self.queue.get()
        mapping = self.mapping()
        if built is None or mapping is None:
            return None
        items = built.unknown
        with self.lock:
            left = [i for i, (_, entry) in enumerate(items)
                    if self.resolve(entry["values"], mapping) is None]
            ordered = self.later.order(self.name, left, lambda i: items[i][0])
            put_off = self.later.times(self.name)
        return [dict(genre=items[i][0], tracks=items[i][1]["tracks"], postponed=items[i][0] in put_off,
                     folder=str(Path(items[i][1]["example"]).parent)) for i in ordered]

    def add(self, genre, alias=None):
        with self.lock:
            genres.add_to_list(self.path, genre, alias)

    def remove(self, genre, alias=None):
        with self.lock:
            genres.remove_from_list(self.path, genre, alias)


class ReleaseTypeReview(GenreReview):
    """The release types of the library their list does not know, as GenreReview asks about genres;
    the list is releasetypes.DEFAULT until its first answer writes it."""

    name = "releasetypes"

    @staticmethod
    def list_path(state_dir):
        return releasetypes.list_path(state_dir)

    @staticmethod
    def values_of(snap):
        return releasetypes.values_of(snap)

    @staticmethod
    def read_mapping(path):
        return releasetypes.mapping_of(path)

    @staticmethod
    def resolve(values, mapping):
        return releasetypes.resolve(values, mapping)

    def mapping(self):
        return self.read_mapping(self.path) if not self.path.exists() else super().mapping()

    def validated(self, mapping):
        return releasetypes.validated(self.path)

    def add(self, genre, alias=None):
        with self.lock:
            releasetypes.add(self.path, genre, alias)

    def remove(self, genre, alias=None):
        with self.lock:
            releasetypes.remove(self.path, genre, alias)


class SwitchedOff:
    """The reviews switched off on the Reviews page, left out of every count of questions."""

    def __init__(self, state_dir: Path):
        self.path = state_dir / SWITCHED_OFF
        self.lock = threading.Lock()

    def get(self):
        try:
            return set(json.loads(self.path.read_text(encoding="utf-8"))) & set(KINDS)
        except (OSError, ValueError, TypeError):
            return set()

    def switch(self, kind, on):
        with self.lock:
            off = self.get() - {kind} if on else self.get() | {kind}
            temp = self.path.with_name(self.path.name + ".tmp")
            temp.write_text(json.dumps(sorted(off)), encoding="utf-8")
            os.replace(temp, self.path)


def register(app, ctx, index, later, orphans=None):
    """Add the review pages to the app; return the function that counts the questions awaiting
    an answer, {kind of KINDS: n} without the reviews switched off, n None until its queue (for the
    album work lists, the album list of `index`, a library.Index) is first built (counted once per
    request), and the queues, Refreshed values. `later` is the Postponed the questions put off are
    kept in; `orphans`, with Lyrion, counts its orphans as playcounts.register's does."""
    reviews = Reviews(ctx.root, ctx.state_dir, later)
    genre_review = GenreReview(ctx.root, ctx.state_dir, later)
    type_review = ReleaseTypeReview(ctx.root, ctx.state_dir, later)
    doubts = physical.register(app, ctx, index, later)
    cover_review = covers.register(app, ctx, index, later)
    artists.register(app, ctx, index, reviews)
    switched_off = SwitchedOff(ctx.state_dir)
    edit = editor.register(app, ctx,
                           editor.files_of(ctx.state_dir, reviews, genre_review, doubts, type_review),
                           genre_review.tracks_per_genre)
    counts = dict(split=lambda _albums: reviews.credits_left(), dedupe=lambda _albums: reviews.group()[1],
                  genres=lambda _albums: genre_review.item()[1],
                  releasetypes=lambda albums: None if albums is None
                  else len(with_wrong_type(albums, type_review.mapping())),
                  physical=lambda _albums: doubts.item()[1],
                  # album_tally()
                  lyrics=None, mixed=None, dates=None, feat=None, repeats=None,
                  covers=cover_review.left)
    if orphans is not None:
        counts["orphans"] = lambda _albums: orphans()
    listed = dict(split=reviews.credits_listed, dedupe=reviews.groups_listed, genres=genre_review.listed,
                  releasetypes=type_review.listed,
                  physical=doubts.listed, covers=cover_review.listed)
    tallied = ByBuild()   # {album list: album_tally() of it}
    index.followers.append(lambda catalog: tallied.put(catalog.albums, album_tally(catalog.albums)))

    def everything():
        if "waiting" not in g:
            with timed("reviews"):
                albums = index.get()
                tally = tallied.get(albums) or tallied.put(albums, album_tally(albums))
                g.waiting = {kind: tally[kind] if count is None else count(albums)
                             for kind, count in counts.items()}
        return g.waiting

    def waiting():
        off = switched_off.get()
        return {kind: n for kind, n in everything().items() if kind not in off}

    @app.get("/reviews")
    def reviews_page():
        left = everything()
        albums = index.get()
        bare = without_lyrics(albums, later.times("lyrics")) if albums else []
        featuring = with_feat(albums, later.times("feat")) if albums else []
        off = switched_off.get()
        kept = kept_collection(ctx.state_dir)
        unset = {kind for kind, ready in (("genres", genre_review.mapping() is not None), ("physical", kept))
                 if not ready}
        order = sorted((kind for kind in KINDS if kind in left), key=lambda kind: (
            kind in off, kind in unset, not left.get(kind), -(left.get(kind) or 0)))
        return render_template("reviews.html", left=left, off=off, order=order,
                               genre_list=genre_review.mapping() is not None,
                               lyrics_albums=len(bare), feat_albums=len(featuring),
                               repeats_albums=sum(1 for a in albums or () if a.repeated),
                               list_path=genre_review.path, physical_kept=kept,
                               rules=dict(decisions=read_kept(reviews.decisions, decision_lines),
                                          aliases=read_kept(reviews.aliases, alias_lines),
                                          genres=read_kept(genre_review.path, genre_lines),
                                          releasetypes=len(releasetypes.entries(type_review.path)),
                                          awaited=read_kept(ctx.state_dir / awaited.FILE, awaited_lines),
                                          feat=read_kept(ctx.state_dir / guests.FILE, guest_lines),
                                          physical=sum(map(len, marks.load(ctx.state_dir).values())),
                                          covers=len(cover_review.answers.kept())))

    @app.post("/reviews/<kind>/switch")
    def switch_review(kind):
        if kind not in KINDS:
            abort(404)
        switched_off.switch(kind, request.form.get("on") == "1")
        return redirect(url_for("reviews_page"))

    @app.post("/reviews/<review>/later")
    def review_later(review):
        asked = request.form.get("later", "")
        if review not in REVIEWS or not asked:
            abort(404)
        later.put(review, asked)
        rows = listed[review]()
        if rows and all(row["postponed"] for row in rows):
            later.reset(review)
        return redirect(url_for(f"review_{review}", **asked_at()))

    @app.get("/reviews/genres/list")
    def genre_list_page():
        mapping = genre_review.mapping()
        return render_template("rules.html", kind="genres", path=genre_review.path, edit=edit("genres"),
                               genres=genres.entries(genre_review.path) if mapping is not None else None,
                               tracks=genre_review.tracks_per_genre(mapping) if mapping is not None else None)

    @app.get("/reviews/releasetypes/list")
    def type_list_page():
        mapping = type_review.mapping()
        return render_template("rules.html", kind="releasetypes", path=type_review.path,
                               edit=edit("releasetypes"),
                               genres=releasetypes.entries(type_review.path),
                               tracks=type_review.tracks_per_genre(mapping) if mapping is not None else None)

    @app.get("/reviews/releasetypes/questions")
    def type_questions():
        return question_list("questions_releasetypes.html", type_review.listed(), "review_releasetypes", PAGE,
                             rules=len(releasetypes.entries(type_review.path)))

    @app.get("/reviews/releasetypes")
    def review_releasetypes():
        item, left = type_review.item(request.args.get("from", 0, type=int))
        return render_template("review_releasetypes.html", item=item, left=left, done=done_of(request.args),
                               rules=len(releasetypes.entries(type_review.path)))

    @app.post("/reviews/releasetypes")
    def answer_type():
        mapping = type_review.mapping()
        shown, choice = request.form.get("genre", "").strip(), request.form.get("choice")
        if mapping is None or not shown:
            abort(404)
        if choice == "alias":
            kind, alias = request.form.get("validated", ""), shown
            if kind not in mapping.values():
                abort(400)
        else:
            kind, alias = shown.lower(), None
            if genres.key(kind) in mapping:
                abort(400)
        type_review.add(kind, alias)
        done = json.dumps(dict(genre=kind, alias=alias))
        return redirect(url_for("review_releasetypes", done=done, **asked_at()))

    @app.post("/reviews/releasetypes/undo")
    def undo_type():
        kind = request.form.get("genre", "")
        if not kind:
            abort(400)
        type_review.remove(kind, request.form.get("alias") or None)
        return redirect(url_for("review_releasetypes", **asked_at()))

    @app.get("/reviews/dedupe/aliases")
    def aliases_page():
        entries = aliases_file.entries(reviews.aliases)
        return render_template("rules.html", kind="aliases", path=reviews.aliases, edit=edit("aliases"),
                               unified=[(a, b) for a, kind, b in entries if kind == "=>"],
                               different=[(a, b) for a, kind, b in entries if kind == "!="])

    @app.get("/reviews/lyrics/awaited")
    def awaited_page():
        return render_template("rules.html", kind="awaited", path=ctx.state_dir / awaited.FILE,
                               edit=edit("awaited"),
                               tracks=awaited.entries(ctx.state_dir))

    @app.get("/reviews/feat/kept")
    def feat_kept_page():
        return render_template("rules.html", kind="feat", path=ctx.state_dir / guests.FILE, edit=edit("feat"),
                               tracks=guests.entries(ctx.state_dir))

    @app.get("/reviews/physical/answers")
    def physical_answers_page():
        return render_template("rules.html", kind="physical", path=ctx.state_dir / marks.FILE,
                               edit=edit("physical"), answers=physical.answers_of(ctx.state_dir))

    @app.get("/reviews/split/decisions")
    def decisions_page():
        return render_template("rules.html", kind="decisions", path=reviews.decisions,
                               edit=edit("decisions"),
                               decided=decisions.entries(reviews.decisions))

    @app.get("/reviews/split/questions")
    def split_questions():
        return question_list("questions_split.html", reviews.credits_listed(), "review_split", PAGE,
                             rules=read_kept(reviews.decisions, decision_lines))

    @app.get("/reviews/dedupe/questions")
    def dedupe_questions():
        return question_list("questions_dedupe.html", reviews.groups_listed(), "review_dedupe", PAGE,
                             rules=read_kept(reviews.aliases, alias_lines))

    @app.get("/reviews/genres/questions")
    def genre_questions():
        if genre_review.mapping() is None:
            return render_template("questions_genres.html", list_path=genre_review.path, unset=True)
        return question_list("questions_genres.html", genre_review.listed(), "review_genres", PAGE,
                             rules=read_kept(genre_review.path, genre_lines))

    @app.get("/reviews/genres")
    def review_genres():
        item, left = genre_review.item(request.args.get("from", 0, type=int))
        return render_template("review_genres.html", item=item, left=left, done=done_of(request.args),
                               genre_list=genre_review.mapping() is not None, list_path=genre_review.path,
                               rules=len(genres.entries(genre_review.path)))

    @app.post("/reviews/genres")
    def answer_genre():
        mapping = genre_review.mapping()
        shown, choice = request.form.get("genre", "").strip(), request.form.get("choice")
        if mapping is None or not shown:
            abort(404)
        if choice == "alias":
            genre, alias = request.form.get("validated", ""), shown
            if genre not in mapping.values():
                abort(400)
        else:
            genre, alias = shown, None
            if mapping.get(genres.key(genre), genre) != genre:
                abort(400)
        genre_review.add(genre, alias)
        done = json.dumps(dict(genre=genre, alias=alias))
        return redirect(url_for("review_genres", done=done, **asked_at()))

    @app.post("/reviews/genres/undo")
    def undo_genre():
        genre = request.form.get("genre", "")
        if not genre:
            abort(400)
        genre_review.remove(genre, request.form.get("alias") or None)
        return redirect(url_for("review_genres", **asked_at()))

    @app.get("/reviews/split")
    def review_split():
        item, left = reviews.credit(request.args.get("from", 0, type=int))
        done = done_of(request.args)
        if isinstance(done, dict):
            decision = done.get("decision", "")
            done["names"] = {SPLIT: fragments(done.get("credit", "")), KEEP: [done.get("credit", "")]}.get(
                decision) or names_of(decision)
        return render_template("review_split.html", item=item, left=left, done=done,
                               rules=len(decisions.entries(reviews.decisions)))

    @app.get("/reviews/split/known")
    def known_names():
        return jsonify(known=reviews.known(request.args.getlist("name")[:50]))

    @app.post("/reviews/split")
    def answer_split():
        credit, choice = request.form.get("credit", ""), request.form.get("choice", "")
        if choice == "names":
            decision = "; ".join(names_of(request.form.get("names", ""))) or None
        else:
            decision = {"split": SPLIT, "keep": KEEP}.get(choice)
        if not credit or decision is None:
            abort(400)
        before = reviews.decide(credit, decision)
        done = dict(credit=credit, decision=decision, before=before)
        return redirect(url_for("review_split", done=json.dumps(done), **asked_at()))

    @app.post("/reviews/split/undo")
    def undo_split():
        credit = request.form.get("credit", "")
        if not credit:
            abort(400)
        reviews.decide(credit, request.form.get("before") or None)
        return redirect(url_for("review_split", **asked_at()))

    @app.get("/reviews/dedupe")
    def review_dedupe():
        item, left = reviews.group(request.args.get("from", 0, type=int))
        return render_template("review_dedupe.html", item=item, left=left, done=done_of(request.args),
                               rules=len(aliases_file.entries(reviews.aliases)))

    @app.post("/reviews/dedupe")
    def answer_dedupe():
        item, _ = reviews.group(asked_at()["from"])
        try:
            shown = json.loads(request.form.get("names", ""))
        except ValueError:
            abort(400)
        if item is None or item["names"] != shown:
            return redirect(url_for("review_dedupe", **asked_at()))
        names = item["names"]
        if request.form.get("choice") == "different":
            entries = [(a, "!=", b) for i, a in enumerate(names) for b in names[i + 1:]]
        else:
            target = (request.form.get("other") or "").strip() or request.form.get("target", "")
            if not target:
                abort(400)
            entries = [(n, "=>", target) for n in names if n != target]
        reviews.write_aliases(add=entries)
        done = json.dumps(dict(entries=entries))
        return redirect(url_for("review_dedupe", done=done, **asked_at()))

    @app.post("/reviews/dedupe/undo")
    def undo_dedupe():
        try:
            entries = [tuple(e) for e in json.loads(request.form.get("entries", ""))]
        except (ValueError, TypeError):
            abort(400)
        reviews.write_aliases(drop=[aliases_file.identity(e) for e in entries])
        return redirect(url_for("review_dedupe", **asked_at()))

    return waiting, (reviews.queues, genre_review.queue, type_review.queue)


def done_of(args):
    """The answer just recorded, carried by the redirect for its undo button; None without one."""
    try:
        return json.loads(args["done"]) if "done" in args else None
    except ValueError:
        return None
