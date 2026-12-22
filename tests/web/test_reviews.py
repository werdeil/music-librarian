"""The split and dedupe reviews on the dashboard (web/reviews.py)."""
# pylint: disable=redefined-outer-name  # pytest fixtures
from functools import partial
import contextlib
import html
import json
import re
import threading
import time

import pytest

from music_librarian import scan
from music_librarian.core.log import Log
from music_librarian.dedupe import aliases
from music_librarian.media import fields
from music_librarian.split import decisions
from music_librarian.split.rules import pieces
from music_librarian.web import app as web
from music_librarian.web import library, reviews

EN = {"Accept-Language": "en"}


@pytest.fixture
def lib(tmp_path, make_track):
    make_track = partial(make_track, disc=1, disctotal=1)   # every album holds its number of discs
    root = tmp_path / "Music"
    for i in range(3):
        make_track(root / f"Queen/Jazz/0{i} T.m4a", title="T", artist="Queen", albumartist="Queen",
                   composer="Brian May/Roger Taylor")
    make_track(root / "Queen/Innuendo/01 Innuendo.m4a", title="Innuendo", artist="Queen",
               albumartist="Queen", composer="Brian May, Roger Taylor, Freddie Mercury")
    make_track(root / "Queen/Opera/01 Rhapsody.m4a", title="Rhapsody", artist="Queen",
               albumartist="Queen", composer="Freddie Mercury")
    for i in range(2):
        make_track(root / f"Beyoncé/Lemonade/0{i} T.m4a", title="T", artist="Beyoncé", albumartist="Beyoncé")
    make_track(root / "Beyonce/Single/01 T.mp3", title="T", artist="Beyonce", albumartist="Beyonce")
    for track in root.rglob("*.*"):
        fields.write(str(track), "year", ["1978"])
    scan.run(root, tmp_path / "state", Log())
    return root


@pytest.fixture
def d(lib, tmp_path, serve):
    return serve(lib, tmp_path / "state", tmp_path / "Inbox")


def page(d, url):
    return d.client.get(url, headers=EN).get_data(as_text=True)


def decided(d):
    return decisions.load(d.state / decisions.FILE, print)


def test_overview(d):
    text = page(d, "/reviews")
    assert '<span class="tile-value">2</span> <span>credits to settle</span>' in text
    assert '<span class="tile-value">1</span> <span>groups to settle</span>' in text
    assert "/reviews/split" in text and 'value="dedupe"' in text


def test_home_counts_the_same_questions(d, cta):
    text = page(d, "/")
    assert cta(text, "split") == (2, "/reviews/split/questions") and "<b>2</b> credits to split" in text
    assert cta(text, "dedupe") == (1, "/reviews/dedupe/questions") and "<b>1</b> artist to unify" in text
    assert "Import the Inbox" in text and "Split the credits" not in text        # four passes only
    badge = '<span class="count" title="Questions awaiting an answer">16</span>'   # 8 tracks without lyrics
    assert badge in page(d, "/library")


def test_split_question_then_the_next(d):
    text = page(d, "/reviews/split")
    assert "Question 1 of 2" in text and "Brian May/Roger Taylor" in text and "Tracks: 3" in text
    assert 'value="split" class="primary"' in text                      # the suggestion
    response = d.client.post("/reviews/split", data={"csrf": d.token, "credit": "Brian May/Roger Taylor",
                                                     "choice": "split", "position": "0"})
    assert decided(d) == {"brian may/roger taylor": "split"}
    text = page(d, response.location)
    assert "Recorded:" in text and "Brian May/Roger Taylor =&gt; split" in text
    assert "Brian May, Roger Taylor, Freddie Mercury" in text            # asked although its names are known


def test_split_question_shows_the_tags_today_and_each_answer(d):
    text = page(d, "/reviews/split")
    now = text[text.index("In the tags today"):text.index("Becomes")]
    assert '<span class="part whole">Brian May/Roger Taylor</span>' in now and "Composer · Tracks: 3" in now
    assert 'data-joint="/" aria-pressed="false"' in text and "Names: 2" in text and "Names: 1" in text
    assert 'name="names" value="Brian May; Roger Taylor" placeholder' in text
    assert 'class="review-choice suggested" data-joints' in text


