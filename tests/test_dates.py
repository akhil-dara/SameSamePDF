import pytest

from samesamepdf.dates import BadDate, read, show
from samesamepdf.metadata import iso_date, pdf_date


@pytest.mark.parametrize("stored, shown", [
    ("D:20250114093000Z", "14 January 2025, 09:30 UTC"),
    ("D:20250114093005+05'30'", "14 January 2025, 09:30:05 UTC+05:30"),
    ("2025-01-14T09:30:00-03:00", "14 January 2025, 09:30 UTC-03:00"),
    ("D:20250114093000", "14 January 2025, 09:30"), ("D:20250114", "14 January 2025"),
    ("2025-01-14", "14 January 2025"), ("D:2025", "2025"), ("D:202501", "January 2025"),
    ("2017124", "2017124"), ("D:20250114093000Z00'00'", "14 January 2025, 09:30 UTC"),
    ("D:20250114093000Z'", "14 January 2025, 09:30 UTC"),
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


@pytest.mark.parametrize("typed, before, stored", [
    ("14 January 2025 09:30", "D:20240101000000", "2025-01-14T09:30:00"),
    ("14 January 2025 09:30", "", "2025-01-14T09:30:00"),
    ("14 January 2025", "", "2025-01-14"), ("14 January 2025", "D:20240101", "2025-01-14"),
    ("14 January 2025", "2024-01-01T00:00:00", "2025-01-14T00:00:00"),
    ("14 January 2025 09:30", "D:20240101", "2025-01-14T09:30:00")])
def test_no_time_zone_or_time_is_made_up(typed, before, stored):
    assert read(typed, before) == stored


@pytest.mark.parametrize("typed, old, stored", [
    ("2025-01-14T09:30:00Z", "D:20240101000000+00'00'", "D:20250114093000+00'00'"),
    ("2025-01-14T09:30:00Z", "D:20240101000000Z", "D:20250114093000Z"),
    ("2025-01-14T09:30:00Z", "D:20240101000000Z00'00'", "D:20250114093000Z00'00'"),
    ("2025-01-14T09:30:00Z", "D:20240101000000Z00'00", "D:20250114093000Z00'00"),
    ("2025-01-14T09:30:00-03:30", "D:20240101000000Z", "D:20250114093000-03'30'"),
    ("2025-01-14T09:30:00-03:30", "D:20240101000000+01'00", "D:20250114093000-03'30"),
    ("2025-01-14T09:30:00-03:30", "D:20240101000000+0100", "D:20250114093000-0330"),
    ("2025-01-14T09:30:00-03:00", "D:20240101000000+01", "D:20250114093000-03"),
    ("2025-01-14T09:30:00-03:30", "D:20240101000000+01", "D:20250114093000-03'30"),
    ("2025-01-14T09:30:00", "D:20240101000000", "D:20250114093000"),
    ("2025-01-14", "D:20240101", "D:20250114"),
    ("2025-01-14T09:30:00+05:30", "", "D:20250114093000+05'30'")])
def test_a_date_is_spelled_like_the_one_it_replaces(typed, old, stored):
    assert pdf_date(typed, old) == stored
    assert show(stored) == show(typed)


@pytest.mark.parametrize("typed, old, stored", [
    ("2025-01-14T09:30:00Z", "2024-01-01T00:00:00+00:00", "2025-01-14T09:30:00+00:00"),
    ("D:20250114093000+00'00'", "2024-01-01T00:00:00Z", "2025-01-14T09:30:00Z"),
    ("2025-01-14T09:30:00", "2024-01-01T00:00:00", "2025-01-14T09:30:00"),
    ("D:20250114", "2024-01-01", "2025-01-14"),
    ("2025-01-14T09:30:00Z", "", "2025-01-14T09:30:00Z")])
def test_a_date_in_xmp_is_spelled_like_the_one_it_replaces(typed, old, stored):
    assert iso_date(typed, old) == stored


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


@pytest.mark.parametrize("typed, stored", [
    ("2024", "2024"), ("2024-05", "2024-05"), ("May 2024", "2024-05"), ("sept. 2024", "2024-09"),
    ("D:202405", "D:202405"), ("5 May 2024", "2024-05-05")])
def test_a_date_can_say_only_a_year_or_a_month(typed, stored):
    assert read(typed) == read(typed, "2023") == read(typed, "D:202311") == stored


@pytest.mark.parametrize("typed", ["0000", "2024-13", "Mayday 2024", "20245"])
def test_other_numbers_are_no_dates(typed):
    with pytest.raises(BadDate):
        read(typed)
