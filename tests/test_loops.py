import pytest

from zf80.ir import Block, BranchIfZero, Const, Function, Jump, Return, Value
from zf80.loops import dominators, loop_depths, loop_order, natural_loops
from zf80.lower import lower
from zf80.optimize import optimize
from zf80.parser import parse


def optimized_main(source):
    return optimize(lower(parse(source))).functions["main"]


def diamond():
    flag = Value(0)
    return Function(
        "main",
        (),
        (
            Block("entry", (), (Const(flag, 1),), BranchIfZero(flag, "left", "right")),
            Block("left", (), (), Jump("join", ())),
            Block("right", (), (), Jump("join", ())),
            Block("join", (), (), Return(())),
        ),
        0,
    )


@pytest.mark.parametrize(
    ("block", "expected"),
    [
        pytest.param("entry", {"entry"}, id="entry"),
        pytest.param("left", {"entry", "left"}, id="one-arm"),
        pytest.param("join", {"entry", "join"}, id="join-skips-both-arms"),
    ],
)
def test_dominators_of_a_diamond(block, expected):
    assert dominators(diamond())[block] == expected, (
        f"'{block}' should be dominated by exactly {sorted(expected)}"
    )


def test_straight_line_code_has_no_loops():
    assert natural_loops(diamond()) == [], "a diamond should contain no loop"


@pytest.mark.parametrize(
    ("source", "expected_headers"),
    [
        pytest.param(": main 0 3 times 1+ next ;", ["times0.head"], id="one-loop"),
        pytest.param(
            ": main 0 300 times 400 times 1+ next next ;",
            ["times1.head", "times0.head"],
            id="nested-innermost-first",
        ),
        pytest.param(
            ": main 0 300 times 1+ next 400 times 1+ next ;",
            ["times0.head", "times1.head"],
            id="one-after-another",
        ),
    ],
)
def test_natural_loops_lists_headers_innermost_first(source, expected_headers):
    headers = [loop.header for loop in natural_loops(optimized_main(source))]

    assert headers == expected_headers, (
        f"natural_loops should find the loops headed by {expected_headers}"
    )


def test_an_outer_loop_contains_the_blocks_of_its_inner_loop():
    inner, outer = natural_loops(
        optimized_main(": main 0 300 times 400 times 1+ next next ;")
    )

    assert inner.blocks < outer.blocks, (
        "the outer loop's blocks should strictly include the inner loop's"
    )


def test_a_loop_knows_where_it_is_entered_and_where_it_jumps_back():
    function = optimized_main(": main 0 300 times dup if 1+ then next ;")
    (loop,) = natural_loops(function)

    assert (loop.entries, loop.latches) == (("entry",), ("if1.join",)), (
        "the loop should be entered from 'entry' and closed from the join of its IF"
    )


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(": main 0 300 times 1+ next 7 + ;", id="counted-loop"),
        pytest.param(": main 0 begin 1+ dup 9 = until 7 + ;", id="until-loop"),
        pytest.param(
            ": main 0 300 times 400 times 1+ next 1+ next 7 + ;", id="nested-loops"
        ),
    ],
)
def test_loop_order_keeps_every_loop_together_after_its_header(source):
    function = optimized_main(source)
    position = {block.name: index for index, block in enumerate(loop_order(function))}
    spans = [
        (position[loop.header], sorted(position[name] for name in loop.blocks))
        for loop in natural_loops(function)
    ]

    assert all(
        places == list(range(header, header + len(places))) for header, places in spans
    ), "each loop's blocks should follow its header without a gap"


def test_loop_depths_counts_the_loops_around_each_block():
    function = optimized_main(": main 0 300 times 400 times 1+ next 1+ next 7 + ;")
    depths = loop_depths(function)

    assert sorted(set(depths.values())) == [0, 1, 2], (
        "blocks should sit outside any loop, in the outer loop or in both"
    )