def test_split_recorded_shows_the_names_written(d):
    response = d.client.post("/reviews/split", data={"csrf": d.token, "credit": "Brian May/Roger Taylor",
                                                     "choice": "split"})
    recorded = page(d, response.location).split('class="recorded panel panel-done"')[1].split("</form>")[0]
    assert '<span class="part known">Brian May</span><span class="part known">Roger Taylor</span>' in recorded


def test_split_typed_names_known(d):
    assert 'data-known="/reviews/split/known"' in page(d, "/reviews/split")

    def known(*names):
        return d.client.get("/reviews/split/known", query_string={"name": names}).get_json()["known"]
    assert known("Queen", "freddie  mercury", "Brian May", "Nobody") == ["Queen", "freddie  mercury"]
    d.client.post("/reviews/split", data={"csrf": d.token, "credit": "Brian May/Roger Taylor",
                                          "choice": "split"})
    assert known("Brian May", "Nobody") == ["Brian May"]                   # a name decided counts too


def test_dedupe_question_shows_what_each_spelling_becomes(d):
    text = page(d, "/reviews/dedupe")
    assert '<li data-name="Beyonce"><span class="part">Beyonce</span><span class="arrow">→</span>' in text
    assert '<li data-name="Beyoncé" hidden>' in text and "this group is not asked about again" in text


def test_pieces_keep_each_separator():
    assert pieces("Jon Secada, Emilio Estefan, Jr./Randall Barlow") == [
        ("", "Jon Secada"), (", ", "Emilio Estefan"), (", ", "Jr."), ("/", "Randall Barlow")]


def test_split_question_keeps_a_known_name_whole(lib, tmp_path, serve, make_track):
    make_track(lib / "Iron & Wine/Our Endless/01 T.m4a", title="T", artist="Iron & Wine",
               albumartist="Iron & Wine", disc=1, disctotal=1)
    make_track(lib / "Calexico/In The Reins/01 T.m4a", title="T", artist="Calexico Feat. Iron & Wine",
               albumartist="Calexico", disc=1, disctotal=1)
    scan.run(lib, tmp_path / "state", Log())
    for credit in ("Brian May/Roger Taylor", "Brian May, Roger Taylor, Freddie Mercury"):
        decisions.record(tmp_path / "state" / decisions.FILE, credit, "keep")
    text = page(serve(lib, tmp_path / "state", tmp_path / "Inbox"), "/reviews/split")
    assert 'name="names" value="Calexico; Iron &amp; Wine"' in text
    assert 'data-joint=" &amp; " aria-pressed="true"' in text
    assert 'value="names" class="primary"' in text


def test_split_question_about_the_order(lib, tmp_path, serve, make_track):
    make_track(lib / "Lizzo/Cuz I Love You/01 Tempo.m4a", title="Tempo", artist="Missy Elliott; Lizzo",
               albumartist="Lizzo", disc=1, disctotal=1)
    scan.run(lib, tmp_path / "state", Log())
    for credit in ("Brian May/Roger Taylor", "Brian May, Roger Taylor, Freddie Mercury"):
        decisions.record(tmp_path / "state" / decisions.FILE, credit, "keep")
    d = serve(lib, tmp_path / "state", tmp_path / "Inbox")
    text = page(d, "/reviews/split")
    assert "The album artist is among these artists, but not first." in text
    assert 'name="names" value="Lizzo; Missy Elliott"' in text
    assert 'value="names" class="primary"' in text
    assert ('<span class="part">Missy Elliott</span><span class="part">Lizzo</span></p>\n'
            '            <p class="muted">Names: 2</p>') in text
    assert ">Keep this order</button>" in text and "Keep whole" not in text
    d.client.post("/reviews/split", data={"csrf": d.token, "credit": "Missy Elliott; Lizzo",
                                          "choice": "names", "names": "Lizzo; Missy Elliott",
                                          "position": "0"})
    assert decided(d)["missy elliott; lizzo"] == "Lizzo; Missy Elliott"
    assert "No question left<" in page(d, "/reviews/split")


