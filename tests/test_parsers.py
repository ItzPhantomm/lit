import pytest

from handlers.utility import parse_duration, safe_eval


def test_parse_duration():
    assert parse_duration("10s") == 10
    assert parse_duration("5m") == 300
    assert parse_duration("2h30m") == 9000
    assert parse_duration("1d 12h") == 129600

    with pytest.raises(ValueError):
        parse_duration("abc")
    with pytest.raises(ValueError):
        parse_duration("0s")
    with pytest.raises(ValueError):
        parse_duration("999d")


def test_safe_eval():
    assert safe_eval("2 + 3 * 4") == "14"
    assert safe_eval("sqrt(144)") == "12.0"

    with pytest.raises(Exception):
        safe_eval("__import__('os').system('id')")
    with pytest.raises(ValueError):
        safe_eval("1" * 300)
