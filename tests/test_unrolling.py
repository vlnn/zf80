from dataclasses import replace

import pytest
from ir_interpreter import run_function
from programs import PROGRAMS

from zf80.ir import Call
from zf80.levels import DEFAULT
from zf80.loops import natural_loops
from zf80.lower import lower
from zf80.optimize import optimize, tidied
from zf80.parser import parse
from zf80.placement import block_weights
from zf80.tuning import tuned
from zf80.unrolling import Counted, known_passes, unrollable, unrolled

MOST_PASSES_TRIED = 40
PLENTY = 10_000


def optimized(source):
    return optimize(lower(parse(source)))


def main_of(source):
    return optimized(source).functions["main"]


def counted_loops(function):
    for loop in natural_loops(function):
        passes = known_passes(function, loop)
        if passes and passes <= MOST_PASSES_TRIED:
            yield Counted(loop, passes)


@pytest.mark.parametrize(("source", "expected"), PROGRAMS)
@pytest.mark.parametrize("tidy", [False, True], ids=["raw", "tidied"])
def test_writing_out_any_counted_loop_preserves_results(source, expected, tidy):
    module = optimized(source)
    results = set()
    for name, function in module.functions.items():
        for counted in counted_loops(function):
            rewritten = unrolled(function, counted)
            functions = module.functions | {name: tidied(rewritten) if tidy else rewritten}
            results.add(run_function(replace(module, functions=functions), "main"))

    assert results <= {expected}, (
        "a loop written out pass by pass should compute what the loop computed"
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(": main 0 9 times 1+ next ;", [9], id="times"),
        pytest.param("create b 5 allot : main 0 b 5 walk c@ + next ;", [5], id="walk"),
        pytest.param(": main 0 3 times 4 times 1+ next next ;", [4, 3], id="nested-inner-first"),
        pytest.param("create b 1 allot : main 0 b c@ times 1+ next ;", [None], id="count-read-from-memory"),
        pytest.param(": main 0 begin 1+ dup 9 > until ;", [None], id="not-a-counted-loop"),
        pytest.param(
            "create b 4 allot : main 0 b 4 walk c@ dup 9 = if drop exit then + next ;",
            [None],
            id="second-way-out",
        ),
    ],
)
def test_known_passes_is_the_constant_a_loop_counts_down_from(source, expected):
    main = main_of(source)

    assert [known_passes(main, loop) for loop in natural_loops(main)] == expected, (
        "known_passes should give the count only when it is a constant and the "
        "counter's test is the only way out of the loop"
    )


@pytest.mark.parametrize(
    ("source", "limit", "expected"),
    [
        pytest.param("create b 4 allot : main 0 b 4 walk c@ + next ;", PLENTY, [4], id="fits"),
        pytest.param("create b 4 allot : main 0 b 4 walk c@ + next ;", 8, [], id="over-the-limit"),
        pytest.param(": main 0 4 times i + next ;", PLENTY, [], id="only-constants-go-in"),
        pytest.param(
            "create b 4 allot : main 7 b 4 walk over swap c! next ;",
            PLENTY,
            [],
            id="constants-stored-but-nothing-read",
        ),
        pytest.param(
            "create b 1 allot : main b c@ 4 times i + next ;",
            PLENTY,
            [4],
            id="a-value-read-outside-goes-in",
        ),
        pytest.param(
            "create b 1 allot : main b c@ 3 times 2 times 1+ next next ;",
            PLENTY,
            [2],
            id="only-the-innermost",
        ),
    ],
)
def test_unrollable_offers_innermost_loops_that_fit_and_cannot_be_precomputed(source, limit, expected):
    main = main_of(source)

    assert [counted.passes for counted in unrollable(main, limit)] == expected, (
        "unrollable should offer a counted loop when it holds no other loop, its "
        "copies fit the limit, and it depends on something not known when compiling"
    )


def test_unrolled_gives_each_copy_the_weight_the_loop_was_entered_with():
    source = "create b 2 allot : main 0 b c@ times b 1+ c@ 4 times rol8 next + next ;"
    main = main_of(source)
    weighted = replace(main, passes=block_weights(main))
    (counted,) = unrollable(weighted, PLENTY)
    copies = [
        passes
        for name, passes in unrolled(weighted, counted).passes.items()
        if ".pass" in name
    ]

    assert set(copies) == {8}, (
        "a copy of a loop run four times inside a loop of unknown count should "
        "weigh what one pass of the outer loop weighs"
    )


def test_tuning_folds_a_routine_called_with_constants_once_the_loop_is_written_out():
    source = "create b 1 allot : main b c@ 4 times 100 i 3 + u/ + next ;"
    main = tuned(optimized(source), DEFAULT).functions["main"]
    calls = [i for block in main.blocks for i in block.instructions if isinstance(i, Call)]

    assert calls == [], (
        "a division whose operands are constants in each written-out pass should "
        "be computed when compiling"
    )