def test_split_answer_with_names_then_undo(d):
    d.client.post("/reviews/split", data={"csrf": d.token, "credit": "Brian May/Roger Taylor",
                                          "choice": "names", "names": "Brian May ; Roger Taylor",
                                          "position": "0"})
    assert decided(d) == {"brian may/roger taylor": "Brian May; Roger Taylor"}
    d.client.post("/reviews/split/undo", data={"csrf": d.token, "credit": "Brian May/Roger Taylor",
                                               "before": "", "position": "0"})
    assert not decided(d)


def test_split_later_skips(d):
    text = page(d, "/reviews/split?from=1")
    assert "Question 2 of 2" in text and "Brian May, Roger Taylor, Freddie Mercury" in text
    assert "Question 1 of 2" in page(d, "/reviews/split?from=2")             # past the end, the first


def test_split_answer_refused_without_a_decision(d):
    assert d.client.post("/reviews/split", data={"csrf": d.token, "credit": "X", "choice": "names",
                                                 "names": " ; "}).status_code == 400
    assert d.client.post("/reviews/split", data={"credit": "X", "choice": "split"}).status_code == 403


def names_shown(text):
    return html.unescape(re.search(r'name="names" value="([^"]*)"', text)[1])


def test_dedupe_question_then_unify(d):
    text = page(d, "/reviews/dedupe")
    assert "same name once normalized" in text and 'value="Beyoncé" checked' in text
    assert "<code>Beyoncé/Lemonade</code>" in text and "<code>Beyonce/Single</code>" in text
    response = d.client.post("/reviews/dedupe", data={"csrf": d.token, "position": "0", "choice": "unify",
                                                      "target": "Beyoncé", "names": names_shown(text)})
    assert aliases.load(d.state / aliases.FILE, print)[0] == {"beyonce": "Beyoncé"}
    text = page(d, response.location)
    assert "Beyonce =&gt; Beyoncé" in text and "No question left<" in text
    entries = html.unescape(re.search(r'name="entries" value="([^"]*)"', text)[1])
    d.client.post("/reviews/dedupe/undo", data={"csrf": d.token, "entries": entries, "position": "0"})
    assert aliases.load(d.state / aliases.FILE, print) == ({}, set())


def test_dedupe_different_and_other_spelling(d):
    text = page(d, "/reviews/dedupe")
    d.client.post("/reviews/dedupe", data={"csrf": d.token, "position": "0", "choice": "different",
                                           "names": names_shown(text)})
    assert aliases.load(d.state / aliases.FILE, print)[1] == {frozenset({"beyoncé", "beyonce"})}
    (d.state / aliases.FILE).unlink()
    d.client.post("/reviews/dedupe", data={"csrf": d.token, "position": "0", "choice": "unify",
                                           "target": "Beyoncé", "other": "Beyoncé Knowles",
                                           "names": names_shown(text)})
    assert aliases.load(d.state / aliases.FILE, print)[0] == {"beyoncé": "Beyoncé Knowles",
                                                             "beyonce": "Beyoncé Knowles"}


def test_dedupe_answer_to_a_group_changed_meanwhile_asked_again(d):
    text = page(d, "/reviews/dedupe")
    aliases.update(d.state / aliases.FILE, add=[("Beyonce", "=>", "Beyoncé")])
    response = d.client.post("/reviews/dedupe", data={"csrf": d.token, "position": "0", "choice": "different",
                                                      "names": names_shown(text)})
    assert response.status_code == 302 and "done" not in response.location
    assert aliases.load(d.state / aliases.FILE, print)[1] == set()
    assert json.loads(names_shown(text)) == ["Beyoncé", "Beyonce"]


def test_apply_the_answers_as_a_dry_run(d):
    d.client.post("/reviews/split", data={"csrf": d.token, "credit": "Brian May/Roger Taylor",
                                          "choice": "split", "position": "0"})
    d.client.post("/passes", data={"csrf": d.token, "command": "split"})
    [asked] = d.requests.pending()
    assert (asked.command, asked.apply) == ("split", False)


