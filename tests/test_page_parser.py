"""Unit tests for page selection parsing and formatting."""

import pytest

from smartbook.page_parser import format_page_list, parse_page_selection


def test_parse_single_page_and_ranges():
    assert parse_page_selection("5", 25) == [5]
    assert parse_page_selection("10-13", 25) == [10, 11, 12, 13]
    assert parse_page_selection("10 to 12", 25) == [10, 11, 12]
    assert parse_page_selection("2, 5, 10-12, 5", 25) == [2, 5, 10, 11, 12]


def test_parse_invalid_inputs():
    with pytest.raises(ValueError):
        parse_page_selection("", 25)
    with pytest.raises(ValueError):
        parse_page_selection("20-10", 25)
    with pytest.raises(ValueError):
        parse_page_selection("0-5", 25)
    with pytest.raises(ValueError):
        parse_page_selection("10-30", 25)
    with pytest.raises(ValueError):
        parse_page_selection("abc", 25)


def test_format_page_list():
    assert format_page_list([]) == "None"
    assert format_page_list([5]) == "5"
    assert format_page_list([1, 2, 3, 5, 10, 11, 12]) == "1-3, 5, 10-12"
