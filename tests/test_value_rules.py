"""Tests for pom.value_rules' `nearest`: a number past an end its rule includes gives that end; anything else has none. (What each rule
accepts and rejects is tested through the settings, in test_config.py and test_defaults.py.)"""
import math

import pytest

from pom import setting_rules, value_rules
from pom.value_rules import above_zero, any_number, at_least, below_one, count, not_negative, percent, whole_at_least


@pytest.mark.parametrize("rule, value, nearest", [
    (at_least(2), 1.5, 2.0),
    (not_negative(), -3, 0.0),
    (percent(), 250, 100.0),
    (below_one(), -0.1, 0.0),
    (whole_at_least(3), 1, 3),
    (count(), -4, 1),
])
def test_a_number_past_an_included_end_gets_that_end(rule, value, nearest):
    assert rule.nearest(value) == nearest


@pytest.mark.parametrize("rule, value", [
    (percent(), 0),               # 0 is not in "above 0", so there is no nearest number to give
    (below_one(), 1.0),           # nor is 1 in "below 1"
    (not_negative(), math.inf),   # no upper end
    (not_negative(), math.nan),
    (at_least(2), "1"),
    (at_least(2), True),          # a boolean is never a number
    (count(), 2.5),               # not a whole number
])
def test_anything_else_has_no_nearest(rule, value):
    assert rule.nearest(value) is None


def test_a_rule_with_no_included_ends_has_no_nearest_at_all():
    assert above_zero().nearest is None and any_number().nearest is None


@pytest.mark.parametrize("value, good", [(3, True), (2.5, True), (-1, True), (True, False), (math.nan, False), (math.inf, False),
                                         (None, False), ("3", False)])
def test_is_number_is_a_real_finite_number_never_a_boolean(value, good):
    assert value_rules.is_number(value) is good


def test_no_module_writes_its_own_number_check():
    """One check for the whole Printer (Design Audit 04 item 3): a module that wants to know "is this a number?" imports is_number."""
    from pathlib import Path
    source = Path(value_rules.__file__).parent
    copies = [str(path.relative_to(source)) for path in source.rglob("*.py") if path.name != "value_rules.py"
              and ("def _is_number" in path.read_text(encoding="utf-8") or "def is_number" in path.read_text(encoding="utf-8"))]
    assert copies == []


def test_a_function_is_anything_that_can_be_called():
    rule = value_rules.function()
    assert rule.read(len) is len and rule.nearest is None
    with pytest.raises(value_rules.ValueRejected):
        rule.read(5)


def test_the_old_names_still_work():
    assert setting_rules.SettingRule is value_rules.ValueRule and setting_rules.above_zero is value_rules.above_zero
    assert value_rules.SettingRejected is value_rules.ValueRejected and value_rules.SettingCorrected is value_rules.ValueCorrected


@pytest.mark.parametrize("good", [[], ["^a"], ("^whisper: a round ", r"\d+ words", "x|y")])
def test_a_list_of_patterns_is_text_python_can_compile(good):
    assert value_rules.list_of_patterns().read(good) == tuple(good)


@pytest.mark.parametrize("bad", ["^a", [1], ["^a", None], ["("], ["fine", "[unclosed"], {"a": 1}])
def test_a_list_of_patterns_refuses_anything_else_and_a_pattern_that_will_not_compile(bad):
    with pytest.raises(value_rules.ValueRejected):
        value_rules.list_of_patterns().read(bad)


@pytest.mark.parametrize("bad", [[1.0, math.nan], [math.inf], [2, True]])
def test_a_list_of_numbers_holds_only_real_finite_numbers(bad):
    with pytest.raises(value_rules.ValueRejected):
        value_rules.list_of_numbers().read(bad)