@pytest.mark.parametrize("review", ["split", "dedupe"])
def test_a_review_leads_back_and_previews_its_answers(d, review):
    text = page(d, f"/reviews/{review}")
    assert f'<a class="button" href="/reviews/{review}/questions">' in text
    assert f'name="command" value="{review}"' in text and 'name="review" value="1"' in text
    rules = {"split": "/reviews/split/decisions", "dedupe": "/reviews/dedupe/aliases"}[review]
    assert f'href="{rules}?review=1"' in text
    assert f'href="/reviews/{review}"' in page(d, f"{rules}?review=1")


def test_a_pass_asked_from_a_review_leads_back_to_it(d):
    asked = d.client.post("/passes", data={"csrf": d.token, "command": "split", "review": "1"})
    assert asked.headers["Location"].endswith("?review=1")
    d.requests.tick(Log())
    run = d.client.get(asked.headers["Location"])
    assert run.headers["Location"].endswith("?review=1")
    text = page(d, run.headers["Location"])
    assert 'href="/reviews/split"' in text and "Back to the review<" in text
    assert 'name="review" value="1"' in text


def test_a_review_without_question_says_so_on_the_overview(d):
    d.client.post("/reviews/dedupe", data={"csrf": d.token, "choice": "different",
                                           "names": names_shown(page(d, "/reviews/dedupe"))})
    text = page(d, "/reviews")
    assert "groups to settle" not in text and "No question left<" in text


def test_split_example_opens_its_album(d):
    assert '<a href="/library/album?folder=Queen/Jazz">' in page(d, "/reviews/split")


def test_counts_while_the_first_build_runs(d, monkeypatch):
    monkeypatch.setattr(library, "PATIENCE", 0.01)
    # the album list builds beside the blocked review build instead of waiting for it
    monkeypatch.setattr(library, "_one_build", contextlib.nullcontext())
    release = threading.Event()
    monkeypatch.setattr(reviews.Reviews, "_build", lambda self: release.wait(5) and None)
    client = web.create_app(d.ctx).test_client()
    try:
        text = client.get("/reviews", headers=EN).get_data(as_text=True)
        assert text.count(">Being worked out") == 1 and "credits to settle" not in text
        assert '<p class="muted">being worked out</p>' in text
        assert 'data-reload-when-built="/built?page=reviews_page"' in text
        assert client.get("/built?page=reviews_page").get_json()["ready"] is False
        for _ in range(100):                                # the album list does not wait on the reviews
            if client.get("/built?page=library_page").get_json()["ready"]:
                break
            time.sleep(0.05)
        assert client.get("/built?page=library_page").get_json() == {"ready": True, "percent": 100}
        assert "Being worked out" in client.get("/reviews/split", headers=EN).get_data(as_text=True)
        assert "No question left" not in client.get("/reviews/dedupe", headers=EN).get_data(as_text=True)
        token = re.search(r'name="csrf" value="([^"]+)"', text)[1]
        for kind in ("lyrics", "mixed"):
            client.post(f"/reviews/{kind}/switch", data={"csrf": token, "on": "0"})
        home = client.get("/", headers=EN).get_data(as_text=True)
        artists = home[home.index('data-card="artists"'):]
        assert 'data-check="split"' not in artists and 'data-check="dedupe"' not in artists
        assert '<span class="score" title="0 of 2 checks with nothing left"' in artists
    finally:
        release.set()


