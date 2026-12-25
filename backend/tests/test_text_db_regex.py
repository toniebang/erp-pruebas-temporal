"""``CONTROL_CHARS_DB_REGEX`` (literal) es el mismo conjunto que ``has_control_chars``."""

from apps.core.text import CONTROL_CHARS_DB_REGEX, control_chars_db_regex


def test_db_regex_matches_the_service_rule():
    assert control_chars_db_regex() == CONTROL_CHARS_DB_REGEX
