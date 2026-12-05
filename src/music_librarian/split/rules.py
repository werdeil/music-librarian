"""Which credits hold several names, and what to write instead."""
import re
import unicodedata

# applied to unbracketed() text, its spaces single: no pattern repeats over a run of spaces
SEPARATOR = re.compile(r" ?[,/] ?| (?:feat\.?|ft\.|featuring) ", re.IGNORECASE)
FEAT = re.compile(r" (?:feat\.?|ft\.|featuring) ", re.IGNORECASE)
_FEAT_BRACKETS = re.compile(r"[(\[]((?:feat\.?|ft\.|featuring) [^()\[\]]*)[)\]]", re.IGNORECASE)
LYRION_SEPARATOR = "; "
KEEP, SPLIT, PENDING = "keep", "split", "?"
PROTECTED = "protected"


def key(name):
    return " ".join(unicodedata.normalize("NFC", name).casefold().split())


def names_of(value):
    """The names of a tag value, split the way Lyrion splits it."""
    return [c.strip() for c in value.split(";") if c.strip()]


def unbracketed(credit):
    """The credit with its spaces single and "A (feat. B)" read as "A feat. B"."""
    return " ".join(_FEAT_BRACKETS.sub(r" \1", " ".join(credit.split())).split())


def fragments(credit):
    return [f for f in SEPARATOR.split(unbracketed(credit)) if f]


def known_names(albumartists, others):
    """Names seen on their own in the library: every album artist (a band name may
    hold a comma or a slash), and the artists and composers that hold neither."""
    names = {key(c) for v in albumartists for c in names_of(v)}
    names |= {key(c) for v in others for c in names_of(v) if len(fragments(c)) < 2}
    return names


def resolve(credit, known, decisions):
    """(names, status) for one credit, status being KEEP, SPLIT, PENDING or PROTECTED.

    Only a decision from the file splits a credit; without one, a known name is kept and any
    other credit waits. PROTECTED is a known name that looks like a collaboration, its fragments
    all known (an album artist "Iggy Pop, Muse") or a feat.: kept until decided."""
    parts = fragments(credit)
    if len(parts) < 2:
        return [credit], KEEP
    decision = decisions.get(key(credit))
    if decision is None and key(credit) in known:
        guarded = FEAT.search(unbracketed(credit)) or all(key(p) in known for p in parts)
        return [credit], PROTECTED if guarded else KEEP
    if decision == KEEP:
        return [credit], KEEP
    if decision == SPLIT:
        return parts, SPLIT
    if decision in (None, PENDING):
        return [credit], PENDING
    return names_of(decision), SPLIT


def rewrite(value, known, decisions):
    """(new value, or None when it stays as is; [(credit, PENDING or PROTECTED)] left whole)."""
    names, pending, changed = [], [], False
    for credit in names_of(value):
        parts, status = resolve(credit, known, decisions)
        if status in (PENDING, PROTECTED):
            pending.append((credit, status))
        changed |= status == SPLIT
        names += parts
    if not changed:
        return None, pending
    unique = {}
    for name in names:
        unique.setdefault(key(name), name)
    new = LYRION_SEPARATOR.join(unique.values())
    return (new if new != value else None), pending


def decided_names(decisions):
    """Names the decisions vouch for: a kept credit, and the names a split one gives."""
    names = set()
    for credit, decision in decisions.items():
        if decision == KEEP:
            names.add(key(credit))
        elif decision == SPLIT:
            names |= {key(f) for f in fragments(credit)}
        elif decision != PENDING:
            names |= {key(n) for n in names_of(decision)}
    return names


def suggest(credit, known, protected=False):
    """SPLIT or KEEP, the likelier answer for a credit awaiting a decision; a protected one is
    kept unless it is a feat."""
    parts = fragments(credit)
    if FEAT.search(unbracketed(credit)):
        return SPLIT
    if protected:
        return KEEP
    if any(key(p) in known for p in parts):
        return SPLIT
    if "," not in credit:
        return KEEP if all(len(p) <= 3 for p in parts) else SPLIT
    if "/" not in credit and all(" " not in p for p in parts[:-1]):
        return KEEP
    return SPLIT
