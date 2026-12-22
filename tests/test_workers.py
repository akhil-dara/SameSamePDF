"""With helper processes a search or a replacement gives the same as without, only sooner."""
import io
import time

import pikepdf
import pytest
from conftest import ARIAL, arial_pdf, operators, paragraphs, resave, standard
from test_shared import letterhead

from samesamepdf import verify, workers
from samesamepdf.document import Document
from samesamepdf.verify import result
from samesamepdf.workers import Helpers

how_many = workers.how_many


@pytest.fixture(scope="module", autouse=True)
def two_helpers():
    """However busy the computer is that runs the tests."""
    with pytest.MonkeyPatch.context() as m:
        m.setattr(workers, "how_many", lambda size: 2)
        yield


def long_document() -> bytes:
    """Pages of several kinds: some share a form or a font, so they cannot be changed apart."""
    out = pikepdf.new()
    parts = [paragraphs(), standard(), operators(), operators(), paragraphs(justify=True)]
    if ARIAL.exists():
        parts.append(arial_pdf("Total for the year", "word"))
    for data in (*parts, *parts):
        with pikepdf.open(io.BytesIO(data)) as pdf:
            out.pages.extend(pdf.pages)
    form = out.pages[3].obj.Resources.XObject.X
    for page in out.pages:
        if "/XObject" in page.obj.Resources:
            page.obj.Resources.XObject.X = form
    out.pages.append(out.pages[-1])     # one page twice over with the very same font
    page = out.pages[-1].obj
    page.Contents = out.make_stream(page.Contents.read_bytes())
    buf = io.BytesIO()
    out.save(buf)
    return buf.getvalue()


@pytest.fixture(scope="module")
def data():
    return long_document()


@pytest.fixture(scope="module")
def helpers(data, two_helpers):
    h = started(Document(data))
    yield h
    h.close()


def started(doc) -> Helpers:
    h, until = Helpers(doc), time.monotonic() + 90
    while not h.ready and time.monotonic() < until:
        time.sleep(0.02)
    assert h.ready
    return h


def search(doc, helpers, query, match_case=False) -> dict:
    """What the window does with the answers."""
    found = {}
    asked = helpers.search(doc, list(range(doc.page_count)), query, match_case)
    assert sorted(p for pages in asked.values() for p in pages) == list(range(doc.page_count))
    for f in asked:
        for page, words in helpers.answer(f):
            if words:
                doc.learn(page, words)
                found[page] = doc.find_on(page, query, match_case, read=False)
                assert found[page] is not None      # so nothing has to be read here
    return {p: hits for p, hits in found.items() if hits}


def alone(data, query, match_case=False, steps=()) -> dict:
    doc = Document(data)
    for step in steps:
        doc.replace_all(*step)
    return {p: hits for p in range(doc.page_count)
            if (hits := doc.find_on(p, query, match_case))}


@pytest.mark.parametrize("query", ["the", "review the budget for", "Inside", "THE BUDGET", "no such"])
def test_a_search_finds_the_same(data, helpers, query):
    doc = Document(data)
    assert search(doc, helpers, query) == alone(data, query)
    assert search(doc, helpers, query, True) == alone(data, query, True)


def test_a_search_sees_what_was_changed(data, helpers):
    doc = Document(data)
    doc.replace_all("Tuesday", "Friday")
    assert search(doc, helpers, "Friday") == alone(data, "Friday", steps=[("Tuesday", "Friday")])
    assert not search(doc, helpers, "Tuesday")
    doc.undo()
    assert search(doc, helpers, "Tuesday") == alone(data, "Tuesday")


def test_helpers_are_told_about_added_letters():
    """Every page needs the same new letter in the same font; only the first may add it."""
    if not ARIAL.exists():
        pytest.skip("needs Arial")
    one = Document(arial_pdf("Total for the year", "word"))
    pdf = pikepdf.open(io.BytesIO(one.base))
    for _ in range(11):
        pdf.pages.append(pdf.pages[0])
        page = pdf.pages[-1].obj
        page.Contents = pdf.make_stream(page.Contents.read_bytes())
    buf = io.BytesIO()
    pdf.save(buf)
    a, b = Document(buf.getvalue()), Document(buf.getvalue())
    asked = []
    h = started(b)
    ask = h.replace
    h.replace = lambda doc, pages, *args: asked.append(len(pages)) or ask(doc, pages, *args)
    try:
        ours, theirs = {}, {}
        assert a.replace_all("Total", "Quiz", said=ours) \
            == b.replace_all("Total", "Quiz", helpers=h, said=theirs) == (12, [])
    finally:
        h.close()
    assert len(ours) == 1 and list(ours) == list(theirs)
    assert a.state.changes == b.state.changes and a.state.touched == b.state.touched
    assert asked == [12, 12 - 1 - workers.document.CLASHES]


