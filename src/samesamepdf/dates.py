"""Dates the way people read and type them, next to the way files store them."""
from __future__ import annotations

import re
from datetime import datetime

from .metadata import only_day, only_part, parse_date

MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December")
_MONTH = {name[:n].lower(): i for i, name in enumerate(MONTHS, 1) for n in range(3, 10)}
_ZONE = r"(?:\s*(Z|UTC|GMT)|\s*(?:UTC|GMT)?\s*([+-])(\d{1,2}):?(\d{2})?)?"
_TIME = r"(?:[\s,T]+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(am|pm)?" + _ZONE + r")?\s*$"
_FORMS = (
    re.compile(r"\s*(?P<y>\d{4})[-/.](?P<m>\d{1,2})[-/.](?P<d>\d{1,2})" + _TIME, re.IGNORECASE),
    re.compile(r"\s*(?P<d>\d{1,2})[-/.](?P<m>\d{1,2})[-/.](?P<y>\d{4})" + _TIME, re.IGNORECASE),
    re.compile(r"\s*(?P<d>\d{1,2})(?:st|nd|rd|th)?\s+(?P<m>[a-z]{3,9})\.?,?\s+(?P<y>\d{4})" + _TIME,
               re.IGNORECASE),
    re.compile(r"\s*(?P<m>[a-z]{3,9})\.?\s+(?P<d>\d{1,2})(?:st|nd|rd|th)?,?\s+(?P<y>\d{4})" + _TIME,
               re.IGNORECASE),
)


_MONTH_ONLY = re.compile(r"([a-z]{3,9})\.?,? (\d{4})", re.IGNORECASE)


class BadDate(ValueError):
    pass


def show(text: str) -> str:
    """A stored date as people write it, or the text itself if it is not a date.

    It says what the file says: the time zone stored there, and none if there is none.
    """
    d = parse_date(text) if text else None
    if d is None:
        return text
    if part := only_part(text):
        return f"{MONTHS[d.month - 1]} {part[0]}" if part[1] else part[0]
    out = f"{d.day} {MONTHS[d.month - 1]} {d.year}"
    if only_day(text):
        return out
    out += f", {d.hour:02}:{d.minute:02}"
    if d.second:
        out += f":{d.second:02}"
    if d.tzinfo is None:
        return out
    minutes = round(d.utcoffset().total_seconds() / 60)
    if not minutes:
        return out + " UTC"
    return out + f" UTC{'+' if minutes > 0 else '-'}{abs(minutes) // 60:02}:{abs(minutes) % 60:02}"


def read(text: str, before: str = "", day_first: bool | None = None) -> str:
    """A typed date in the form that is stored. Raises BadDate with what is wrong.

    before: the value being replaced; its time zone is used when none is typed. If that has none
            either, the date gets none, and with no value before it a day alone stays a day.
    day_first: how to read 03/04/2025, if that is known
    """
    if text.startswith("D:") and parse_date(text):
        return text
    text = " ".join(text.split())
    if len(text) > 80:
        raise BadDate("Write the date like 14 January 2025, 09:30.")
    if only_part(text) and parse_date(text):
        return text
    if (m := _MONTH_ONLY.fullmatch(text)) and m[1].lower() in _MONTH:
        return f"{m[2]}-{_MONTH[m[1].lower()]:02}"
    m = next(filter(None, (f.match(text) for f in _FORMS)), None)
    if not m:
        if re.search(r"\d:\d\d(:\d\d)?\s*(am|pm)?\s*[A-Za-z]{2,5}\s*$", text, re.IGNORECASE):
            raise BadDate("Write the time zone as a number, like 14 January 2025, 09:30 UTC-05:00.")
        raise BadDate("Write the date like 14 January 2025, 09:30.")
    y, d, month = int(m["y"]), int(m["d"]), m["m"]
    month = int(month) if month.isdigit() else _MONTH.get(month.lower())
    if m.re is _FORMS[1] and month and d <= 12:
        if day_first is None and month <= 12 and d != month:
            raise BadDate(f"“{text.split()[0]}” can be read in two ways. Write the date like "
                          "14 January 2025, 09:30.")
        if month > 12 or day_first is False:
            d, month = month, d
    if not month or month > 12:
        raise BadDate(f"“{m['m']}” is not a month.")
    hour, minute, second, half, utc, sign, zh, zm = m.groups()[-8:]
    no_time = hour is None
    hour, minute, second = int(hour or 0), int(minute or 0), int(second or 0)
    if half:
        hour = hour % 12 + 12 * (half.lower() == "pm")
    try:
        datetime(y, month, d)
    except ValueError:
        raise BadDate(f"There is no {d} {MONTHS[month - 1]} {y}.") from None
    if hour > 23 or minute > 59 or second > 59:
        raise BadDate(f"{hour:02}:{minute:02} is not a time of day.")
    old = parse_date(before) if before else None
    if no_time and (old is None or only_day(before) or only_part(before)):
        return f"{y:04}-{month:02}-{d:02}"
    out = f"{y:04}-{month:02}-{d:02}T{hour:02}:{minute:02}:{second:02}"
    if utc:
        return out + "Z"
    if sign:
        if int(zh) * 60 + int(zm or 0) > 14 * 60 or int(zm or 0) > 59:
            raise BadDate(f"There is no time zone UTC{sign}{zh}{':' + zm if zm else ''}.")
        return out + f"{sign}{int(zh):02}:{int(zm or 0):02}"
    zone = old.isoformat()[-6:] if old and old.tzinfo else ""
    return out + ("Z" if zone == "+00:00" else zone)
