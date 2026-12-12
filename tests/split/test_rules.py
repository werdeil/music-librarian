"""Which credits are split, kept or left for a decision."""
import pytest

from music_librarian.split.rules import (KEEP, PENDING, PROTECTED, SPLIT, decided_names, fragments, grouped,
                                         key, known_names, ordered, reordered, resolve,
                                         guests_to_add, rewrite, split_answer, suggest,
                                         title_guests, title_without_feat)

KNOWN = known_names(["AC/DC", "Earth, Wind & Fire", "The Beatles", "John Lennon, Malcolm Young",
                     "Calexico Feat. Iron & Wine"],
                    ["John Lennon", "Paul McCartney", "John Lennon/Paul McCartney", "Malcolm Young"])


@pytest.mark.parametrize("credit, names, status", [
    ("AC/DC", ["AC/DC"], KEEP),                                     # an album artist
    ("earth,  wind & fire", ["earth,  wind & fire"], KEEP),         # case and spaces aside
    ("John Lennon/Paul McCartney", ["John Lennon/Paul McCartney"], PENDING),   # known names, no decision
    ("David Guetta feat. Sia", ["David Guetta feat. Sia"], PENDING),
    ("Bach, Johann Sebastian", ["Bach, Johann Sebastian"], PENDING),
    ("Malcolm Young/Angus Young", ["Malcolm Young/Angus Young"], PENDING),  # one fragment unknown
    ("Prince", ["Prince"], KEEP),
    ("John Lennon, Malcolm Young", ["John Lennon, Malcolm Young"], PROTECTED),  # album artist of known names
    ("Calexico Feat. Iron & Wine", ["Calexico Feat. Iron & Wine"], PROTECTED),  # album artist with a feat.
])
def test_resolve(credit, names, status):
    assert resolve(credit, KNOWN, {}) == (names, status)


def test_aggregates_are_not_known_names():
    assert "john lennon/paul mccartney" not in KNOWN


@pytest.mark.parametrize("credit, parts", [
    ("David Guetta feat. Sia", ["David Guetta", "Sia"]),
    ("Daft Punk Ft. Pharrell Williams", ["Daft Punk", "Pharrell Williams"]),
    ("Moby featuring Gwen Stefani", ["Moby", "Gwen Stefani"]),
    ("Jay-Z Feat Kanye West", ["Jay-Z", "Kanye West"]),
    ("Rihanna FEAT. Drake", ["Rihanna", "Drake"]),
    ("Eman (feat. KNLO)", ["Eman", "KNLO"]),
    ("Bob Sinclar & Cutee B Feat. Gary Pine & Dollarman",
     ["Bob Sinclar", "Cutee B", "Gary Pine", "Dollarman"]),
    ("Defeat Ft Me", ["Defeat Ft Me"]),                             # ft without its dot
    ("Earth (band)", ["Earth (band)"]),
    ("Simon & Garfunkel", ["Simon", "Garfunkel"]),
    ("R&B Stars", ["R&B Stars"]),                                   # & between spaces only
])
def test_fragments_of_a_feat(credit, parts):
    assert fragments(credit) == parts


def test_a_run_of_spaces_is_read_at_once():
    assert fragments("A" + " " * 100_000 + "feat. B") == ["A", "B"]
    assert fragments("(ft. " + " " * 100_000) == ["(ft."]


@pytest.mark.parametrize("credit, answer", [
    ("Calexico Feat. Iron & Wine", "Calexico; Iron & Wine"),        # a known name kept whole
    ("Earth, Wind & Fire feat. John Lennon", "Earth, Wind & Fire; John Lennon"),
    ("Bob Sinclar & Cutee B Feat. Gary Pine", SPLIT),
    ("Iron & Wine", SPLIT),                                         # never the whole credit
])
def test_split_answer(credit, answer):
    known = KNOWN | known_names(["Iron & Wine"], [])
    assert split_answer(credit, known) == answer


def test_grouped_marks_the_joined_fragments():
    known = KNOWN | known_names(["Iron & Wine"], [])
    assert grouped("Calexico Feat. Iron & Wine", known) == [
        ("", "Calexico", False), (" Feat. ", "Iron", False), (" & ", "Wine", True)]


def test_a_feat_split_once_decided():
    assert rewrite("Eman (feat. KNLO)", KNOWN, {key("Eman (feat. KNLO)"): "split"}) == ("Eman; KNLO", [])


@pytest.mark.parametrize("decision, names, status", [
    ("keep", ["Malcolm Young/Angus Young"], KEEP),
    ("split", ["Malcolm Young", "Angus Young"], SPLIT),
    ("Malcolm Young; Angus Young; Bon Scott", ["Malcolm Young", "Angus Young", "Bon Scott"], SPLIT),
    ("?", ["Malcolm Young/Angus Young"], PENDING),
])
def test_decision_wins(decision, names, status):
    assert resolve("Malcolm Young/Angus Young", KNOWN, {"malcolm young/angus young": decision}) \
        == (names, status)


def test_decision_overrides_a_known_name():
    assert resolve("AC/DC", KNOWN, {"ac/dc": "split"}) == (["AC", "DC"], SPLIT)


