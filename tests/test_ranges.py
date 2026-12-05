import pytest

from zf80.induction import exit_replacements, reductions
from zf80.ir import Binary, Jump
from zf80.lower import lower
from zf80.optimize import optimize, tidied
from zf80.parser import parse
from zf80.ranges import FULL, value_ranges
from zf80.tuning import tuned


def main_of(source, tune=False):
    module = optimize(lower(parse(source)))
    return (tuned(module) if tune else module).functions["main"]


def returned_range(source):
    function = main_of(source)
    ranges = value_ranges(function)
    (returned,) = function.blocks[-1].terminator.values
    return ranges.get(returned, FULL)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param("create b 1 allot : main b c@ ;", (0, 255), id="byte-read"),
        pytest.param("create b 2 allot : main b @ ;", FULL, id="cell-read"),
        pytest.param("create b 1 allot : main b c@ 7 + ;", (7, 262), id="add"),
        pytest.param("create b 1 allot : main b c@ 300 + 5 - ;", (295, 550), id="sub"),
        pytest.param("create b 1 allot : main b c@ 7 - ;", FULL, id="sub-may-wrap"),
        pytest.param("create b 2 allot : main b @ 15 and ;", (0, 15), id="and"),
        pytest.param("create b 1 allot : main b c@ 256 or ;", (0, 511), id="or"),
        pytest.param("create b 1 allot : main b c@ u2/ ;", (0, 127), id="shift"),
        pytest.param("create b 2 allot : main b @ b @ + ;", FULL, id="add-may-wrap"),
        pytest.param(
            "create b 1 allot : main b c@ dup 9 < if drop 20 then ;",
            (9, 255),
            id="both-arms-of-a-comparison",
        ),
        pytest.param(
            "create b 1 allot : main b c@ dup 9 = if 1+ then ;",
            (0, 255),
            id="equality-pins-one-arm",
        ),
        pytest.param(
            "create b 1 allot : main b c@ dup if 1- then ;",
            (0, 254),
            id="a-tested-value-is-not-zero-inside",
        ),
        pytest.param("create b 1 allot : main b c@ b c@ * ;", (0, 65025), id="product"),
        pytest.param("create b 2 allot : main b @ 3 * ;", FULL, id="product-may-wrap"),
        pytest.param("create b 1 allot : main b c@ 7 + 3 u/ ;", (2, 87), id="quotient"),
        pytest.param("create b 2 allot : main b @ 7 umod ;", (0, 6), id="remainder"),
        pytest.param(
            "create b 1 allot : main b c@ 900 umod ;",
            (0, 255),
            id="remainder-of-something-smaller-than-the-divisor",
        ),
        pytest.param(
            "create b 1 allot : main 100 b c@ u/ ;",
            FULL,
            id="quotient-by-what-may-be-zero",
        ),
        pytest.param(
            "create b 1 allot : main b c@ 1000 um* nip ;",
            (0, 3),
            id="high-cell-of-a-product",
        ),
        pytest.param(": main 0 100 times 3 + next ;", FULL, id="unbounded-total"),
        pytest.param(
            ": main 0 begin 5 + dup 999 > until ;",
            (5, 1004),
            id="total-bounded-by-its-exit-test",
        ),
    ],
)
def test_value_ranges_bounds_the_result(source, expected):
    assert returned_range(source) == expected, (
        f"the result should be known to lie within {expected}"
    )


def loop_parameter_ranges(source, tune=False, function=None):
    function = function or main_of(source, tune)
    ranges = value_ranges(function)
    headers = {
        b.terminator.target for b in function.blocks if isinstance(b.terminator, Jump)
    }
    return sorted(
        ranges[param]
        for block in function.blocks
        if block.name in headers
        for param in block.params
    )


@pytest.mark.parametrize(
    ("source", "tune", "expected"),
    [
        pytest.param(
            ": main 300 times next ;", False, [(0, 300)], id="counter-runs-down-to-zero"
        ),
        pytest.param(
            ": main 0 31 times i 1+ times 1+ next next ;",
            False,
            [(0, 31), (0, 31), FULL, FULL],
            id="inner-count-taken-from-the-outer-index",
        ),
        pytest.param(
            ": main 3 begin dup 1024 < while 7 + repeat ;",
            False,
            [(3, 1030)],
            id="while-loop-stops-growing-at-its-test",
        ),
    ],
)
def test_value_ranges_bounds_loop_parameters(source, tune, expected):
    assert loop_parameter_ranges(source, tune) == expected, (
        f"the loop parameters should be bounded by {expected}"
    )


def test_ranges_inside_a_guarded_block_are_narrower_than_outside():
    function = main_of(
        "create b 1 allot create c 1 allot "
        ": main b c@ dup 9 < if 3 + c c! 0 then ;"
    )
    ranges = value_ranges(function)
    sums = [
        ranges[i.result]
        for block in function.blocks
        for i in block.instructions
        if isinstance(i, Binary) and i.op == "add"
    ]

    assert sums == [(3, 11)], "under 'x < 9' the sum x + 3 should lie within 3..11"


def test_a_loop_ending_on_equality_bounds_what_counts_up_to_the_limit():
    (reduced,) = reductions(main_of(": main 0 1000 times 1001 i - + next ;"))
    (retested,) = exit_replacements(tidied(reduced))

    assert loop_parameter_ranges("", function=tidied(retested)) == [FULL, (1, 1001)], (
        "the index counting up from 1 until it equals 1001 should stay within 1..1001"
    )
