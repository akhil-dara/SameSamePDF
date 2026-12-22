"""Comparing two lists in a time that stays short, whatever the lists hold."""
from __future__ import annotations

from difflib import Match, SequenceMatcher

MOST = 3_000_000        # steps for one comparison, about a third of a second


class Matcher(SequenceMatcher):
    """difflib, except that it stops looking for what is left in common after so many steps.

    Its time can grow with the third power of the length. What has not been compared by then
    counts as changed. spent: [steps], to share between comparisons.
    """

    def __init__(self, a, b, most: int = MOST, spent: list | None = None):
        self.most, self.spent = most, [0] if spent is None else spent
        super().__init__(None, a, b, autojunk=False)

    def find_longest_match(self, alo=0, ahi=None, blo=0, bhi=None):
        ahi, bhi = len(self.a) if ahi is None else ahi, len(self.b) if bhi is None else bhi
        self.spent[0] += ahi - alo + sum(len(self.b2j.get(x, ())) for x in self.a[alo:ahi])
        if self.spent[0] > self.most:
            return Match(alo, blo, 0)
        return super().find_longest_match(alo, ahi, blo, bhi)


def opcodes(a, b, most: int = MOST) -> list[tuple]:
    """How to turn one sequence into the other, in the form that difflib uses.

    What both have in common at their ends is set aside first, which is all there is to do for
    most edits.
    """
    p, s, least = 0, 0, min(len(a), len(b))
    while p < least and a[p] == b[p]:
        p += 1
    while s < least - p and a[-1 - s] == b[-1 - s]:
        s += 1
    out = [("equal", 0, p, 0, p)] if p else []
    for tag, i, j, k, m in Matcher(a[p:len(a) - s], b[p:len(b) - s], most).get_opcodes():
        out.append((tag, i + p, j + p, k + p, m + p))
    if s:
        out.append(("equal", len(a) - s, len(a), len(b) - s, len(b)))
    return out
