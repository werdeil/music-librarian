"""Whether a provider's answer is the requested recording: durations, titles, artists."""
import os
import re
import unicodedata

# Opt-in verification (batch CLI): how far a provider's track length may drift
# from the file's before it counts as another recording.
VERIFY_DURATION_TOLERANCE = int(os.getenv("LYRICS_VERIFY_DURATION_TOLERANCE", "3"))


def float_duration(duration):
    """Coerce a duration to seconds, fraction kept, or None."""
    if not duration:
        return None
    try:
        # Duration arrives as a string and may be fractional (e.g. "247.144").
        return float(duration)
    except (TypeError, ValueError):
        return None


def int_duration(duration):
    """Coerce a possibly-fractional string duration to whole seconds, or None."""
    seconds = float_duration(duration)
    return None if seconds is None else int(seconds)


def duration_delta(candidate, seconds):
    """Seconds between a candidate's own duration and the request's, fraction kept,
    or None when either is unknown."""
    got = float_duration(candidate.get("duration"))
    if seconds is None or got is None:
        return None
    return abs(got - seconds)


def duration_close(candidate, seconds):
    """True when a candidate's own duration allows it to be the same recording.

    A candidate that carries no duration, or a request that doesn't know its
    own, can't be told apart this way and is left to the caller's other checks.
    """
    delta = duration_delta(candidate, seconds)
    return delta is None or delta <= VERIFY_DURATION_TOLERANCE


def by_length(candidates, seconds):
    """Candidates ordered by nearness to the requested length, unknown lengths last.

    `sorted` is stable, so candidates the length cannot separate keep LRCLIB's
    own ordering.
    """
    def gap(candidate):
        delta = duration_delta(candidate, seconds)
        return float("inf") if delta is None else delta
    return sorted(candidates, key=gap)


# Qualifiers and credits that should not defeat a match: parenthetical/bracketed
# notes ("(Remastered 2011)", "[Live]") and everything from a "feat." onwards.
_PAREN_RE = re.compile(r"[\(\[\{].*?[\)\]\}]")
_FEAT_RE = re.compile(r"\b(feat|ft|featuring)\b.*", re.IGNORECASE)
_NONALNUM_RE = re.compile(r"[\W_]+")
# How a credit holding several artists separates them, in a library tag as in a catalogue.
_CREDIT_SPLIT_RE = re.compile(r"\s*(?:[/,;&]|\b(?:feat|ft|featuring)\b\.?)\s*", re.IGNORECASE)
# A library and a catalogue routinely disagree on a leading article and the
# plural it carries ("Les Fatals Picards" tagged as "Fatal Picards").
_ARTICLE_RE = re.compile(r"^(?:the|an?|le|la|les|l|un|une|des|el|los|las|il|der|die|das)\b['\s]+",
                         re.IGNORECASE)


def normalize(text):
    """Fold a title/artist to a comparable core: accents stripped, lower-cased,
    parenthetical qualifiers and "feat." credits removed, punctuation collapsed."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", str(text))
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower()
    text = _PAREN_RE.sub(" ", text)
    text = _FEAT_RE.sub(" ", text)
    text = _NONALNUM_RE.sub(" ", text)
    return " ".join(text.split())


def drop_article(text):
    return _ARTICLE_RE.sub("", text) if text else text


def fold_name(text):
    words = drop_article(normalize(text)).split()
    return " ".join(w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words)


def _same_person(asked, got):
    """True when two folded names are equal, or one is the other's last words (a surname alone)."""
    shorter, longer = sorted((asked.split(), got.split()), key=len)
    return bool(shorter) and longer[-len(shorter):] == shorter


def artists_match(asked, got):
    """True when the credit `got` names everyone `asked` names: equal once folded, or each name of
    `asked` (cut on / , ; & feat.) matching a different name of `got` in full or by surname alone."""
    if fold_name(asked) == fold_name(got):
        return True
    wanted = [n for n in map(fold_name, _CREDIT_SPLIT_RE.split(asked or "")) if n]
    offered = [n for n in map(fold_name, _CREDIT_SPLIT_RE.split(got or "")) if n]
    for name in wanted:
        same = next((o for o in offered if _same_person(name, o)), None)
        if same is None:
            return False
        offered.remove(same)
    return bool(wanted)


def mismatches(meta, artist, title, duration):
    """What keeps a provider's matched candidate from being the requested track, among "title",
    "artist" and "duration", in that order; empty when it is. A duration unknown on either side
    counts as a mismatch: a match never rests on title and artist alone."""
    meta = meta or {}
    wrong = [] if fold_name(meta.get("title")) == fold_name(title) else ["title"]
    if not artists_match(artist, meta.get("artist")):
        wrong.append("artist")
    delta = duration_delta(meta, float_duration(duration))
    if delta is None or delta > VERIFY_DURATION_TOLERANCE:
        wrong.append("duration")
    return wrong


def matches_request(meta, artist, title, duration):
    """True if a provider's matched candidate lines up with the requested track: titles equal once
    folded (see fold_name), artists matching (see artists_match), durations within
    VERIFY_DURATION_TOLERANCE seconds."""
    return bool(meta) and not mismatches(meta, artist, title, duration)