@pytest.mark.parametrize("value, new, pending", [
    ("John Lennon/Paul McCartney", "John Lennon; Paul McCartney", []),
    ("John Lennon/Paul McCartney; John Lennon", "John Lennon; Paul McCartney", []),
    ("John Lennon; Paul McCartney", None, []),                      # already split
    ("AC/DC; Malcolm Young", None, []),
    ("John Lennon/Paul McCartney; Bach, J.S.", "John Lennon; Paul McCartney; Bach, J.S.",
     [("Bach, J.S.", PENDING)]),
    ("Bach, J.S.", None, [("Bach, J.S.", PENDING)]),
    ("John Lennon, Malcolm Young", None, [("John Lennon, Malcolm Young", PROTECTED)]),
])
def test_rewrite(value, new, pending):
    assert rewrite(value, KNOWN, {key("John Lennon/Paul McCartney"): "split"}) == (new, pending)


@pytest.mark.parametrize("credit, hint", [
    ("AC/DC", KEEP),
    ("Angus Young/Malcolm Young", SPLIT),
    ("Bach, Johann Sebastian", KEEP),
    ("Crosby, Stills, Nash & Young", KEEP),
    ("Maurice White, Verdine White", SPLIT),
    ("Holland, Dozier", KEEP),
    ("Holland, Paul McCartney", SPLIT),                             # a known fragment
    ("Unknown feat. Nobody", SPLIT),
    ("Hall & Oates", KEEP),                                         # & alone, no fragment known
    ("Paul McCartney & Wings", SPLIT),
])
def test_suggest(credit, hint):
    assert suggest(credit, KNOWN) == hint


def test_a_protected_credit_suggested_kept_unless_a_feat():
    assert suggest("John Lennon, Malcolm Young", KNOWN, protected=True) == KEEP
    assert suggest("Calexico Feat. Iron & Wine", KNOWN, protected=True) == SPLIT


def test_decided_names():
    assert decided_names({"angus young/malcolm young": "split", "bach, j.s.": "keep",
                          "goffin/king": "Gerry Goffin; Carole King", "x/y": "?"}) == \
        {"angus young", "malcolm young", "bach, j.s.", "gerry goffin", "carole king"}


def test_a_decision_settles_a_protected_credit():
    credit = "John Lennon, Malcolm Young"
    assert resolve(credit, KNOWN, {key(credit): "split"}) == (["John Lennon", "Malcolm Young"], SPLIT)
    assert resolve(credit, KNOWN, {key(credit): "keep"}) == ([credit], KEEP)


@pytest.mark.parametrize("value, proposal", [
    ("Big Pun; Fat Joe; Jennifer Lopez", "Jennifer Lopez; Big Pun; Fat Joe"),
    ("big pun; JENNIFER LOPEZ", "JENNIFER LOPEZ; big pun"),          # case aside
    ("Jennifer Lopez; Big Pun", None),                              # first already
    ("Big Pun; Fat Joe", None),                                     # not among them
    ("Jennifer Lopez", None),
])
def test_reordered(value, proposal):
    assert reordered(value, "Jennifer Lopez") == proposal


@pytest.mark.parametrize("decision, written, asked", [
    (None, "Big Pun; Jennifer Lopez", True),
    ("?", "Big Pun; Jennifer Lopez", True),
    ("keep", "Big Pun; Jennifer Lopez", False),
    ("split", "Jennifer Lopez; Big Pun", False),
    ("Jennifer Lopez;Big Pun ; Fat Joe", "Jennifer Lopez; Big Pun; Fat Joe", False),
])
def test_ordered(decision, written, asked):
    decided = {} if decision is None else {key("Big Pun; Jennifer Lopez"): decision}
    assert ordered("Big Pun; Jennifer Lopez", "Jennifer Lopez", decided) == (written, asked)


@pytest.mark.parametrize("title, named", [
    ("I'll Still Kill (feat. Akon)", ["Akon"]),
    ("Tempo (Feat. Missy Elliott)", ["Missy Elliott"]),
    ("Ma Meilleure Ennemie ft. Coldplay", ["Coldplay"]),
    ("Fire [feat. Young Buck & Nicole Scherzinger] (Remix)", ["Young Buck", "Nicole Scherzinger"]),
    ("Defeat", []),
    ("Song featuring", []),
])
def test_title_guests(title, named):
    assert title_guests(title) == named


@pytest.mark.parametrize("title, artists, added, cleaned", [
    ("I'll Still Kill (feat. Akon)", ["50 Cent"], ["Akon"], "I'll Still Kill"),
    ("Tempo (Feat. Missy Elliott)", ["Lizzo; Missy Elliott"], [], "Tempo"),
    ("Fire [feat. Young Buck & Nicole Scherzinger] (Remix)", ["50 Cent; Young Buck"], ["Nicole Scherzinger"],
     "Fire (Remix)"),
    ("Boogie (feat. Earth, Wind & Fire)", ["A; Earth, Wind & Fire"], [], "Boogie"),
    ("Song ft. Iron & Wine, B (Live)", ["A; Iron & Wine"], ["B"], "Song (Live)"),
    ("Defeat", ["X"], [], "Defeat"),
])
def test_the_guests_moved_to_the_artist(title, artists, added, cleaned):
    assert guests_to_add(title, artists) == added
    assert title_without_feat(title) == cleaned
