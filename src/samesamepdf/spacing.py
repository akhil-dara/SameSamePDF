"""Divides text that stands in columns into rows, from how regular its spacing is.

A table without lines between its rows is still regular. The lines of text in a cell are close
together, and text only goes on in the next line where a word had no room. From the last line of a
row to the first one of the next it is the same everywhere, and the cells of a row begin, end, or
have their middle at one height. Of all ways to divide the text into rows, the one with the fewest
exceptions from this is looked for. If another one is nearly as good, nothing is said.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import NamedTuple

NUMBER = re.compile(r"[-+(]?\W?\s?\d[\d\s.,:/%)-]*\W?")
MOST_APART = 1.8        # font sizes between two lines of text that wrap, as wide as web pages set them
MOST_HEIGHTS = 14       # heights of text that are looked at above and below a line
MOST_LINES = 12         # heights of text in one row
MOST_TEXTS = 400        # around a line. More of them are no table that somebody reads

# What counts against a way to divide the text into rows.
EMPTY, MOST_EMPTY = 1.0, 2.0    # a cell without text, and all of a row
BROKEN = 2.0            # a line goes on in the next one although there was room
DIGITS = 3.0            # a number goes on in another number, in each column
NUMBERED = 1.0          # words go on in a number that had no room, in each column. Headings stand like that too
CAPITAL = 0.5           # text goes on with a capital, or a row begins without one
UNEVEN, NEARLY = 2.5, 0.4       # a row is further from the next one than others, or a bit
STYLE = 2.5             # text goes on in another font or size, and not in each row
OTHER = 1.0             # the cells of a row do not stand to each other as in other rows
OUTSIDE = 1.0           # some lines of text above or below are no rows, but stand further away
OPEN = 0.3              # a row ends where its text could go on
CLEAR = 1.0             # how much better one way has to be than all others
FAR = 3.0               # so much better that it does not matter if a row ends where its text could go on
SURE = 5.0              # so much better that nothing else has to be asked


class Text(NamedTuple):
    """What stands in a cell on one line."""
    left: float
    right: float
    base: float
    size: float
    first: float        # width of its first word, with a space before it
    words: str
    style: tuple        # its font and size
    line: object        # the line of text on the page that it is in, maybe with that of other cells

    @property
    def number(self) -> bool:
        return bool(NUMBER.fullmatch(self.words))

    @property
    def capital(self) -> bool | None:
        c = next((c for c in self.words if c.isalnum()), "")
        return None if not c or c.isalpha() and c.upper() == c.lower() else not c.islower()


def texts(line) -> list[Text]:
    """What stands in a line of text. Cells can be so close together that they are in one line.

    A small mark leaves a character without text in its line, and an accent of its own can have no width.
    Text without any width is in no cell.
    """
    if (found := vars(line).get("cells")) is None:
        size, shown = line.main.height, [c for c in line.chars if not c.text.isspace()]
        cuts = [k for k in range(1, len(shown)) if shown[k].x0 - shown[k - 1].x1 > 0.5 * size]
        found = line.cells = []
        for a, b in zip([0, *cuts], [*cuts, len(shown)]) if shown else ():
            some, k = shown[a:b], 1
            while k < len(some) and some[k].x0 - some[k - 1].x1 < 0.12 * size and max(some[k].text, default="") < "\u2e80":
                k += 1          # each character of Chinese or Japanese text can begin a line
            right = max(c.x1 for c in some)
            if right - some[0].x0 > 0.01:
                found.append(Text(some[0].x0, right, line.base, size, some[k - 1].x1 - some[0].x0 + 0.25 * size,
                                  "".join(c.text for c in some), ((some[0].op or line.main).font.name, round(size, 1)), line))
    return found


def heights(some: list[Text]) -> list[list[Text]]:
    """Text by its height, from the top."""
    out: list[list[Text]] = []
    for t in sorted(some, key=lambda t: -t.base):
        if out and out[-1][0].base - t.base < 0.25 * t.size:
            out[-1].append(t)
        else:
            out.append([t])
    return out


class Block:
    """Text around a height, as far as it stands in the same columns."""

    def __init__(self, bands: list[list[Text]], at: int, ends=None):
        """ends: tells whether something is between two heights that ends a table."""
        self.columns: list[list[float]] = []
        self.whole = self._fits(bands[at])
        first = last = at
        ways, count = {-1, 1}, len(bands[at])
        while ways and self.whole:
            # What is nearer comes first. A text above or below that is as wide as several columns is no cell.
            way = min(ways, key=lambda w: abs(bands[k][0].base - bands[at][0].base) if 0 <= (
                k := (first if w < 0 else last) + w) < len(bands) else math.inf)
            k, near = (first - 1, first) if way < 0 else (last + 1, last)
            if not 0 <= k < len(bands) or abs(k - at) > MOST_HEIGHTS or count + len(bands[k]) > MOST_TEXTS:
                ways.discard(way)
                continue
            far = abs(bands[k][0].base - bands[near][0].base)
            if far > 5 * bands[near][0].size or ends and ends(bands[min(k, near)], bands[max(k, near)], self.columns) \
                    or not self._fits(bands[k]):
                ways.discard(way)
                continue
            count += len(bands[k])
            first, last = min(first, k), max(last, k)
        self.at = at - first
        self.columns.sort()
        self.bands = [[(self._column(t), t) for t in band] for band in bands[first:last + 1]] if self.whole else []

    def shows_table(self, found, heading: list[Text], centred: bool = False) -> bool:
        """Whether there is enough to see that the text is a table, and its row is not only the best of bad ways.

        Any text can be divided somehow. Two columns of prose are as regular as a table, and so are a list or a form.
        heading: the text right above the line that the block ends at.
        centred: the cells of the row are known to stand in the middle of its height.
        """
        rows = self.bands[found.table[0]:found.table[1] + 1]
        own = self.bands[found.first:found.last + 1]
        over = [[k for k, (a, b) in enumerate(self.columns) if min(b, t.right) > max(a, t.left)] for t in heading]
        titles = len({k for k, *more in filter(None, over) if not more}) > 1        # each stands over a column of its own
        if sum(len(band) > 1 for band in rows) + titles < 3 or found.cost > 0:
            return False
        if len(own) == 1:                   # one text alone could as well go on with the line above it
            return len(own[0]) > 1 or found.apart
        cells: dict[int, list] = {}
        for band in own:
            for c, t in band:
                cells.setdefault(c, []).append(t)
        if len(cells) < 2 or all(len(band) < 2 for band in own) and not centred or any(
                entry(up.words, low.words) for some in cells.values() for up, low in zip(some, some[1:])):
            return False
        if all(len(some) > 1 for some in cells.values()):       # they could be two rows, if the text does not go on
            return all(t.capital is False for some in cells.values() for t in some[1:])
        steps = [up[0][1].base - low[0][1].base for up, low in zip(self.bands, self.bands[1:])]
        inner = max(steps[found.first:found.last])
        around = [steps[k] for k in (found.first - 1, found.last) if 0 <= k < len(steps)]
        close = around and all(inner < step - 0.9 for step in around)
        return bool(close) or not any(t.capital or t.number for some in cells.values() for t in some[1:])

    def _column(self, t: Text) -> int:
        """The column that a text is in."""
        return max(range(len(self.columns)), key=lambda k: min(self.columns[k][1], t.right) - max(self.columns[k][0], t.left))

    def _fits(self, band: list[Text]) -> bool:
        """Whether each text of a height is in a column of its own. The columns get as wide as their text."""
        columns, used = [list(c) for c in self.columns], set()
        for t in band:
            over = [k for k, c in enumerate(columns) if min(c[1], t.right) - max(c[0], t.left) > 0]
            if len(over) > 1 or over and over[0] in used:
                return False
            if over:
                c = columns[over[0]]
                c[0], c[1] = min(c[0], t.left), max(c[1], t.right)
            else:
                columns.append([t.left, t.right])
            used.add(over[0] if over else len(columns) - 1)
        self.columns = columns
        return True


def _rooms(block: Block, more: list[Text]) -> list[tuple[float, float]]:
    """For each column how wide its text gets, and what the next column leaves for it at least.

    more: text of other rows of the same table.
    """
    out, inside = [], [t for band in block.bands for _, t in band]
    for c, (left, right) in enumerate(block.columns):
        own = [t for band in block.bands for k, t in band if k == c]
        beside = [t for band in block.bands if len(band) > 1 for k, t in band if k == c]
        beside += [t for t in more if [k for k, (a, b) in enumerate(block.columns) if t.left < b and a < t.right] == [c]]
        after, room = sorted((t for t in (*inside, *more) if t.left >= right), key=lambda t: t.left), 0.0
        next_ = [t for t in after if t.left < after[0].right]
        if next_ and max(t.left for t in own) - left < 3 > next_[-1].left - next_[0].left and max(
                t.right for t in next_) - min(t.right for t in next_) > 3:
            room = 0.6 * (next_[0].left - left)     # both columns begin at the left, so text could be as wide
        out.append((max(t.right - t.left for t in beside or own), room))
    return out


def _full(up: Text, low: Text, room: tuple[float, float]) -> bool:
    """Whether a line of text had no room for the first word of the next one."""
    needs = up.right - up.left + low.first
    return up.words[-1:] in "-\u00ad\u2010" or needs > max(room[0], up.right - up.left, low.right - low.left) - 0.3 * up.size \
        and needs > room[1]


def entry(up: str, low: str) -> bool:
    """Whether a line is an entry like the one above it, and not text that goes on: a sign, or the same pattern
    of letters and digits, as codes have it."""
    def pattern(words):
        return "".join("9" if c.isdigit() else "a" if c.isalpha() else c for c in words)
    return not any(c.isalnum() for c in low) or any(c.isdigit() for c in low) and pattern(up) == pattern(low)


def _named(block: Block) -> set[tuple[int, tuple, tuple]]:
    """The changes from one style to another that are usual in a column, as from a name to its description.

    Then no text of the second style is without one of the first over it. Under a heading it is.
    """
    seen: Counter = Counter()
    alone = set()
    last: dict[int, tuple[Text, tuple]] = {}        # column -> the text above, and the style it began with
    for band in block.bands:
        for c, t in band:
            up, start = last.get(c, (None, t.style))
            if up is None or up.base - t.base > MOST_APART * max(t.size, up.size) or t.style != up.style and t.style == start:
                start = t.style
                alone.add((c, t.style))
            elif t.style != up.style:
                seen[c, up.style, t.style] += 1
            last[c] = t, start
    return {(c, a, b) for (c, a, b), n in seen.items() if n > 1 and (c, b) not in alone}


def _one(block: Block, rooms: list) -> dict[tuple[int, int], tuple[float, int, set]]:
    """What is unusual about each piece of the block as one row, how many cells it has, and how they stand to each other."""
    bands, out = block.bands, {}
    named = _named(block)
    begins = [any(t.capital for band in bands for k, t in band if k == c) for c in range(len(rooms))]
    for i in range(len(bands)):
        cells: dict[int, list] = {}         # column -> [first text, last text, step, first height, last height]
        broken, late, small, digits, large, changed = Counter(), False, 0, Counter(), Counter(), 0.0
        for j in range(i, min(len(bands), i + MOST_LINES)):
            fine = True
            for c, t in bands[j]:
                cell = cells.get(c)
                if cell is None:
                    cells[c] = [t, t, 0.0, j]
                    late = late or j > i
                    small += begins[c] and t.capital is False
                    continue
                up, step = cell[1], cell[1].base - t.base
                if step > MOST_APART * max(t.size, up.size) or cell[2] and abs(step - cell[2]) > 1:
                    fine = False            # lines of one cell are close together, and all as far apart
                    break
                room = _full(up, t, rooms[c])
                if t.number:
                    digits[c] = max(digits[c], DIGITS if up.number else NUMBERED if room else BROKEN)
                elif not room:
                    broken[c] += 1
                if t.style != up.style and (c, up.style, t.style) not in named:
                    changed = STYLE
                large[c] += bool(t.capital)
                cell[1:3] = t, step
            if not fine:
                break
            size, ways = bands[i][0][1].size, set()
            if not late:
                ways.add("top")
            if len(bands[j]) == len(cells):
                ways.add("bottom")
            middles = [(a.base + b.base) / 2 for a, b, *_ in cells.values()]
            if max(middles) - min(middles) < 0.15 * size:
                ways.add("middle")
            if ways:
                odd = BROKEN * max(broken.values(), default=0) + sum(digits.values()) + changed
                out[i, j] = odd + CAPITAL * min(2, max(large.values(), default=0)) + CAPITAL * min(1, small), len(cells), ways
    return out


class Found(NamedTuple):
    """The row that a height of text is in."""
    first: int          # its first and its last height in the block
    last: int
    sure: bool          # nothing else has to be asked
    step: float         # from its last line to the first one of the next row, if several rows tell that, or 0
    table: tuple[int, int]      # the first and the last height of the rows around it that are as far apart
    cost: float = 0.0           # what counts against these rows, above one for each of them
    apart: bool = False         # more space is between these rows than between the lines of one of them


class Ways:
    """All ways to divide a block into rows, and what counts against each of them."""

    def __init__(self, block: Block, more: list[Text] | None = None):
        self.block, bands = block, block.bands
        self.steps = [up[0][1].base - low[0][1].base for up, low in zip(bands, bands[1:])]
        rooms = _rooms(block, more or [])
        self.rows = _one(block, rooms)
        self.open = [self._goes_on(k, rooms) for k in range(len(self.steps))]
        usual: list[float] = []
        for step in sorted(self.steps):
            if not usual or step - usual[-1] > 0.3:
                usual.append(step)
        self.usual = usual or [0.0]

    def _goes_on(self, k: int, rooms: list) -> float:
        """Whether the text above a gap could go on below it."""
        bands = self.block.bands
        above, below = dict(bands[k]), dict(bands[k + 1])
        return OPEN * any(c in below and _full(t, below[c], rooms[c]) and not below[c].number
                          and self.steps[k] < MOST_APART * t.size for c, t in above.items())

    def costs(self, outside: bool = True):
        """For each kind of table: (what a row costs, what a gap costs, what is above a row, what is below it, how far
        rows are apart).

        outside: whether lines at the top and at the end can be words that are not in the table.
        """
        bands, n, columns = self.block.bands, len(self.block.bands), len(self.block.columns)
        full = [k for k, band in enumerate(bands) if len(band) > 1]
        for way in ("top", "middle", "bottom"):
            row = {k: odd + min(MOST_EMPTY, EMPTY * (columns - cells)) + OTHER * (way not in ways)
                   for k, (odd, cells, ways) in self.rows.items()}
            begins: list[list] = [[] for _ in range(n)]
            for (i, j), cost in row.items():
                begins[i].append((j, cost))
            for usual in self.usual:
                gap = [(0.0 if (off := abs(s - usual)) < 0.3 else NEARLY if off < 0.9 else UNEVEN) + o
                       for s, o in zip(self.steps, self.open)]
                # Words above and below a table begin where its first column does.
                far = [outside and s > usual + 0.9 for s in self.steps]
                above, below = [math.inf] * (n + 1), [math.inf] * n
                above[0] = below[-1] = 0.0
                for i in range(n):
                    if full and 0 < i <= full[0] and far[i - 1] and not bands[i - 1][0][0]:
                        above[i] = min(above[i], OUTSIDE)
                    for j, cost in begins[i]:
                        above[j + 1] = min(above[j + 1], above[i] + cost + (gap[j] if j < n - 1 else 0.0))
                for k in range(n - 2, -1, -1):
                    below[k] = min((cost + below[j] for j, cost in begins[k + 1]), default=math.inf) + gap[k]
                    if full and k >= full[-1] and far[k] and not bands[k + 1][0][0]:
                        below[k] = min(below[k], OUTSIDE)
                yield row, gap, above, below, usual

    def around(self, at: int) -> Found | None:
        """The row that a height is in, if that is clear."""
        best: dict[tuple[int, int], tuple] = {}
        for costs in self.costs():
            row, _, above, below, _ = costs
            for (i, j), cost in row.items():
                if i <= at <= j and (whole := above[i] + cost + below[j]) < best.get((i, j), (math.inf,))[0]:
                    best[i, j] = whole, costs
        found = sorted(best, key=lambda k: best[k][0])
        better = best[found[1]][0] - best[found[0]][0] if len(found) > 1 else math.inf
        if not found or better < CLEAR:
            return None
        (first, last), (row, gap, above, below, usual) = found[0], best[found[0]][1]

        def next_to(i, j, way, most):
            """The row above (-1) or below (1) another one, if its distance is no less usual than this."""
            if way < 0:
                far, some = i and gap[i - 1], [(above[a] + row[a, i - 1], a, i - 1) for a in range(i) if (a, i - 1) in row]
            else:
                some = [(row[j + 1, b] + below[b], j + 1, b) for b in range(j + 1, len(below)) if (j + 1, b) in row]
                far = some and gap[j]
            return min(some)[1:] if some and far <= most else None

        def table(most):
            """This row, with those above and below it."""
            out = [(first, last)]
            for way in (-1, 1):
                k = (first, last)
                while k := next_to(*k, way, most):
                    out.append(k)
            return out
        rows = table(NEARLY + OPEN)
        regular = [k for k in table(OPEN * (better > FAR)) if self.rows[k][0] == 0 and self.rows[k][1] > 1]
        step = 0.0
        if len(rows) > 2:           # the next row can be closer, if all of them are equally high
            step = min((s for s in (self.steps[last:last + 1] + self.steps[first - 1:first] * (first > 0)) if abs(s - usual) < 0.3), default=usual)
            if (low := next_to(first, last, 1, math.inf)) and self.rows[low][1] > 1:
                step = min(step, self.steps[last])
        inner, begins = max((s for i, j in rows for s in self.steps[i:j]), default=0.0), {i for i, _ in rows}
        between = [self.steps[j] for _, j in rows if j + 1 in begins]
        return Found(first, last, better > SURE or len(regular) > 1, step, (min(rows)[0], max(rows)[1]),
                     sum(row[k] for k in rows) - len(rows), bool(inner and between) and min(between) > inner + 0.9)

    def several(self) -> bool | None:
        """Whether the block is several rows and not one, if that is clear."""
        n = len(self.block.bands)
        one, more = math.inf, math.inf
        for row, _, above, below, _ in self.costs(outside=False):
            one = min(one, row.get((0, n - 1), math.inf))
            more = min(more, min((above[i] + cost + below[j] for (i, j), cost in row.items() if j - i < n - 1), default=math.inf))
        full = sum(len(band) > 1 for band in self.block.bands)
        if one <= more - CLEAR:
            return False
        return True if more <= one - CLEAR and full > 1 and more <= 0.5 * n else None