def test_recorded_answers_pages(d):
    aliases.update(d.state / aliases.FILE, add=[("Beyonce", "=>", "Beyoncé"), ("Queen", "!=", "Queens")])
    decisions.record(d.state / decisions.FILE, "Brian May/Roger Taylor", "split")
    decisions.record(d.state / decisions.FILE, "AC/DC", "keep")
    decisions.append_pending(d.state / decisions.FILE, ["A, B"])
    text = page(d, "/reviews")
    assert 'href="/reviews/dedupe/aliases">Answers (2)</a>' in text
    assert 'href="/reviews/split/decisions">Answers (3)</a>' in text
    text = page(d, "/reviews/dedupe/aliases")
    assert "<td>Beyonce</td><td>Beyoncé</td>" in text and "<td>Queen</td>" in text and "Queens" in text
    text = page(d, "/reviews/split/decisions")
    assert "<td>Brian May/Roger Taylor</td>" in text and "awaiting an answer" in text
    assert re.search(r"<td>AC/DC</td>\s*<td>Keep whole</td>", text)


def test_recorded_answers_pages_before_any_answer(d):
    assert "No line yet." in page(d, "/reviews/dedupe/aliases")
    assert "No line yet." in page(d, "/reviews/split/decisions")


def test_questions_put_off_counted_round_by_round(tmp_path, monkeypatch):
    clock = iter(range(1, 100))
    monkeypatch.setattr(reviews.time, "time", lambda: float(next(clock)))
    later = reviews.Postponed(tmp_path)

    def round_of(*put):
        for key in put:
            later.put("lyrics", key)
        times = later.times("lyrics")
        return later.seen("lyrics", sorted("abc", key=lambda k: times.get(k, 0.0)))
    assert [round_of(), round_of("a"), round_of("b"), round_of("c"), round_of("a"), round_of("b", "c")] == \
        [0, 1, 2, 0, 1, 0]


def test_a_review_switched_off_leaves_every_count(d, cta):
    badge = '<span class="count" title="Questions awaiting an answer">{n}</span>'
    text = page(d, "/reviews")
    assert badge.format(n=16) in text and 'aria-checked="true"' in text
    card = r'<section class="review-card review-todo">\s*<header>\s*<h2><svg.*?</svg>Credits to split'
    assert re.search(card, text)
    response = d.client.post("/reviews/split/switch", data={"csrf": d.token, "on": "0"})
    assert response.location.endswith("/reviews")
    text = page(d, "/reviews")
    assert badge.format(n=14) in text and 'class="review-card review-off"' in text
    assert '<span class="tile-value">2</span> <span>credits to settle</span>' in text      # still shown
    assert 'action="/reviews/split/switch"' in text and 'name="on" value="1"' in text
    home = page(d, "/")
    artists = home[home.index('data-card="artists"'):]
    assert cta(artists, "split") is None and cta(artists, "dedupe") == (1, "/reviews/dedupe/questions")
    assert '<span class="score" title="0 of 1 check with nothing left · 1 review switched off"' in artists
    assert ">0/1</span>" in artists
    d.client.post("/reviews/dedupe/switch", data={"csrf": d.token, "on": "0"})
    artists = page(d, "/")[page(d, "/").index('data-card="artists"'):]
    assert '<span class="score off" title="Reviews switched off"' in artists and ">–</span>" in artists
    assert 'class="cta-btn"' not in artists.split("</article>")[0]
    for kind in ("split", "dedupe"):
        d.client.post(f"/reviews/{kind}/switch", data={"csrf": d.token, "on": "1"})
    assert badge.format(n=16) in page(d, "/reviews")
    assert cta(page(d, "/"), "split") == (2, "/reviews/split/questions")
    assert d.client.post("/reviews/nothing/switch", data={"csrf": d.token, "on": "0"}).status_code == 404


def test_cards_with_the_most_left_first_and_those_switched_off_last(d):
    def titles():   # the albums with a release type to fix aside, every album of the library
        cards = r'<section class="review-card[^"]*">\s*<header>\s*<h2><svg.*?</svg>([^<]+)</h2>'
        return [title for title in re.findall(cards, page(d, "/reviews"))
                if title != "Albums with a release type to fix"]
    assert titles()[:3] == ["Tracks without lyrics", "Credits to split", "Artists to unify"]
    d.client.post("/reviews/lyrics/switch", data={"csrf": d.token, "on": "0"})
    assert titles()[0] == "Credits to split" and titles()[-1] == "Tracks without lyrics"


