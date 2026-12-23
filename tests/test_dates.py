import pytest

from samesamepdf.dates import BadDate, read, show


@pytest.mark.parametrize("stored, shown", [
    ("D:20250114093000Z", "14 January 2025, 09:30 UTC"),
    ("D:20250114093005+05'30'", "14 January 2025, 09:30:05 UTC+05:30"),
    ("2025-01-14T09:30:00-03:00", "14 January 2025, 09:30 UTC-03:00"),
    ("not a date", "not a date"), ("", "")])
def test_dates_are_shown_as_people_write_them(stored, shown):
    assert show(stored) == shown


@pytest.mark.parametrize("typed, stored", [
    ("14 January 2025 09:30", "2025-01-14T09:30:00+05:30"),
    ("Jan 14, 2025, 9:30 pm", "2025-01-14T21:30:00+05:30"),
    ("2025-01-14", "2025-01-14T00:00:00+05:30"),
    ("14 January 2025, 09:30 UTC", "2025-01-14T09:30:00Z"),
    ("14 January 2025, 09:30:05 UTC-03:00", "2025-01-14T09:30:05-03:00"),
    ("D:20250114093000Z", "D:20250114093000Z")])
def test_typed_dates_keep_the_time_zone(typed, stored):
    assert read(typed, "D:20240101000000+05'30'") == stored


@pytest.mark.parametrize("typed, day_first, stored", [
    ("14/03/2024", None, "2024-03-14"), ("03/14/2024", True, "2024-03-14"),
    ("3.4.2024 10:15", True, "2024-04-03"), ("3-4-2024", False, "2024-03-04"),
    ("2024/03/14", None, "2024-03-14"), ("05/05/2024", None, "2024-05-05")])
def test_dates_in_numbers(typed, day_first, stored):
    assert read(typed, day_first=day_first).startswith(stored)


def test_a_date_in_numbers_that_means_two_days_is_not_guessed():
    with pytest.raises(BadDate, match="two ways"):
        read("03/04/2024")


@pytest.mark.parametrize("value", ["D:20250114093005+05'30'", "D:20250114093000Z",
                                   "2025-07-01T00:00:00-03:00"])
def test_what_is_shown_can_be_typed_back(value):
    assert show(read(show(value))) == show(value)


@pytest.mark.parametrize("typed, why", [("30 February 2025", "no 30 February"),
                                        ("14 Foo 2025", "not a month"),
                                        ("14 May 2025 25:10", "not a time"),
                                        ("yesterday", "like 14 January")])
def test_a_wrong_date_says_what_is_wrong(typed, why):
    with pytest.raises(BadDate, match=why):
        read(typed)
