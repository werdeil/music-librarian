"""Which credits hold several names, and what to write instead."""
import re
import unicodedata

# applied to unbracketed() text, its spaces single: no pattern repeats over a run of spaces
SEPARATOR = re.compile(r" ?[,/] ?| & | (?:feat\.?|ft\.|featuring) ", re.IGNORECASE)
_CUT = re.compile(f"({SEPARATOR.pattern})", re.IGNORECASE)
FEAT = re.compile(r" (?:feat\.?|ft\.|featuring) ", re.IGNORECASE)
_TITLE_FEAT = re.compile(r"[(\[](?:feat\.?|ft\.|featuring) ([^()\[\]]*)[)\]]"
                         r"| (?:feat\.?|ft\.|featuring) ([^()\[\]]*)", re.IGNORECASE)
_FEAT_BRACKETS = re.compile(r"[(\[]((?:feat\.?|ft\.|featuring) [^()\[\]]*)[)\]]", re.IGNORECASE)
LYRION_SEPARATOR = "; "
KEEP, SPLIT, PENDING = "keep", "split", "?"
PROTECTED = "protected"
ORDER = "order"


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


def pieces(credit):
    """[(separator before it, fragment)] of a credit, the first separator empty: a fragment joined to
    the one before it with its separator reads as in the credit."""
    found, joint = [], ""
    for i, bit in enumerate(_CUT.split(unbracketed(credit))):
        if i % 2:
            joint += bit
        elif bit:
            found.append((joint if found else "", bit))
            joint = ""
    return found


def grouped(credit, known):
    """[(separator before it, fragment, joined)]: the pieces, `joined` when the fragment is joined
    to the one before it, the fragments in a row that read as a known name (Iron & Wine) kept whole,
    never all of them."""
    found = pieces(credit)
    joined = [False] * len(found)
    i = 0
    while i < len(found):
        end = next((j for j in range(len(found) - 1 - (i == 0), i, -1) if key(
            found[i][1] + "".join(joint + part for joint, part in found[i + 1:j + 1])) in known), i)
        joined[i + 1:end + 1] = [True] * (end - i)
        i = end + 1
    return [(joint, part, j) for (joint, part), j in zip(found, joined)]


def grouped_names(credit, known):
    names = []
    for joint, part, joined in grouped(credit, known):
        if joined:
            names[-1] += joint + part
        else:
            names.append(part)
    return names


def split_answer(credit, known):
    """SPLIT, or the names to write when a known name spans several fragments of the credit."""
    names = grouped_names(credit, known)
    return SPLIT if names == fragments(credit) else LYRION_SEPARATOR.join(names)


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


def title_guests(title):
    """The guests a title names after a feat., whether the artist holds them or not."""
    found = _TITLE_FEAT.search(" ".join(title.split()))
    return fragments(found[1] or found[2]) if found else []


def guests_to_add(title, artists):
    """The guests a title names after a feat. that none of the artist values holds, fragments in a
    row that read as one of their names kept whole."""
    found = _TITLE_FEAT.search(" ".join(title.split()))
    if not found:
        return []
    named = (found[1] or found[2]).strip()
    held = {key(n) for value in artists for n in names_of(value)}
    if key(named) in held:
        return []
    return [g for g in grouped_names(named, held) if key(g) not in held]


def title_without_feat(title):
    """The title with its feat. and the guests named after it taken out."""
    return " ".join(_TITLE_FEAT.sub(" ", " ".join(title.split())).split())


def reordered(value, albumartist):
    """The value's names with the album artist moved first, or None when it is first already or
    not among them."""
    names = names_of(value)
    keys = [key(n) for n in names]
    if not keys or keys[0] == key(albumartist) or key(albumartist) not in keys:
        return None
    i = keys.index(key(albumartist))
    return LYRION_SEPARATOR.join([names[i], *names[:i], *names[i + 1:]])


def ordered(value, albumartist, decisions):
    """(the artist value to write, waiting): its order as decided, the whole value being the
    decision's credit; waiting while the album artist is among its names, not first, undecided."""
    proposal = reordered(value, albumartist)
    decision = decisions.get(key(value))
    if proposal is None or decision == KEEP:
        return value, False
    if decision == SPLIT:
        return proposal, False
    if decision in (None, PENDING):
        return value, True
    return LYRION_SEPARATOR.join(names_of(decision)), False


def awaits_answer(credit, status, known, decisions):
    """Whether a question of the review still awaits its answer."""
    if status == ORDER:
        return decisions.get(key(credit)) in (None, PENDING)
    return resolve(credit, known, decisions)[1] in (PENDING, PROTECTED)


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
    if {joint.strip() for joint, _ in pieces(credit)[1:]} == {"&"}:
        return KEEP
    if "," not in credit:
        return KEEP if all(len(p) <= 3 for p in parts) else SPLIT
    if "/" not in credit and all(" " not in p for p in parts[:-1]):
        return KEEP
    return SPLIT