@pytest.mark.parametrize("query, new", [
    ("the", "our"),                                     # a little on nearly every page
    ("the budget for", "every one of the accounts of"),     # over two lines, and longer
    ("Inside a form", "Within a form"),                 # one form that several pages draw
    ("Total for", "Quiz about"),                        # letters that a shared font lacks
    ("line", "ж"),                                      # cannot be done
])
def test_a_replacement_comes_to_the_same(data, helpers, query, new):
    a, b = Document(data), Document(data)
    for doc in (a, b):
        doc.replace_all("Milk", "Rice")                 # not the first change
    seen = []
    one = a.replace_all(query, new)
    two = b.replace_all(query, new, helpers=helpers, progress=lambda i, n: seen.append((i, n)))
    assert one == two and (one[0] or one[1])
    assert a.state.changes == b.state.changes and a.state.touched == b.state.touched
    parts = [[(s.kind, s.label, s.page, s.place, s.before, s.after) for s in d.steps]
             for d in (a, b)]
    assert parts[0] == parts[1]
    assert len(a.undo_stack) == len(b.undo_stack)
    assert seen[-1] == (a.page_count - 1, a.page_count)
    for page in range(a.page_count):
        assert a.words(page).lines == b.words(page).lines
        assert a.words(page).lines == tuple(
            line.text for line in Document(b.output()).page_text(page).lines)
    b.take_back(b.steps)        # every step can be done again and taken back
    assert b.output() == b.base


def test_a_replacement_can_be_stopped(data, helpers):
    doc = Document(data)
    assert doc.replace_all("the", "our", helpers=helpers,
                           progress=lambda i, n: i < 3) == (0, [])
    assert doc.output() == doc.base and not doc.undo_stack and not doc.modified


def test_everything_works_when_helpers_break_down(data):
    doc = Document(data)
    h = started(doc)
    try:
        for p in list(h.pool._processes.values()):
            p.kill()
        want = Document(data)
        assert doc.replace_all("the", "our", helpers=h) == want.replace_all("the", "our")
        assert doc.state.changes == want.state.changes and not h.ready
        assert not h.search(doc, [0, 1], "the", False) or not h.ready
    finally:
        h.close()


def test_helpers_end_with_the_document(data):
    h = started(Document(data))
    running = list(h.pool._processes.values())
    assert running
    h.close()
    for p in running:
        p.join(10)
        assert not p.is_alive()


def test_there_are_no_more_helpers_than_the_computer_has_room_for(monkeypatch):
    monkeypatch.setattr(workers.os, "cpu_count", lambda: 12)
    monkeypatch.setattr(workers, "_free_memory", lambda: 16 << 30)
    assert how_many(5 << 20) == workers.MOST
    monkeypatch.setattr(workers, "_free_memory", lambda: 1 << 30)
    assert 0 < how_many(5 << 20) < workers.MOST
    assert how_many(400 << 20) == 0
    monkeypatch.setattr(workers.os, "cpu_count", lambda: 2)
    assert how_many(1000) == 0


def longer(a: bytes, b: bytes) -> int:
    if not a:
        raise ValueError("empty")
    return len(a) + len(b)


def quits(a: bytes) -> str:
    if workers.multiprocessing.parent_process():
        workers.os._exit(3)
    return "done here"


def test_work_that_is_done_apart():
    steps = workers.apart(longer, b"12345", b"678")
    assert next(steps) is None      # the caller is free in the meantime
    assert result(steps) == 8
    assert result(workers.apart(quits, b"x")) == "done here"
    with pytest.raises(ValueError):
        result(workers.apart(longer, b" "[:0], b"1"))
    workers.apart(longer, b"1", b"2").close()       # nobody wants to know any more


def test_the_check_is_the_same_when_part_of_it_is_done_apart(data, monkeypatch):
    doc = Document(data)
    doc.replace_all("Milk", "Rice")
    after = doc.output()
    broken = after.replace(b"endstream", b"endstraem", 1)
    monkeypatch.setattr(verify, "LARGE", 0)
    for new in (after, broken):
        try:
            want = verify.compare(data, new, doc.state.touched)
        except Exception as exc:
            with pytest.raises(type(exc)):
                list(verify.compare_steps(data, new, doc.state.touched, apart=True))
            continue
        *steps, got = verify.compare_steps(data, new, doc.state.touched, apart=True)
        assert got == want and all(isinstance(s, tuple) for s in steps)


def test_a_file_that_was_repaired(data):
    broken = resave(standard()).replace(b"startxref\n", b"startxref\n9", 1)
    doc = Document(broken)
    assert doc.repaired
    h = started(doc)
    try:
        assert search(doc, h, "page") == alone(broken, "page")
    finally:
        h.close()


def test_a_header_on_every_page_is_replaced_once_by_helpers_too():
    """It is not in the document yet when the helpers are asked about the other pages."""
    data = letterhead(30)
    helpers = started(Document(data))
    try:
        for query, new in (("report", "reports"), ("Body", "Body text"), ("e", "ee")):
            a, b, where = Document(data), Document(data), set()
            one = a.replace_all(query, new)
            assert one == b.replace_all(query, new, helpers=helpers, where=where)
            assert not one[1] and where == set(range(30))
            for page in range(30):
                assert a.words(page).lines == b.words(page).lines
            assert a.words(29).lines == tuple(
                t.replace(query, new) for t in Document(data).words(29).lines)
    finally:
        helpers.close()