def titles(text):
    return [html.unescape(name) for name in re.findall(r'<span class="work-title">([^<]+)</span>', text)]


def later_from(text):
    """The place the Later form of a question's page goes on from."""
    return re.search(r'class="review-later">.*?name="from" value="(\d+)"', text, re.S)[1]


def test_the_split_list_opens_each_question(d):
    text = page(d, "/reviews/split/questions")
    assert '<span class="tile-value">2</span> <span>credits to settle</span>' in text
    assert titles(text) == ["Brian May/Roger Taylor", "Brian May, Roger Taylor, Freddie Mercury"]
    assert re.findall(r'<li><a href="([^"]+)">', text) == ["/reviews/split?from=0", "/reviews/split?from=1"]
    assert '<a class="button primary" href="/reviews/split?from=0">Review</a>' in text
    assert "3 tracks" in text and "1 track<" in text and "Composer" in text
    assert 'href="/reviews/split/decisions">Answers (0)</a>' in text and 'value="split"' in text
    assert '<a class="button primary" href="/reviews/split/questions">See the list</a>' in page(d, "/reviews")


def test_the_dedupe_list_opens_each_question(d):
    text = page(d, "/reviews/dedupe/questions")
    assert titles(text) == ["Beyoncé / Beyonce"] and "same name once normalized" in text
    assert '<li><a href="/reviews/dedupe?from=0">' in text
    assert "tags: 6" in text                                                 # artist and album artist
    assert '<a class="button" href="/reviews/dedupe/questions">' in page(d, "/reviews/dedupe")


def test_a_question_opened_from_the_list_keeps_its_place(lib, tmp_path, make_track, serve):
    make_track(lib / "Queen/News/01 Spread.m4a", title="Spread", artist="Queen", albumartist="Queen",
               composer="Freddie Mercury & Brian May", disc=1, disctotal=1)
    scan.run(lib, tmp_path / "state", Log())
    d = serve(lib, tmp_path / "state", tmp_path / "Inbox")
    first, second, third = titles(page(d, "/reviews/split/questions"))
    text = page(d, "/reviews/split?from=1")
    assert second in html.unescape(text) and later_from(text) == "1"
    later = html.unescape(re.search(r'name="later" value="([^"]+)"', text)[1])
    response = d.client.post("/reviews/split/later", data={"csrf": d.token, "later": later, "from": "1"})
    assert response.location.endswith("/reviews/split?from=1")
    assert third in html.unescape(page(d, response.location))
    listed = page(d, "/reviews/split/questions")
    assert titles(listed) == [first, third, second] and listed.count('<span class="badge">later</span>') == 1
    assert listed.index('<span class="badge">later</span>') > listed.index(html.escape(second))
    response = d.client.post("/reviews/split", data={"csrf": d.token, "credit": third, "choice": "keep",
                                                     "from": "1"})
    assert "from=1" in response.location
    assert second in html.unescape(page(d, response.location))           # the one now in its place
    response = d.client.post("/reviews/split/undo", data={"csrf": d.token, "credit": third, "before": "",
                                                          "from": "1"})
    assert response.location.endswith("/reviews/split?from=1")
    assert later_from(page(d, "/reviews/split?from=2")) == "0"           # from the last place: the first


def put_off_first(d):
    """Put off the question the split review asks first."""
    later = html.unescape(re.search(r'name="later" value="([^"]+)"', page(d, "/reviews/split"))[1])
    d.client.post("/reviews/split/later", data={"csrf": d.token, "later": later, "from": "0"})


def test_a_review_all_put_off_starts_over(d):
    first, second = titles(page(d, "/reviews/split/questions"))
    put_off_first(d)
    listed = page(d, "/reviews/split/questions")
    assert titles(listed) == [second, first] and listed.count('<span class="badge">later</span>') == 1
    put_off_first(d)
    listed = page(d, "/reviews/split/questions")
    assert titles(listed) == [first, second] and '<span class="badge">later</span>' not in listed
    assert "split" not in json.loads((d.state / reviews.LATER).read_text(encoding="utf-8"))
