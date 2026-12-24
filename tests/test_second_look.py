"""Whether something else on a page looks different: a rounding is no difference, all else is."""
import pytest
from conftest import raw_pdf

from samesamepdf import render, verify

DPI = 150 / 72


@pytest.fixture(params=["whole", "strips"])
def way(request, monkeypatch):
    """Pages are compared in one picture or, if they are huge, in strips."""
    if request.param == "strips":
        monkeypatch.setattr(verify, "MOST_PIXELS", 100_000)
    assert len(verify._pieces(page(), DPI)) == (6 if request.param == "strips" else 1)


def page(x=72.0, more=b""):
    return render.open_pdf(raw_pdf(
        b"%s BT /F1 12 Tf %.7f 200 Td (Some words in a line) Tj 0 -40 Td (And more) Tj ET"
        % (more, x)))[0]


def differ(a, b, boxes=()):
    return verify.result(verify.difference_steps(a, b, boxes, DPI, verify.MOST_PIECES))[0]


def test_a_rounding_is_no_difference(way):
    # Two places as good as the same, with a letter that falls on one pixel or on the next.
    here, there = 72.0, 72.3
    first = render.image(page(here), DPI)
    while there - here > 1e-5:
        middle = (here + there) / 2
        if (render.image(page(middle), DPI) != first).any():
            there = middle
        else:
            here = middle
    assert (render.image(page(there), DPI) != first).any()
    assert differ(page(here), page(there)) == 0
    assert differ(page(here), page(71.7)) > 100


def test_one_shade_at_the_edge_of_a_large_letter_is_no_difference(way):
    """Large letters are drawn as shapes, and a rounding changes some of their edges by 1 of 255."""
    def large(x):
        return page(more=b"BT /F1 90 Tf %.7f 60 Td (Large) Tj ET" % x)

    one, other = (render.image(large(x), DPI).astype(int) for x in (20, 20.0002))
    assert abs(one - other).max() == 1
    assert differ(large(20), large(20.0002)) == 0
    assert differ(large(20), large(20.1)) > 100


@pytest.mark.parametrize("more", [
    b"0.2 w 20 20 m 60 20 l S", b"1 0 0 rg 300 100 1 1 re f", b"0.99 g 0 0 400 100 re f 0 g",
    b"BT /F1 3 Tf 390 290 Td (.) Tj ET", b"BT /F1 6 Tf 0 0 Td (i) Tj ET"],
    ids=["thin line", "dot", "faint area", "full stop", "corner"])
def test_what_is_small_is_still_seen(way, more):
    assert differ(page(), page(more=more)) > 0
    assert differ(page(more=more), page()) > 0


def test_a_small_shift_is_still_seen(way):
    assert differ(page(), page(72.2)) > 0
    assert differ(page(), page(72.2), boxes=[(70, 150, 250, 220)]) == 0


def test_a_difference_at_the_edge_of_a_strip_is_still_seen(monkeypatch):
    """The second look moves everything up a little, so it can be in the strip before."""
    monkeypatch.setattr(verify, "MOST_PIXELS", 100_000)
    pieces = verify._pieces(page(), DPI)
    for top, bottom in pieces:
        for row in {top, top + 1, bottom - 2, bottom - 1}:
            y = 300 - (row + 0.5) / DPI
            assert differ(page(), page(more=b"300 %.4f 30 0.4 re f" % (y - 0.2))) > 0, row
